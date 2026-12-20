"""Bounded service requests and receipts for the independent ordinary archive reader."""

from __future__ import annotations

from . import foreign_archive, recovery
from .util import Problem, canonical, require


def _request(args, *, writing=False):
    keys = {"input", "format", "members"}
    if writing:
        keys.update(("output", "data_only"))
    else:
        keys.add("expect_sha256")
    require(
        isinstance(args, dict) and set(args) <= keys,
        "ARGUMENTS",
        "Unsupported ordinary archive option",
    )
    path = args.get("input")
    require(
        isinstance(path, str) and path and "\0" not in path, "ARCHIVE", "Choose an archive file"
    )
    container = args.get("format", "auto")
    require(
        container in ("tar", "zip") or (not writing and container == "auto"),
        "ARCHIVE_FORMAT",
        "Choose TAR or ZIP",
    )
    members = args.get("members", [])
    require(
        isinstance(members, list)
        and len(members) <= 1000
        and all(isinstance(name, str) and name and "\0" not in name for name in members)
        and len(set(members)) == len(members)
        and len(canonical(members)) <= 256 * 1024,
        "ARCHIVE_SELECTION",
        "Select up to 1,000 distinct file paths within 256 KiB",
    )
    return path, container, members


def _receipt(report, callback):
    # Preserve one deterministic digest of every recorded entry and observed
    # file hash. Keep SQLite job history bounded even for a 100,000-entry input.
    rows = report["entries"]
    examples = []
    used = 0
    for row in rows:
        if "observed_sha256" in row:
            item = {key: row[key] for key in ("path", "bytes", "observed_sha256")}
            used += len(canonical(item))
            if used > 64 * 1024 or len(examples) == 100:
                break
            examples.append(item)
    return {
        "format": "ArchivistOrdinaryContent/1",
        "container": report["container"],
        "state": report["state"],
        "selection": report["selection"],
        "files_hashed": report["files_hashed"],
        "bytes_hashed": report["bytes_hashed"],
        "integrity": report["integrity"],
        "selection_sha256": foreign_archive.listing_hash(rows, callback),
        "hashes": examples,
        "hashes_omitted": report["files_hashed"] - len(examples),
    }


def verify(args, progress):
    path, container, members = _request(args)
    expected = args.get("expect_sha256")
    require(
        expected is None or recovery.sha_text(expected),
        "ARCHIVE_DIGEST",
        "Supply the 64 lowercase hexadecimal digits of a previous selection SHA-256",
    )
    callback = progress.recovery_callback()
    try:
        report = foreign_archive.inspect(
            path, container, verify=True, members=members, progress=callback, allow_auto=True
        )
        result = _receipt(report, callback)
        if expected is not None:
            require(
                result["selection_sha256"] == expected,
                "ARCHIVE_MISMATCH",
                "Listing or selected content differs from the supplied reference",
                expected=expected,
                observed=result["selection_sha256"],
            )
            result["state"] = "REFERENCE_MATCH"
            result["integrity"] = "Listing and selected content match the supplied reference."
        return result
    except (recovery.RecoveryError, OSError) as exc:
        raise Problem("ARCHIVE_READ", str(exc)) from exc
