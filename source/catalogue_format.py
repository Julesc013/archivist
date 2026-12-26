"""One on-media catalogue encoder for build, disk and mounted LTFS.

Keep inline JSON byte-for-byte canonical while it fits. The paged envelope
adds only framing and a required reader feature. It remains a valid single
JSON object and participates in the existing control-file transaction.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import recovery
from .util import canonical, kit_file, require


class PlanPackages:
    """Repeatable key scans for one immutable plan using its (plan_id, id) index."""

    def __init__(self, store, plan_id):
        self.db = store.db
        self.plan_id = plan_id

    def formats(self):
        return list(
            self.db.execute(
                "SELECT DISTINCT kind,codec FROM packages WHERE plan_id=?", (self.plan_id,)
            )
        )

    def __iter__(self):
        return self.db.execute(
            "SELECT id,snapshot_id,kind FROM packages WHERE plan_id=? ORDER BY id",
            (self.plan_id,),
        )

    def numeric(self):
        # P999999 precedes P1000000 numerically. Sorting all keys by
        # length in SQLite would build a plan-sized temporary B-tree in RAM.
        widths = sorted(
            row[0]
            for row in self.db.execute(
                "SELECT DISTINCT length(id) FROM packages WHERE plan_id=?", (self.plan_id,)
            )
        )
        if len(widths) == 1:
            yield from self
            return
        for width in widths:
            yield from self.db.execute(
                "SELECT id,snapshot_id,kind FROM packages "
                "WHERE plan_id=? AND length(id)=? ORDER BY id",
                (self.plan_id, width),
            )


def _canonical_chunks(value):
    """Canonical JSON for a document with one repeatable package sequence."""
    yield b"{"
    for position, key in enumerate(sorted(value)):
        if position:
            yield b","
        yield canonical(key) + b":"
        if key != "packages":
            yield canonical(value[key])
            continue
        yield b"["
        for row, ref in enumerate(value[key]):
            if row:
                yield b","
            yield canonical(ref)
        yield b"]"
    yield b"}"


def selection_digest(selection):
    """Keep the existing copy approval bytes, including for a paged source."""
    digest = hashlib.sha256()
    for block in _canonical_chunks(selection):
        digest.update(block)
    return digest.hexdigest()


def verification_record(report):
    """Retain a bounded record of a complete readback without duplicating its catalogue."""
    ids = report["selected_package_ids"]
    results = report["results"]
    require(
        report["state"] == "CONTENTS_VERIFIED"
        and report["verification_selection_scope"] == "ALL_AVAILABLE_PACKAGES"
        and len(ids) == len(results) == report["packages"] == report["available_packages"],
        "READBACK_COVERAGE",
        "A complete verification record requires every available package",
    )
    digest = hashlib.sha256()
    for ident, row in zip(ids, results):
        require(ident == row["package_id"], "READBACK_COVERAGE", "Readback package order changed")
        digest.update(canonical(row))
        digest.update(b"\n")
    record = {k: v for k, v in report.items() if k not in ("selected_package_ids", "results")}
    record["package_results_jsonl_sha256"] = digest.hexdigest()
    return record


def _expanded_header_bytes(index, packages, directories, *, limit=None):
    """Price the conventional JSON header without building its repeated arrays."""
    header = {k: v for k, v in index.items() if k != "packages"}
    header.update(
        format="AP20Archive/2",
        required_features=sorted(
            set(index.get("required_features", ())) | {recovery.PAGED_CATALOGUE}
        ),
        directory_metadata_dependencies={},
        directory_metadata_packages=sorted(
            ident for group in directories.values() for ident in group
        ),
    )
    # The header's braces are replaced by a comma and LF in the page envelope.
    size = len(canonical(header))
    prices = {key: len(canonical(ids)) for key, ids in directories.items()}
    comma = 0
    for package in packages:
        if package["kind"] == "data":
            size += (
                comma + len(canonical(package["id"])) + 1 + prices.get(package["snapshot_id"], 2)
            )
            if limit is not None and size > limit:
                break
            comma = 1
    return size


def with_dependencies(index, packages):
    """Share one directory list per source, switching the wire layout only when needed."""
    directories = {}
    for package in packages:
        if package["kind"] == "directories":
            directories.setdefault(package["snapshot_id"], []).append(package["id"])
    for values in directories.values():
        values.sort()
    if (
        _expanded_header_bytes(index, packages, directories, limit=recovery.MAX_JSON)
        <= recovery.MAX_JSON
    ):
        return dict(
            index,
            directory_metadata_dependencies={
                p["id"]: directories.get(p["snapshot_id"], [])
                for p in packages
                if p["kind"] == "data"
            },
            directory_metadata_packages=sorted(i for ids in directories.values() for i in ids),
        )
    require(
        recovery.DIRECTORY_GROUPS in index.get("helper_capabilities", ()),
        "CATALOGUE_HELPER",
        "The directory map needs grouped dependencies. Build into a fresh stage with a current helper.",
    )
    namespaces = {src["snapshot_id"]: src["namespace"] for src in index["sources"]}
    by_source = {}
    ordered = (
        packages.numeric()
        if isinstance(packages, PlanPackages)
        else sorted(packages, key=lambda p: (len(p["id"]), p["id"]))
    )
    for package in ordered:
        key = package["snapshot_id"]
        if key not in by_source:
            by_source[key] = dict(
                namespace=namespaces[key], directories=directories.get(key, []), payloads=[]
            )
        if package["kind"] == "data":
            ordinal = recovery.DirectoryGroups.ordinal(package["id"])
            require(ordinal is not None, "PACKAGE_ID", "Cannot group a noncanonical package ID")
            runs = by_source[key]["payloads"]
            if runs and runs[-1][1] + 1 == ordinal:
                runs[-1][1] = ordinal
            else:
                runs.append([ordinal, ordinal])
    result = dict(
        index,
        format="AP20Archive/2",
        required_features=sorted(
            set(index.get("required_features", ())) | {recovery.DIRECTORY_GROUPS}
        ),
        directory_metadata_groups=sorted(by_source.values(), key=lambda row: row["namespace"]),
    )
    recovery.directory_dependencies(result)
    return result


def _fits_inline(index):
    remaining = recovery.MAX_JSON - 1  # terminating newline
    for block in _canonical_chunks(index):
        remaining -= len(block)
        if remaining < 0:
            return False
    return True


def for_publication(index, *, html_bytes=0):
    """Decide from encoded size and sealed capability, independently of host RAM."""
    if index.get("catalogue_layout") == recovery.PAGED_CATALOGUE or (
        html_bytes <= recovery.MAX_JSON and _fits_inline(index)
    ):
        return index
    require(
        recovery.PAGED_CATALOGUE in index.get("helper_capabilities", []),
        "CATALOGUE_HELPER",
        "This set needs package pages. Build into a new stage with a current recovery helper.",
    )
    features = set(index.get("required_features", ())) | {recovery.PAGED_CATALOGUE}
    return dict(
        index,
        format="AP20Archive/2",
        catalogue_layout=recovery.PAGED_CATALOGUE,
        required_features=sorted(features),
    )


def chunks(index):
    if "catalogue_layout" not in index:
        remaining = recovery.MAX_JSON - 1
        for block in _canonical_chunks(index):
            remaining -= len(block)
            recovery.check(remaining >= 0, "Oversized inline catalogue")
            yield block
        yield b"\n"
        return

    recovery.format_features(index, "Archive")
    header = dict(index)
    refs = header.pop("packages")
    del header["catalogue_layout"]
    data = canonical(header)[1:-1] + b",\n"
    recovery.check(len(data) <= recovery.MAX_JSON, "Oversized paged catalogue header")
    yield recovery.CATALOGUE_PREFIX
    yield data
    yield recovery.PACKAGE_PREFIX
    count = len(refs)
    for position, ref in enumerate(refs, 1):
        line = canonical(ref) + (b",\n" if position < count else b"\n")
        recovery.check(len(line) <= recovery.MAX_JSON, "Oversized package reference")
        yield line
    yield recovery.CATALOGUE_END


def checksum(index):
    digest = hashlib.sha256()
    for block in chunks(index):
        digest.update(block)
    return digest.hexdigest()


def write(path: Path, index, *, replace=False):
    with kit_file(path, replace=replace) as stream:
        stream.writelines(chunks(index))
