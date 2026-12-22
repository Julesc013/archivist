"""Stream a verified archive into a new layout without reopening originals."""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack, closing, contextmanager
import hashlib
import heapq
from itertools import islice
from pathlib import Path

from . import build_history, membership, planning, recovery
from .util import CHUNK, canonical, disjoint, no_links, require, root_identity, within


# Each active decoder can retain a dictionary, a central directory or an
# external decompressor. Limit simultaneous readers, independent of file count.
MAX_INPUTS = 4


def inputs_for(store, binding, refs, package, progress):
    """Return a direct reference, or the exact inputs for one edited group."""
    if binding is None:
        return None
    parent = binding["parent"]["plan_id"]
    pid = package["id"]
    prior = store.one("SELECT logical_id FROM packages WHERE plan_id=? AND id=?", (parent, pid))
    if prior and prior["logical_id"] == package["logical_id"]:
        require(pid in refs, "CONVERSION_MISSING", "Missing input package", package=pid)
        return refs[pid]
    require(
        package["kind"] == "data", "CONVERSION_MEMBERSHIP", "Directory evidence must remain intact"
    )
    needed = set()
    with membership.identities(store, package["plan_id"], pid) as rows:
        while True:
            progress.check()
            ids = [row["id"] for row in islice(rows, membership.MAX_SPAN)]
            if not ids:
                break
            needed.update(membership.intersecting(store, parent, ids))
    require(
        needed and needed <= refs.keys(),
        "CONVERSION_MISSING",
        "Input set lacks a package required by this edit",
        package=pid,
        missing=sorted(needed - refs.keys()),
    )
    return tuple(refs[key] for key in sorted(needed))


def _schedule(store, plan, refs, progress):
    """Partition closed ordinal intervals into the fewest sequential readers.

    A package must be read to its end, even for a one-member selection.
    Reuse a reader only after the previous package's last original ordinal.
    The first and last positions come from the immutable parent, not the
    edited selection. Membership.page handles both ranges and ownership masks.
    """
    bounds = []
    for ref in refs:
        progress.check()
        key = ref["package_id"]
        total = membership.count(store, plan, key)
        require(total > 0, "CONVERSION_MEMBERSHIP", "Empty input package", package=key)
        first = membership.page(store, plan, key, 1, 0, total=total)[0]["id"]
        last = membership.page(store, plan, key, 1, total - 1, total=total)[0]["id"]
        bounds.append((first, last, key, ref))
    readers = []
    for first, last, key, ref in sorted(bounds):
        progress.check()
        if readers and readers[0][0] < first:
            _, index, sequence = heapq.heappop(readers)
        else:
            index, sequence = len(readers), []
            require(
                index < MAX_INPUTS,
                "CONVERSION_FAN_IN",
                "Too many interleaved input packages. Merge in smaller groups first.",
                package=key,
                maximum=MAX_INPUTS,
            )
        sequence.append(ref)
        heapq.heappush(readers, (last, index, sequence))
    return [seq for _, _, seq in readers]


def reviewed_inputs(refs, reads, pid):
    if not reads:
        return None
    route = reads["repartitioned"].get(pid)
    return tuple(refs[key] for key in route) if route else refs[pid]


def _inspect(store, path, output, sources, profile, parity_percent, progress):
    require(
        isinstance(path, str) and path.strip(),
        "CONVERSION_PATH",
        "Choose a sealed input archive directory",
    )
    root = no_links(Path(path))
    require(
        root.is_dir() and disjoint(root, output) and not within(store.root, root),
        "CONVERSION_OVERLAP",
        "The input archive must be separate from the output and cannot contain the workspace",
    )
    identity = root_identity(root)
    kit = recovery.validate_kit(root, progress=progress.recovery_callback())
    index, digest = kit["index"], kit["catalogue_sha256"]
    require(
        build_history.validate(store, index, digest) is not None,
        "CONVERSION_HISTORY",
        "Select a catalogue generation accepted in this workspace",
    )
    require(
        profile == index.get("preservation", recovery.BASE_PROFILE) == recovery.BASE_PROFILE,
        "CONVERSION_PROFILE",
        "Re-encoding requires ordinary files and directories at both ends",
    )
    require(
        parity_percent >= index.get("parity_percent", 0),
        "CONVERSION_PARITY",
        "Retain at least the input set's PAR2 percentage when re-encoding",
    )
    namespaces = {s["snapshot_id"]: s["namespace"] for s in index["sources"]}
    require(
        all(namespaces.get(s["snapshot_id"]) == s["namespace"] for s in sources),
        "CONVERSION_SOURCE",
        "Input and output must use the same observations and namespaces",
    )
    binding = {
        "path": str(root),
        "identity": identity,
        "seal_sha256": kit["seal_sha256"],
        "parent": {
            "build_id": index["build_id"],
            "plan_id": index["plan_id"],
            "catalogue_sha256": digest,
            "parity_percent": index.get("parity_percent", 0),
        },
        "original_payload_passes": 0,
        "passes_per_input_output_pair": 2,
    }

    return binding, index, namespaces


