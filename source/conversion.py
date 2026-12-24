"""Stream a verified archive into a new layout without reopening originals."""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack, closing, contextmanager, nullcontext
import hashlib
import heapq
from itertools import islice
from pathlib import Path

from . import build_history, conversion_cache, membership, planning, recovery
from .util import CHUNK, canonical, disjoint, no_links, require, root_identity, within


# Each active decoder can retain a dictionary, a central directory or an
# external decompressor. Limit simultaneous readers, independent of file count.
MAX_INPUTS = 4


def inputs_for(store, binding, refs, package, progress):
    """Return a direct reference, or the exact inputs for one edited group."""
    if binding is None:
        return None
    origin = binding["parent"]
    plans = origin.get("plan_ids")
    pid = package["id"]
    if not plans:
        prior = store.one(
            "SELECT logical_id FROM packages WHERE plan_id=? AND id=?", (origin["plan_id"], pid)
        )
        if prior and prior["logical_id"] == package["logical_id"]:
            require(pid in refs, "CONVERSION_MISSING", "Missing input package", package=pid)
            return refs[pid]
    elif package["kind"] == "directories":
        # Directory metadata stays intact. Identical copies may occur in
        # every partial build, even when the payload groups have changed.
        copies = [refs[plan + "/" + pid] for plan in plans if plan + "/" + pid in refs]
        require(copies, "CONVERSION_MISSING", "Missing directory package", package=pid)
        first = copies[0]
        for other in copies[1:]:
            _check_copy(_location(binding, first), first, _location(binding, other), other)
        prior = store.one(
            "SELECT logical_id FROM packages WHERE plan_id=? AND id=?", (first["_plan"], pid)
        )
        require(
            prior and prior["logical_id"] == package["logical_id"],
            "CONVERSION_MEMBERSHIP",
            "Directory packages differ across revisions",
            package=pid,
        )
        return first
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
            if plans:
                for plan in plans:
                    for source in membership.intersecting(store, plan, ids):
                        key = plan + "/" + source
                        if key in refs:
                            needed.add(key)
            else:
                needed.update(membership.intersecting(store, origin["plan_id"], ids))
    require(
        needed and needed <= refs.keys(),
        "CONVERSION_MISSING",
        "Input set lacks a package required by this edit",
        package=pid,
        missing=sorted(needed - refs.keys()),
    )
    return tuple(refs[key] for key in sorted(needed))


def _schedule(store, refs, progress, *, allow_cache=False):
    """Partition closed ordinal intervals into the fewest sequential readers.

    A package must be read to its end, even for a one-member selection.
    Reuse a reader only after the previous package's last original ordinal.
    The first and last positions come from the immutable parent, not the
    edited selection. Membership.page handles both ranges and ownership masks.
    """
    maximum = conversion_cache.MAX_LANES if allow_cache else MAX_INPUTS
    bounds = []
    for ref in refs:
        progress.check()
        key, plan = ref["package_id"], ref["_plan"]
        total = membership.count(store, plan, key)
        require(total > 0, "CONVERSION_MEMBERSHIP", "Empty input package", package=key)
        first = membership.page(store, plan, key, 1, 0, total=total)[0]["id"]
        last = membership.page(store, plan, key, 1, total - 1, total=total)[0]["id"]
        bounds.append((first, last, ref["_key"], ref))
    readers = []
    for first, last, key, ref in sorted(bounds):
        progress.check()
        if readers and readers[0][0] < first:
            _, index, sequence = heapq.heappop(readers)
        else:
            index, sequence = len(readers), []
            require(
                index < maximum,
                "CONVERSION_FAN_IN",
                "Too many interleaved inputs. Merge fewer groups."
                if allow_cache
                else "Too many interleaved inputs. Set a conversion scratch limit or merge fewer groups.",
                package=key,
                maximum=maximum,
            )
        sequence.append(ref)
        heapq.heappush(readers, (last, index, sequence))
    return [seq for _, _, seq in readers]


def reviewed_inputs(refs, reads, pid):
    if not reads:
        return None
    route = reads["repartitioned"].get(pid)
    return (
        tuple(refs[key] for key in route)
        if route
        else refs[reads.get("direct_inputs", {}).get(pid, pid)]
    )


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