def _location(binding, ref):
    if "locations" in binding:
        return binding["locations"][ref["_location"]]
    return binding


def _receipt(location, ref):
    return recovery.read_json(recovery.located(Path(location["path"]), ref["receipt"]))


def _collect(refs, locations, index, position, report):
    """Route each package to the first declared copy. Never fail over silently."""
    items = index["packages"]
    for done, item in enumerate(items, 1):
        pid = item["package_id"]
        if report and (done % 64 == 1 or done == len(items)):
            report("Check archive inputs", done, len(items), pid)
        if pid in refs:
            # Partial builds normally contain the same directory evidence.
            # Equal logical IDs alone cannot prove unchanged file content when
            # the scan did not record early hashes. Compare sealed manifests.
            old = refs[pid]
            before = _receipt(locations[old["_location"]], old)
            after = _receipt(locations[position], item)
            require(
                before["logical_package_id"] == after["logical_package_id"]
                and before["manifest_sha256"] == after["manifest_sha256"]
                and before["verification"] == after["verification"] == "DECODE_VERIFIED",
                "CONVERSION_CONFLICT",
                "Input locations disagree about the contents of a shared package",
                package=pid,
            )
        else:
            refs[pid] = dict(item, _location=position)


def review(store, path, output, packages, sources, profile, parity_percent, progress):
    paths = path if isinstance(path, list) else [path]
    require(paths, "CONVERSION_PATH", "Choose at least one sealed input archive directory")
    locations = []
    refs = {}
    parent = None
    for position, name in enumerate(paths):
        progress.check()
        location, index, namespaces = _inspect(
            store, name, output, sources, profile, parity_percent, progress
        )
        identity = (index["plan_id"], index["plan_fingerprint"])
        if parent is None:
            parent = identity
        require(
            parent == identity,
            "CONVERSION_PLAN",
            "Input locations must contain accepted builds of the same saved plan",
        )
        require(
            all(
                disjoint(Path(location["path"]), Path(other["path"]))
                and location["identity"] != other["identity"]
                for other in locations
            ),
            "CONVERSION_OVERLAP",
            "Choose separate input locations",
        )
        locations.append(location)
        _collect(refs, locations, index, position, progress.recovery_callback())
    binding = (
        locations[0]
        if len(locations) == 1
        else {
            "locations": locations,
            "parent": {"plan_id": index["plan_id"], "sets": [loc["parent"] for loc in locations]},
            "original_payload_passes": 0,
            "passes_per_input_output_pair": 2,
        }
    )

    routes = {}
    uses = Counter()
    peak = 1
    lineage_bytes = {}
    for package in packages:
        progress.check()
        selected = inputs_for(store, binding, refs, package, progress)
        # Include the added field framing in the receipt budget. The ordinary
        # estimate still covers verification details and any parity metadata.
        lineage_bytes[package["id"]] = (
            len(canonical({"converted_from": lineage(binding, selected)})) - 1
        )
        if isinstance(selected, tuple):
            if not routes:
                # Parent membership will determine which payload to open for
                # each ordinal. Check it against the accepted sealed plan.
                plan, _, _ = planning.validate_plan(store, index["plan_id"], progress)
                require(
                    plan["fingerprint"] == index["plan_fingerprint"],
                    "CONVERSION_MEMBERSHIP",
                    "Input archive and recorded plan disagree",
                )
            peak = max(peak, len(_schedule(store, index["plan_id"], selected, progress)))
            routes[package["id"]] = [r["package_id"] for r in selected]
        else:
            selected = (selected,)
        for ref in selected:
            pid = ref["package_id"]
            uses[pid] += 1
            if uses[pid] > 1:
                continue
            prior = store.one(
                "SELECT * FROM packages WHERE plan_id=? AND id=?", (index["plan_id"], pid)
            )
            r = _receipt(_location(binding, ref), ref)
            require(
                prior
                and prior["snapshot_id"] == package["snapshot_id"]
                and prior["kind"] == package["kind"]
                and r["package_id"] == pid
                and r["plan_id"] == index["plan_id"]
                and r["logical_package_id"] == prior["logical_id"]
                and r["member_count"] == prior["file_count"] + prior["dir_count"]
                and r["logical_bytes"] == prior["logical_bytes"]
                and r["source_namespace"] == namespaces[prior["snapshot_id"]]
                and r["artifact_sha256"] == ref["artifact_sha256"]
                and r.get("verification") == "DECODE_VERIFIED",
                "CONVERSION_MEMBERSHIP",
                "Input receipt differs from the recorded package",
                package=pid,
            )
    return binding, {
        "repartitioned": routes,
        **(
            {"input_locations": {key: refs[key]["_location"] for key in uses}}
            if len(locations) > 1
            else {}
        ),
        "distinct_input_packages": len(uses),
        "maximum_simultaneous_inputs": peak,
        "receipt_lineage_bytes": lineage_bytes,
        "maximum_passes_per_input": 2 * max(uses.values()),
        "input_payload_bytes_upper": sum(2 * refs[k]["actual_bytes"] * n for k, n in uses.items()),
        "repeated_inputs": {k: n for k, n in uses.items() if n > 1},
    }


def same_input(recorded, current):
    """Normalise the original one-to-one development marker on resume."""
    if (
        isinstance(recorded, dict)
        and "input_archive_passes" in recorded
        and "passes_per_input_output_pair" not in recorded
    ):
        recorded = dict(recorded)
        recorded["passes_per_input_output_pair"] = recorded.pop("input_archive_passes")
    return recorded == current


def _reopen(binding, progress):
    root = no_links(Path(binding["path"]))
    kit = recovery.validate_kit(root, progress=progress)
    require(
        root_identity(root) == binding["identity"]
        and kit["seal_sha256"] == binding["seal_sha256"]
        and kit["catalogue_sha256"] == binding["parent"]["catalogue_sha256"],
        "CONVERSION_CHANGED",
        "Input archive changed after review",
    )
    return kit["index"]


def reopen(binding, progress):
    locations = binding.get("locations", [binding])
    refs = {}
    for position, location in enumerate(locations):
        _collect(refs, locations, _reopen(location, progress), position, progress)
    return refs


def resume_paths(binding):
    """Read paths from an owned marker. Fresh preflight rechecks every seal."""
    require(
        isinstance(binding, dict) and isinstance(binding.get("parent"), dict),
        "BUILD_IDENTITY",
        "Invalid conversion marker",
    )
    locations = binding.get("locations", [binding])
    require(
        isinstance(locations, list)
        and locations
        and all(
            isinstance(loc, dict)
            and isinstance(loc.get("path"), str)
            and loc["path"].strip()
            and isinstance(loc.get("parent"), dict)
            for loc in locations
        ),
        "BUILD_IDENTITY",
        "Invalid conversion locations",
    )
    if "locations" in binding:
        require(
            len(locations) > 1
            and binding["parent"].get("sets") == [loc["parent"] for loc in locations],
            "BUILD_IDENTITY",
            "Conversion locations disagree with the accepted parents",
        )
        return [loc["path"] for loc in locations]
    return binding["path"]