def _check_copy(first, old, second, item):
    # Equal logical IDs alone cannot establish file content on an unhashed scan.
    before, after = _receipt(first, old), _receipt(second, item)
    require(
        before["logical_package_id"] == after["logical_package_id"]
        and before["manifest_sha256"] == after["manifest_sha256"]
        and before["verification"] == after["verification"] == "DECODE_VERIFIED",
        "CONVERSION_CONFLICT",
        "Input locations disagree about the contents of a shared package",
        package=item["package_id"],
    )


def _collect(refs, locations, index, position, report, mixed):
    """Use the first matching copy per plan. A package number is local to a plan."""
    items = index["packages"]
    plan = index["plan_id"]
    for done, item in enumerate(items, 1):
        pid = item["package_id"]
        key = plan + "/" + pid if mixed else pid
        if report and (done % 64 == 1 or done == len(items)):
            report("Check archive inputs", done, len(items), pid)
        if key in refs:
            old = refs[key]
            _check_copy(locations[old["_location"]], old, locations[position], item)
        else:
            refs[key] = dict(item, _location=position, _plan=plan, _key=key)
            # Only this build may attach a live, verified scratch stream.
            refs[key].pop("_cache", None)


def _validate_parent(store, plan_id, fingerprint, progress):
    plan, _, _ = planning.validate_plan(store, plan_id, progress)
    require(
        plan["fingerprint"] == fingerprint,
        "CONVERSION_MEMBERSHIP",
        "Input archive and recorded plan disagree",
    )


def review(
    store, path, output, packages, sources, profile, parity_percent, progress, *, scratch_limit=0
):
    paths = path if isinstance(path, list) else [path]
    require(paths, "CONVERSION_PATH", "Choose at least one sealed input archive directory")
    locations = []
    refs = {}
    indices = []
    parents = {}
    for name in paths:
        progress.check()
        location, index, namespaces = _inspect(
            store, name, output, sources, profile, parity_percent, progress
        )
        parent, seal = index["plan_id"], index["plan_fingerprint"]
        require(
            parents.setdefault(parent, seal) == seal,
            "CONVERSION_PLAN",
            "Input sets disagree about their saved plan",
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
        indices.append(index)
    mixed = len(parents) > 1
    if mixed:
        for plan_id, fingerprint in parents.items():
            _validate_parent(store, plan_id, fingerprint, progress)
    for position, index in enumerate(indices):
        _collect(refs, locations, index, position, progress.recovery_callback(), mixed)
    identity = {"plan_ids": list(parents)} if mixed else {"plan_id": parent}
    binding = (
        locations[0]
        if len(locations) == 1
        else {
            "locations": locations,
            "parent": {**identity, "sets": [loc["parent"] for loc in locations]},
            "original_payload_passes": 0,
            "passes_per_input_output_pair": 2,
        }
    )

    routes = {}
    direct = {}
    uses = Counter()
    peak = 1
    schedules = []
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
            if not mixed and not routes:
                _validate_parent(store, parent, parents[parent], progress)
            schedule = _schedule(store, selected, progress, allow_cache=bool(scratch_limit))
            if scratch_limit:
                schedules.append([[ref["_key"] for ref in lane] for lane in schedule])
            peak = max(peak, len(schedule))
            if mixed:
                # Rehearse the writer's exact merge using only saved ordinals.
                # Missing empty files and partial overlaps count, regardless of bytes.
                with _routing(store, package["plan_id"], package["id"], schedule, progress) as (
                    positions,
                    wanted,
                ):
                    for _ in _align(positions, wanted, progress):
                        pass
            routes[package["id"]] = [r["_key"] for r in selected]
        else:
            if mixed:
                direct[package["id"]] = selected["_key"]
            selected = (selected,)
        for ref in selected:
            pid = ref["package_id"]
            key = ref["_key"]
            uses[key] += 1
            if uses[key] > 1:
                continue
            prior = store.one(
                "SELECT * FROM packages WHERE plan_id=? AND id=?", (ref["_plan"], pid)
            )
            r = _receipt(_location(binding, ref), ref)
            require(
                prior
                and prior["snapshot_id"] == package["snapshot_id"]
                and prior["kind"] == package["kind"]
                and r["package_id"] == pid
                and r["plan_id"] == ref["_plan"]
                and r["logical_package_id"] == prior["logical_id"]
                and r["member_count"] == prior["file_count"] + prior["dir_count"]
                and r["logical_bytes"] == prior["logical_bytes"]
                and (not scratch_limit or r["logical_bytes"] == ref.get("logical_bytes"))
                and r["source_namespace"] == namespaces[prior["snapshot_id"]]
                and r["artifact_sha256"] == ref["artifact_sha256"]
                and r.get("verification") == "DECODE_VERIFIED",
                "CONVERSION_MEMBERSHIP",
                "Input receipt differs from the recorded package",
                package=pid,
            )
    scratch = None
    passes = uses.copy()
    if scratch_limit:
        scratch, peak = conversion_cache.review(
            store, schedules, refs, uses, scratch_limit, MAX_INPUTS
        )
        for key in scratch["inputs"]:
            passes[key] = 1
    return binding, {
        **({"scratch": scratch} if scratch else {}),
        "repartitioned": routes,
        **({"direct_inputs": direct} if direct else {}),
        **(
            {"input_locations": {key: refs[key]["_location"] for key in uses}}
            if len(locations) > 1
            else {}
        ),
        "distinct_input_packages": len(uses),
        "maximum_simultaneous_inputs": peak,
        "receipt_lineage_bytes": lineage_bytes,
        "maximum_passes_per_input": 2 * max(passes.values()),
        "input_payload_bytes_upper": sum(
            2 * refs[k]["actual_bytes"] * n for k, n in passes.items()
        ),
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
        _collect(
            refs,
            locations,
            _reopen(location, progress),
            position,
            progress,
            "plan_ids" in binding["parent"],
        )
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
            mixed = "plan_ids" in binding["parent"]
            return {
                **({} if mixed else {"plan_id": binding["parent"]["plan_id"]}),
                "inputs": [
                    {
                        **({"plan_id": item["_plan"]} if mixed else {}),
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
    cached = ref.get("_cache")
    r, artifact, manifest = recovery.validate_receipt(
        root, ref, progress, hash_payload=cached is None
    )
    require(
        r.get("preservation", recovery.BASE_PROFILE) == recovery.BASE_PROFILE
        and r["artifact_sha256"] == ref["artifact_sha256"]
        and r["plan_id"] == binding["parent"]["plan_id"],
        "CONVERSION_RECEIPT",
        "Input package differs from the approved generation",
    )
    with ExitStack() as stack:
        if cached is None:
            rows = stack.enter_context(recovery.decoded_members(artifact, manifest, r, progress))
        else:
            stream, start = cached
            records = stack.enter_context(closing(recovery.manifest_rows(manifest)))
            rows = conversion_cache.replay(stream, start, r["logical_bytes"], records)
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


def _verify_input(row, payload, progress, output=None):
    """Verify even omitted members. An optional sink receives checked, bounded bytes."""
    if isinstance(payload, conversion_cache.Slice):
        # The cache was populated by a complete checked pass including this member.
        return
    require(payload is not None, "CONVERSION_MEMBER", "Expected an ordinary file")
    size = 0
    digest = hashlib.sha256()
    while True:
        progress.check()
        chunk = payload.read(CHUNK)
        if not chunk:
            break
        size += len(chunk)
        require(size <= row["size"], "CONVERSION_CONTENT", "Input exceeds its manifest length")
        digest.update(chunk)
        if output is not None:
            require(output.write(chunk) == len(chunk), "CONVERSION_SHORT", "Short scratch write")
            progress.advance(len(chunk))
    require(
        size == row["size"] and digest.hexdigest() == row["sha256"],
        "CONVERSION_CONTENT",
        "Unselected input differs from its manifest"
        if output is None
        else "Decoded input differs from its manifest",
    )


@contextmanager
def scratch_session(binding, reads, progress):
    """Decode each selected input at most once, only if an output needs building."""
    scratch = (reads or {}).get("scratch")
    selected = set(scratch["inputs"]) if scratch else set()
    saved = []
    with ExitStack() as stack:
        stream = None
        offset = 0

        def prepare(inputs):
            nonlocal stream, offset
            if not selected:
                return
            for ref in inputs if isinstance(inputs, tuple) else (inputs,):
                if ref["_key"] not in selected or "_cache" in ref:
                    continue
                if stream is None:
                    root = no_links(Path(recovery.scratch_directory()))
                    require(
                        str(root) == scratch["path"] and root_identity(root) == scratch["identity"],
                        "CONVERSION_CHANGED",
                        "Scratch path changed after review",
                    )
                    stream = stack.enter_context(
                        recovery.temporary_file("archivist-conversion-", discard_on_close=True)
                    )
                length = ref["logical_bytes"]
                end = offset + length
                require(
                    end <= scratch["bytes"] <= scratch["limit_bytes"],
                    "CONVERSION_SCRATCH",
                    "Exceeded the approved temporary space",
                )
                stream.seek(offset)
                with members(binding, ref, progress.recovery_callback()) as rows:
                    progress.phase("Decode input " + ref["package_id"], length, "bytes")
                    for row, payload in rows:
                        require(
                            stream.tell() + row["size"] <= end,
                            "CONVERSION_SCRATCH",
                            "Decoded member exceeds the package boundary",
                        )
                        _verify_input(row, payload, progress, stream)
                stream.flush()
                require(stream.tell() == end, "CONVERSION_SHORT", "Incomplete decoded package")
                ref["_cache"] = stream, offset
                saved.append(ref)
                offset = end

        try:
            yield prepare
        finally:
            for ref in saved:
                del ref["_cache"]


def _positions(store, binding, sequence, streams, callback):
    for ref in sequence:
        key = ref["_key"]
        reader = members(binding, ref, callback) if streams is not None else nullcontext()
        with reader as rows, membership.identities(store, ref["_plan"], ref["package_id"]) as ids:
            if streams is not None:
                streams[key] = rows
            try:
                for row in ids:
                    yield row["id"], key
            finally:
                if streams is not None:
                    del streams[key]


def _align(positions, wanted, progress):
    """Review and execution use exactly the same ordered coverage test."""
    target = next(wanted, None)
    last = 0
    for node, key in positions:
        progress.check()
        require(
            node > last,
            "CONVERSION_PLAN",
            "Input packages overlap. Choose disjoint groups.",
            node=node,
        )
        require(
            target is None or node <= target["id"],
            "CONVERSION_MISSING",
            "Input sets do not cover every requested member",
        )
        last = node
        selected = target is not None and target["id"] == node
        yield key, selected
        if selected:
            target = next(wanted, None)
    require(target is None, "CONVERSION_MISSING", "Input sets do not cover every requested member")


def _merge(positions, wanted, streams, progress):
    for key, selected in _align(positions, wanted, progress):
        row, payload = take(streams[key])
        if selected:
            yield row, payload
        else:
            _verify_input(row, payload, progress)


@contextmanager
def _routing(store, plan_id, pid, schedule, progress, binding=None, streams=None):
    with ExitStack() as stack:
        inputs = []
        for sequence in schedule:
            positions = _positions(store, binding, sequence, streams, progress.recovery_callback())
            inputs.append(stack.enter_context(closing(positions)))
        wanted = stack.enter_context(membership.identities(store, plan_id, pid))
        yield heapq.merge(*inputs), wanted


@contextmanager
def ordered_input(store, plan_id, pid, binding, refs, progress):
    if not isinstance(refs, tuple):
        with members(binding, refs, progress.recovery_callback()) as rows:
            yield rows
        return
    # Leave each decoder open until the writer has consumed its current member.
    streams = {}
    schedule = _schedule(store, refs, progress, allow_cache=any("_cache" in r for r in refs))
    require(
        sum(any("_cache" not in r for r in lane) for lane in schedule) <= MAX_INPUTS,
        "CONVERSION_FAN_IN",
        "Prepared inputs exceed the decoder limit",
    )
    with _routing(store, plan_id, pid, schedule, progress, binding, streams) as (positions, wanted):
        rows = _merge(positions, wanted, streams, progress)
        yield rows
        require(next(rows, None) is None, "CONVERSION_EXTRA", "Unexpected output member")