def lineage(binding, ref=None):
    if binding is None:
        return None
    if ref is None:
        return binding["parent"]
    if isinstance(ref, tuple):
        if "locations" in binding:
            return {
                "plan_id": binding["parent"]["plan_id"],
                "inputs": [
                    {
                        "catalogue_sha256": _location(binding, item)["parent"]["catalogue_sha256"],
                        **{k: item[k] for k in ("package_id", "receipt_sha256", "artifact_sha256")},
                    }
                    for item in ref
                ],
            }
        return {
            **binding["parent"],
            "inputs": [
                {k: item[k] for k in ("package_id", "receipt_sha256", "artifact_sha256")}
                for item in ref
            ],
        }
    return {
        **_location(binding, ref)["parent"],
        "receipt_sha256": ref["receipt_sha256"],
        "artifact_sha256": ref["artifact_sha256"],
    }


@contextmanager
def members(binding, ref, progress):
    binding = _location(binding, ref)
    root = no_links(Path(binding["path"]))
    require(
        root_identity(root) == binding["identity"],
        "CONVERSION_CHANGED",
        "Input archive was replaced",
    )
    r, artifact, manifest = recovery.validate_receipt(root, ref, progress)
    require(
        r.get("preservation", recovery.BASE_PROFILE) == recovery.BASE_PROFILE
        and r["artifact_sha256"] == ref["artifact_sha256"]
        and r["plan_id"] == binding["parent"]["plan_id"],
        "CONVERSION_RECEIPT",
        "Input package differs from the approved generation",
    )
    with recovery.decoded_members(artifact, manifest, r, progress) as rows:
        yield rows
        # Exhaust through the format trailer and the manifest end. Never
        # commit an output prefix if there are extra input members.
        require(next(rows, None) is None, "CONVERSION_EXTRA", "Unexpected input member")
    require(
        root_identity(no_links(root)) == binding["identity"],
        "CONVERSION_CHANGED",
        "Input archive changed during re-encoding",
    )


def take(rows):
    item = next(rows, None)
    require(item is not None, "CONVERSION_SHORT", "Missing member in input package")
    return item


def _verify_unused(row, payload, progress):
    """An excluded file is still covered by its input package's integrity checks."""
    require(payload is not None, "CONVERSION_MEMBER", "Expected an ordinary file")
    size = 0
    digest = hashlib.sha256()
    while True:
        progress.check()
        chunk = payload.read(CHUNK)
        if not chunk:
            break
        size += len(chunk)
        digest.update(chunk)
    require(
        size == row["size"] and digest.hexdigest() == row["sha256"],
        "CONVERSION_CONTENT",
        "Unselected input differs from its manifest",
    )


def _positions(store, binding, sequence, streams, callback):
    parent = binding["parent"]["plan_id"]
    for ref in sequence:
        key = ref["package_id"]
        with members(binding, ref, callback) as rows, membership.identities(
            store, parent, key
        ) as ids:
            streams[key] = rows
            try:
                for row in ids:
                    yield row["id"], key
            finally:
                del streams[key]


def _merge(positions, wanted, streams, progress):
    target = next(wanted, None)
    last = 0
    for node, key in positions:
        progress.check()
        require(
            node > last and (target is None or node <= target["id"]),
            "CONVERSION_MEMBERSHIP",
            "Missing or duplicate input member",
        )
        last = node
        row, payload = take(streams[key])
        if target is not None and target["id"] == node:
            yield row, payload
            target = next(wanted, None)
        else:
            _verify_unused(row, payload, progress)
    require(target is None, "CONVERSION_SHORT", "Input does not cover requested members")


@contextmanager
def ordered_input(store, plan_id, pid, binding, refs, progress):
    callback = progress.recovery_callback()
    if not isinstance(refs, tuple):
        with members(binding, refs, callback) as rows:
            yield rows
        return
    with ExitStack() as stack:
        # Merge only immutable inventory positions. Keep each decoded byte
        # stream open until its current member is consumed by the writer.
        streams = {}
        inputs = []
        parent = binding["parent"]["plan_id"]
        for sequence in _schedule(store, parent, refs, progress):
            positions = _positions(store, binding, sequence, streams, callback)
            inputs.append(stack.enter_context(closing(positions)))
        wanted = stack.enter_context(membership.identities(store, plan_id, pid))
        rows = _merge(heapq.merge(*inputs), wanted, streams, progress)
        yield rows
        require(next(rows, None) is None, "CONVERSION_EXTRA", "Unexpected output member")
