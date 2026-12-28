"""Stream TAR, ZIP and 7z archives, commit verified packages, and publish portable catalogues."""

from __future__ import annotations

from . import codec_pipes, membership, resources, seven
from . import execution_evidence
import contextlib
import gzip
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import tarfile
import threading
import zipfile
from decimal import Decimal
from pathlib import Path
from . import (
    __version__,
    build_history,
    capacity,
    catalogue_format,
    conversion,
    conversion_cache,
    kit_publication,
    parity,
    staging_space,
    storage_capabilities,
    storage_probe,
)
from . import preservation as preservation_profiles
from . import recovery, recovery_commands, native_command_recipes
from .planning import Policy, package_path, validate_plan
from .traversal import directory_stat
from .util import (
    Problem,
    CHUNK,
    atomic_json,
    canonical,
    digest,
    disjoint,
    ensure_directories,
    fsync_dir,
    hash_file,
    json_read,
    no_links,
    now,
    partial_sibling,
    regular_source,
    require,
    root_identity,
    uid,
    within,
)

EXTENSIONS = {
    "none": ".tar",
    "gzip": ".tar.gz",
    "bzip2": ".tar.bz2",
    "xz": ".tar.xz",
    "zstd": ".tar.zst",
    **dict.fromkeys(recovery.ZIP_METHODS, ".zip"),
    **dict.fromkeys(recovery.SEVEN_METHODS, ".7z"),
}


def staging_location(path):
    """Bind the existing ancestor, including when the planned set is absent."""
    ancestor = no_links(Path(path), missing_ok=True)
    while not ancestor.exists():
        ancestor = ancestor.parent
    require(ancestor.is_dir(), "STAGING_PARENT", "Staging ancestor is not a directory")
    return {"path": str(ancestor), "identity": root_identity(ancestor)}


def check_staging_location(binding):
    """A removed drive or replaced directory cannot redirect approved writes."""
    path = no_links(Path(binding["path"]))
    require(
        path.is_dir() and root_identity(path) == binding["identity"],
        "STAGING_CHANGED",
        "Staging directory identity changed; reconnect the intended disk and review retained partials",
        path=str(path),
    )


class CountWriter:
    def __init__(self, stream):
        self.stream, self.done = stream, 0

    def write(self, data):
        written = self.stream.write(data)
        if written is None:
            written = len(data)
        self.done += written
        return written


def _check_zstd_exit(code, errors):
    if code == 0:
        return
    message = "Zstandard encoder failed"
    if code < 0 and -code == getattr(signal, "SIGXFSZ", None):
        message = "Zstandard hit the output file size limit. Check the process limit or plan smaller archives."
    errors.seek(0)
    raise Problem(
        "ENCODER_FAILED",
        message,
        returncode=code,
        stderr=errors.read(4096).decode(errors="replace"),
    )


@contextlib.contextmanager
def encoded_writer(path, codec, level, progress=None, *, input_bytes=None):
    require(
        codec in EXTENSIONS and codec not in recovery.CONTAINER_METHODS,
        "CODEC",
        "Unsupported encoder",
    )
    proc = None
    stop_monitor = threading.Event()
    monitor = None
    with path.open("xb") as raw, recovery.temporary_file("archivist-encoder-") as errors:
        stream = raw
        try:
            if codec == "gzip":
                stream = gzip.GzipFile(
                    filename="", fileobj=raw, mode="wb", compresslevel=level, mtime=0
                )
            elif codec == "bzip2":
                stream = recovery.wrapper_module(codec).BZ2File(raw, "wb", compresslevel=level)
            elif codec == "xz":
                module = recovery.wrapper_module(codec)
                stream = module.LZMAFile(
                    raw, "wb", format=module.FORMAT_XZ, preset=level, check=module.CHECK_CRC64
                )
            elif codec == "zstd":
                exe = shutil.which("zstd")
                require(
                    exe is not None,
                    "ZSTD_MISSING",
                    "Install zstd or explicitly choose plain TAR/gzip; no silent substitution",
                )
                proc = execution_evidence.start(
                    native_command_recipes.zstd_encode(
                        exe, level, resources.zstd_threads(input_bytes, level)
                    ),
                    stdin=subprocess.PIPE,
                    stdout=raw,
                    stderr=errors,
                    shell=False,
                )
                stream = proc.stdin
                if progress is not None and codec_pipes.POLLABLE:
                    stream = codec_pipes.PipeWriter(proc.stdin, progress.check)
                elif progress is not None:
                    # GUI cancellation cannot interrupt a worker blocked while
                    # a stalled encoder holds a full stdin pipe. Killing this
                    # owned child releases that write; finally always reaps it.
                    def watch_cancellation():
                        while not stop_monitor.wait(0.1):
                            stopping = False
                            try:
                                progress.check()
                            except Problem:
                                stopping = True
                            if stopping:
                                try:
                                    if proc.poll() is None:
                                        proc.kill()
                                except OSError:
                                    pass
                                return

                    watcher = threading.Thread(target=watch_cancellation, daemon=True)
                    try:
                        watcher.start()
                    except RuntimeError as exc:
                        raise Problem(
                            "ENCODER_RESOURCES",
                            "Cannot start the encoder cancellation monitor. Free resources and retry.",
                        ) from exc
                    monitor = watcher
            counter = CountWriter(stream)
            yield counter
            if progress is not None:
                progress.check()
            if stream is not raw:
                stream.close()
            if proc:
                code = (
                    codec_pipes.wait_for_exit(proc, progress.check, 120)
                    if isinstance(stream, codec_pipes.PipeWriter)
                    else proc.wait(timeout=120)
                )
                _check_zstd_exit(code, errors)
            raw.flush()
            os.fsync(raw.fileno())
        except BaseException as exc:
            if progress is not None:
                progress.check()
            # A child can reach its output limit while we are still feeding it.
            # Only replace a broken pipe if we can observe a failed encoder.
            if isinstance(exc, BrokenPipeError) and proc is not None:
                try:
                    code = proc.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                else:
                    _check_zstd_exit(code, errors)
            raise
        finally:
            stop_monitor.set()
            if monitor is not None:
                monitor.join(timeout=1)
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()
            if stream is not raw and not stream.closed:
                try:
                    stream.close()
                except (BrokenPipeError, OSError):
                    pass


class HashReader:
    def __init__(self, stream, progress, path):
        self.stream, self.p, self.path = stream, progress, path
        self.hash = hashlib.sha256()
        self.done = 0

    def read(self, n=-1):
        self.p.check()
        data = self.stream.read(n if n >= 0 else CHUNK)
        self.hash.update(data)
        self.done += len(data)
        self.p.advance(len(data), self.path)
        return data


def source_check(st, node, rebound=False):
    require(stat.S_ISREG(st.st_mode), "SOURCE_TYPE", "Source is not a regular file")
    require(
        st.st_size == node["size"],
        "SOURCE_SIZE_CHANGED",
        "File length changed since scan",
        node=node["id"],
    )
    require(
        node["mtime_ns"] is not None and st.st_mtime_ns == node["mtime_ns"],
        "SOURCE_TIME_CHANGED",
        "File timestamp changed or was not recorded",
        node=node["id"],
    )
    if not rebound:
        if node["device"] is not None:
            require(
                str(st.st_dev) == node["device"],
                "SOURCE_DEVICE_CHANGED",
                "File device changed; explicitly rebind and revalidate the source",
            )
        if node["inode"] is not None:
            require(
                str(st.st_ino) == node["inode"],
                "SOURCE_OBJECT_CHANGED",
                "File object identity changed since scan",
                node=node["id"],
            )
    attrs = getattr(st, "st_file_attributes", 0)
    require(
        not attrs & (0x400 | 0x1000 | 0x4000 | 0x40000 | 0x400000),
        "SOURCE_ATTRIBUTE",
        "Source became a reparse/offline/encrypted/recall object",
    )


def source_consistency(store, sources, progress, *, validate=True):
    """Bind snapshot claims to current owned, read-only snapshot evidence."""
    fields = (
        "id",
        "path",
        "source",
        "filesystem_uuid",
        "source_identity",
        "snapshot_identity",
        "created_at",
        "consistency",
    )
    result = {}
    for source in sources:
        observation = store.need("snapshots", source["snapshot_id"])
        record = json.loads(observation["provenance"]).get("filesystem_snapshot")
        if record is None:
            result[source["snapshot_id"]] = {
                "mode": "live",
                "consistency": "Per-file checked live reads; no cross-file snapshot guarantee",
            }
            continue
        require(
            isinstance(record, dict) and all(key in record for key in fields),
            "SNAPSHOT_PROVENANCE",
            "Observation has incomplete snapshot evidence; rescan from an owned snapshot",
        )
        stable = {key: record[key] for key in fields}
        if validate:
            from . import snapshots

            actual = snapshots.inspect(store, record["id"], progress)
            require(
                stable == {key: actual.get(key) for key in fields}
                and no_links(Path(source["root"])) == no_links(Path(record["path"])),
                "SNAPSHOT_PROVENANCE",
                "Snapshot no longer matches this observation or source binding",
            )
        result[source["snapshot_id"]] = {"mode": "filesystem-snapshot", **stable}
    return result


def _archive_features(packages, policy, preservation, parity_percent):
    """Describe the whole immutable plan, even for partial publication."""
    features = preservation_profiles.features(preservation)
    fields = {}
    if parity_percent:
        features.append("par2-sidecars-v1")
    codecs = {package["codec"] for package in packages}
    if codecs.intersection(recovery.SEVEN_METHODS):
        fields["seven_payloads"] = True
        features.append(recovery.SEVEN_FEATURE)
    if codecs.intersection(recovery.ZIP_METHODS):
        fields["zip_payloads"] = True
        features.append(recovery.ZIP_FEATURE)
    filters = sorted(codecs.intersection(recovery.TAR_FILTERS))
    if filters:
        fields["tar_filters"] = filters
        features.append(recovery.TAR_FILTER_FEATURE)
    if any(policy.headers(package) != "pax" for package in packages):
        fields["tar_format"] = policy.tar_format
        features.append(recovery.TAR_HEADER_FEATURE)
    return features, fields


def _reader_limit(index):
    """Keep the original reader's promises when resuming an older partial stage."""
    if index is None or recovery.LARGE_OBJECT_CAPABILITY in index.get("helper_capabilities", ()):
        return recovery.MAX_BYTES
    return recovery.LEGACY_OBJECT_BYTES


def _check_lengths(limit, *lengths):
    require(
        max(lengths) <= limit,
        "OBJECT_LENGTH",
        "This recovery helper cannot read an object that large. "
        "Choose smaller packages or start a new stage with the current reader.",
        maximum_bytes=limit,
    )


def _check_receipt_lengths(limit, receipt):
    _check_lengths(
        limit,
        receipt["artifact_bytes"],
        receipt["manifest_bytes"],
        receipt["logical_bytes"],
        receipt.get("tar_bytes", 0),
        receipt.get("native_streams", {}).get("bytes", 0),
        *(item["bytes"] for item in receipt.get("sidecars", ())),
    )


def _require_reader(index, planned, features):
    """Check retained reader promises before extending a set and again at publication."""
    capabilities = index.get("helper_capabilities", [])
    require(
        planned <= recovery.LEGACY_PLAN_COUNT or recovery.LARGE_PLAN_CAPABILITY in capabilities,
        "PLAN_HELPER",
        "The existing helper cannot read this plan count. Build into a new stage.",
    )
    for feature, code, label in (
        (recovery.SEVEN_FEATURE, "SEVEN_HELPER", "7z"),
        (recovery.ZIP_FEATURE, "ZIP_HELPER", "ZIP"),
        (recovery.TAR_FILTER_FEATURE, "TAR_HELPER", "bzip2/XZ"),
        (recovery.TAR_HEADER_FEATURE, "TAR_HELPER", "the planned TAR headers"),
        (recovery.NATIVE_FEATURE, "NATIVE_HELPER", "native streams"),
    ):
        require(
            feature not in features or feature in capabilities,
            code,
            f"This recovery helper cannot read {label}. Build into a new stage.",
        )


def _staged_paths(output, packages, namespaces, depth, preservation, progress):
    for package in packages:
        progress.check()
        relative = package_path(namespaces[package["snapshot_id"]], package, depth)
        # Check the reader contract as well as the longer, private writer path.
        longest = max(
            "members.jsonl.gz",
            "payload" + EXTENSIONS[package["codec"]],
            "native-streams.bin" if preservation in preservation_profiles.NATIVE else "",
            key=len,
        )
        folder = output.joinpath(*recovery.parts(relative + "/" + longest)[:-1])
        temporary = partial_sibling(folder, hidden=True, preview=True)
        yield partial_sibling(temporary / "receipt.json", preview=True)


def _build_packages(store, plan_id, requested, progress):
    """Read full rows for the request and its source directory evidence."""
    if not requested:
        return store.rows("SELECT * FROM packages WHERE plan_id=? ORDER BY kind,id", (plan_id,))

    selected, owners, unknown = [], set(), []
    for ident in requested:
        progress.check()
        package = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, ident))
        if package is None:
            unknown.append(ident)
        else:
            selected.append(package)
            owners.add(package["snapshot_id"])
    require(not unknown, "PACKAGE", "Unknown selected package", unknown=sorted(unknown))
    for directory in store.db.execute(
        "SELECT * FROM packages WHERE plan_id=? AND kind='directories'", (plan_id,)
    ):
        progress.check()
        if directory["id"] not in requested and directory["snapshot_id"] in owners:
            selected.append(dict(directory))
    selected.sort(key=lambda package: (package["kind"], package["id"]))
    return selected


def _check_build_path(store, output, build_id):
    """An empty mount point may still be reserved for a disconnected set."""
    recorded = store.one("SELECT id FROM builds WHERE path=?", (str(output),))
    require(
        recorded is None or recorded["id"] == build_id,
        "STAGING_CHANGED",
        "This folder belongs to another recorded set. Reconnect the original staging disk, "
        "use Reconnect staging if it moved, or choose a new folder for this set.",
        path=str(output),
    )


def preflight_build(
    store,
    plan_id,
    output,
    progress,
    packages=None,
    accept_exclusions=False,
    *,
    preservation=preservation_profiles.BASE,
    parity_percent=0,
    from_archive=None,
    conversion_scratch=0,
):
    preservation_profiles.known_profile(preservation)
    parity.check_options(parity_percent, require_tool=False)
    plan, policy, counts = validate_plan(store, plan_id, progress)
    output = no_links(Path(output), missing_ok=True)
    output_location = staging_location(output.parent)
    staging_rebind_id = None
    requested = set(packages or [])
    # The retained reader must support future groups too. Its requirements
    # depend only on the distinct formats and the verified package count.
    formats = catalogue_format.PlanPackages(store, plan_id).formats()
    require(
        preservation == preservation_profiles.BASE
        or not any(p["codec"] in recovery.ZIP_METHODS for p in formats),
        "ZIP_PROFILE",
        "ZIP packages require ordinary files and paths. Choose PAX for extended or native metadata.",
    )
    require(
        preservation == preservation_profiles.BASE
        or not any(p["codec"] in recovery.SEVEN_METHODS for p in formats),
        "SEVEN_PROFILE",
        "7z requires ordinary files. Choose PAX for extended or native metadata.",
    )
    require(
        preservation == preservation_profiles.BASE or policy.tar_format == "pax",
        "TAR_PROFILE",
        "GNU TAR and USTAR store ordinary files. Choose PAX for extended or native metadata.",
    )
    # Reject a format mismatch consistently, even on a host without xattr capture.
    preservation_profiles.check_profile(preservation, require_capture=False)
    selected = _build_packages(store, plan_id, requested, progress)
    owners = {p["snapshot_id"] for p in selected}
    require(selected, "NO_PACKAGES", "No packages selected")
    # A partial operation depends on its selected observations, not every source
    # that happens to be present in the larger saved plan.
    source_errors = exclusions = 0
    for sid in owners:
        source_counts = json.loads(store.need("snapshots", sid)["counts"])
        source_errors += source_counts.get("errors", 0)
        exclusions += source_counts.get("excluded", 0)
    require(
        not source_errors,
        "SOURCE_ERRORS",
        "Selected source has unresolved inventory errors. Rescan or correct the source before building.",
        errors=source_errors,
    )
    require(
        not exclusions or accept_exclusions,
        "EXCLUSIONS",
        "Review and explicitly accept recorded exclusions before building",
        excluded=exclusions,
    )
    require(
        not any(p["status"] == "BLOCKED" for p in selected),
        "PACKAGE_LIMIT",
        "Selected package exceeds the configured maximum; revise the plan",
    )
    # Every known source constrains output placement, even when another source
    # is intentionally offline for a partial build. Missing roots need no I/O.
    for recorded in store.source_roots(distinct=True):
        progress.check()
        root = no_links(Path(recorded), missing_ok=True)
        require(
            disjoint(root, output),
            "OUTPUT_OVERLAP",
            "Staging output must be disjoint from all plan source roots",
            root=recorded,
            output=str(output),
        )
    sources = [
        dict(source)
        for source in store.db.execute(
            "SELECT s.*,ps.snapshot_id,ps.namespace FROM plan_sources ps "
            "JOIN snapshots sn ON sn.id=ps.snapshot_id JOIN sources s ON s.id=sn.source_id "
            "WHERE ps.plan_id=?",
            (plan_id,),
        )
        if source["snapshot_id"] in owners
    ]
    require(
        type(conversion_scratch) is int
        and 0 <= conversion_scratch <= 2**63 - 1
        and (not conversion_scratch or from_archive is not None),
        "CONVERSION_SCRATCH",
        "Choose input archives and a nonnegative temporary byte limit",
    )
    origin, reads = (
        conversion.review(
            store,
            from_archive,
            output,
            selected,
            sources,
            preservation,
            parity_percent,
            progress,
            scratch_limit=conversion_scratch,
        )
        if from_archive is not None
        else (None, None)
    )
    require(
        not within(store.root, output), "OUTPUT_WORKSPACE", "Output cannot contain the workspace"
    )
    if output.exists():
        marker = output / "BUILD.json"
        require(
            marker.is_file(),
            "OUTPUT_EXISTS",
            "Existing output is not an owned compatible build; choose a new directory",
        )
        state = json_read(marker)
        from . import build_rebind

        build_rebind.require_idle(store, state.get("id"))
        _check_build_path(store, output, state.get("id"))
        staging_rebind_id = state.get("staging_rebind_id")
        require(
            conversion.same_input(state.get("conversion"), origin),
            "CONVERSION_RESUME",
            "Resume with the same approved archive input or choose a new output",
        )
        require(
            state.get("plan_fingerprint") == plan["fingerprint"],
            "OUTPUT_PLAN",
            "Output belongs to another plan",
        )
        require(
            state.get("preservation", preservation_profiles.BASE) == preservation
            and state.get("parity_percent", 0) == parity_percent,
            "OUTPUT_OPTIONS",
            "Existing build has different preservation or parity options; choose a new output",
        )
        if "staging_location" in state:
            saved_location = state["staging_location"]
            require(
                isinstance(saved_location, dict)
                and isinstance(saved_location.get("path"), str)
                and isinstance(saved_location.get("identity"), dict),
                "STAGING_BINDING",
                "Build has an invalid staging identity record",
            )
            anchor = no_links(Path(saved_location["path"]))
            require(
                within(output.parent, anchor),
                "STAGING_BINDING",
                "Build staging identity is not an ancestor of its output",
            )
            # Retain the original anchor when this build created intermediate
            # directories. Retry must not demand approval merely for its own
            # durable progress; replacing that original anchor still refuses.
            output_location = saved_location
    else:
        _check_build_path(store, output, None)
    check_staging_location(output_location)
    storage = storage_capabilities.inspect_path(output_location["path"], "staging")
    require(storage["read_only"] is not True, "STAGING_READ_ONLY", "Staging volume is read-only")
    require(
        "ltfs" not in str(storage["filesystem"]["driver"]).lower(),
        "STAGING_LTFS",
        "Build on a staging disk, then use the mounted-LTFS copy protocol",
    )
    parent = output
    while not parent.exists():
        parent = parent.parent
    remaining = selected
    # Completed package directories are reusable, not assumed safe without a readback.
    kit_view = kit_publication.inspect(output, recovery_progress(progress))
    if kit_view["index"] is not None:
        old = kit_view["index"]
        require(
            old["build_id"] == state["id"]
            and old["plan_id"] == plan_id
            and old.get("converted_from") == conversion.lineage(origin)
            and old["plan_fingerprint"] == plan["fingerprint"],
            "BUILD_IDENTITY",
            "Sealed catalogue does not match the owned build marker and plan",
        )
        if not kit_view["pending"]:
            build_history.validate(
                store, old, hash_file(output / "ARCHIVE.json"), allow_extension=True
            )
        existing = {r["package_id"] for r in old.get("packages", [])}
        remaining = [package for package in selected if package["id"] not in existing]
        if remaining:
            features, _ = _archive_features(formats, policy, preservation, parity_percent)
            _require_reader(old, counts["packages"], features)
    namespaces = {src["snapshot_id"]: src["namespace"] for src in sources}
    storage_capabilities.check_archive_paths(
        storage,
        output,
        _staged_paths(output, remaining, namespaces, policy.outer_depth, preservation, progress),
    )
    unsealed = build_history.pending_packages(
        output,
        plan_id,
        remaining,
        namespaces,
        policy,
        preservation,
        parity_percent,
        progress,
    )
    pending = {ref["package_id"]: ref["receipt_sha256"] for ref, _ in unsealed}
    remaining = [p for p in remaining if p["id"] not in pending]
    if remaining:
        parity.check_options(parity_percent)
    active_ids = {p["snapshot_id"] for p in remaining}
    active_sources = [s for s in sources if s["snapshot_id"] in active_ids]
    for src in () if origin else active_sources:
        root = no_links(Path(src["root"]))
        require(
            root.is_dir(), "SOURCE_OFFLINE", "Source directory is unavailable", root=src["root"]
        )
        require(
            disjoint(root, output),
            "OUTPUT_OVERLAP",
            "Staging output must be disjoint from source roots",
            root=src["root"],
            output=str(output),
        )
        identity = json.loads(src["identity"])
        require(
            not identity.get("unbound"),
            "SOURCE_UNBOUND",
            "Imported source is not bound. Explicitly bind its source ID before building.",
            source=src["id"],
        )
        if not identity.get("unbound"):
            actual = root_identity(root)
            require(
                all(actual[k] == identity.get(k) for k in ("device", "inode", "platform")),
                "SOURCE_ROOT_CHANGED",
                "Source root identity changed; explicitly bind the source to the intended location",
                source=src["id"],
            )
    consistency = source_consistency(store, sources, progress, validate=False)
    if origin is None:
        source_consistency(store, active_sources, progress)
    metadata_review = (
        preservation_profiles.estimate(
            store, plan_id, remaining, sources, progress, profile=preservation
        )
        if preservation != preservation_profiles.BASE
        else None
    )
    receipt_extras = reads["receipt_lineage_bytes"] if reads else {}
    controls = staging_space.Controls(store, plan_id, outer_depth=policy.outer_depth)
    if controls.needs_groups and kit_view["index"] is not None and (remaining or pending):
        require(
            recovery.DIRECTORY_GROUPS in kit_view["index"].get("helper_capabilities", ()),
            "CATALOGUE_HELPER",
            "Directory dependencies need a newer reader. Choose a fresh staging directory.",
        )
    if remaining or pending or kit_view["pending"]:
        rows = sum(controls.row(pkg) for pkg in remaining)
        rows += sum(controls.row(pkg) for pkg in selected if pkg["id"] in pending)
        allowance = controls.reserve(
            rows,
            retained=staging_space.existing_bytes(output),
            lineage=len(canonical(origin)) if origin else 0,
        )
    else:
        allowance = staging_space.JOURNAL
    staging = capacity.staging_requirement(
        remaining,
        parity_percent,
        preservation,
        metadata_review["package_bytes"] if metadata_review else None,
        receipt_extras=receipt_extras,
        control_bytes=allowance,
    )
    file_limit = storage_capabilities.effective_file_limit(None, storage)
    reader_limit = _reader_limit(kit_view["index"])
    largest_estimate = 0
    for package in remaining:
        extra = metadata_review["package_bytes"].get(package["id"], 0) if metadata_review else 0
        native_bytes = (
            metadata_review.get("stream_bytes_by_package", {}).get(package["id"], 0)
            if metadata_review
            else 0
        )
        manifest_extra = extra - native_bytes
        tar_extra = manifest_extra if preservation == preservation_profiles.XATTRS else 0
        footprint = capacity.estimated_footprint(
            package,
            extra_tar_bytes=tar_extra,
            extra_receipt_bytes=receipt_extras.get(package["id"], 0),
        )
        require(
            footprint["receipt_bytes"] <= recovery.MAX_JSON,
            "RECEIPT_LIMIT",
            "Input history exceeds the package receipt allowance. Merge smaller groups first.",
            package=package["id"],
        )
        encoded = footprint["artifact_bytes"] + tar_extra
        manifest = footprint["manifest_bytes"] + manifest_extra
        largest = max(
            encoded,
            manifest,
            native_bytes,
            parity.estimate_bytes(encoded + manifest + native_bytes, parity_percent),
            footprint["receipt_bytes"],
        )
        _check_lengths(
            reader_limit, package["estimated_bytes"] + tar_extra, encoded, manifest, native_bytes
        )
        largest_estimate = max(largest_estimate, largest)
        require(
            file_limit is None or largest <= file_limit,
            "STAGING_FILE_LIMIT",
            "Estimated package objects exceed the staging filesystem's per-file limit; choose a capable disk or smaller packages",
            package=package["id"],
            estimated_largest_file_bytes=largest,
            max_file_bytes=file_limit,
        )
    need = staging["required_bytes"]
    conversion_cache.check_space((reads or {}).get("scratch"), parent, need)
    free = shutil.disk_usage(parent).free
    require(
        free >= need,
        "STAGING_SPACE",
        "Insufficient estimated staging space",
        estimated_required=need,
        available=free,
    )
    for codec in recovery.TAR_FILTERS:
        if any(
            p["codec"] == codec or (codec == "xz" and p["codec"] == "7z-lzma2") for p in selected
        ):
            try:
                recovery.wrapper_module(codec)
            except recovery.RecoveryError as exc:
                require(False, "CODEC_MISSING", str(exc))
    if any(p["codec"] == "zstd" for p in selected):
        require(
            shutil.which("zstd") is not None,
            "ZSTD_MISSING",
            "This plan needs zstd. Install it or create a plain-TAR/gzip revision.",
        )
    summary = {
        "operation": "build",
        **({"conversion": origin, "conversion_reads": reads} if origin else {}),
        "plan_id": plan_id,
        "plan_fingerprint": plan["fingerprint"],
        "output": str(output),
        "staging_location": output_location,
        "staging_rebind_id": staging_rebind_id,
        "storage_inspection": storage,
        "storage_binding": storage["binding"],
        "effective_max_file_bytes": file_limit,
        "estimated_largest_file_bytes": largest_estimate,
        "reader_object_limit": reader_limit,
        "packages": [p["id"] for p in selected],
        "unsealed_package_receipts": pending,
        "estimated_required_bytes": need,
        "capacity_breakdown": staging,
        "free_bytes": free,
        "excluded_observations": exclusions,
        "accept_exclusions": bool(accept_exclusions),
        "preservation": preservation,
        "parity_percent": parity_percent,
        "extended_metadata_review": metadata_review,
        "consistency_evidence": consistency,
        "kit_publication": {key: value for key, value in kit_view.items() if key != "index"},
        "source_roots": [
            {"id": s["id"], "root": s["root"], "identity": json.loads(s["identity"])}
            for s in sources
        ],
        "contract": preservation_profiles.description(preservation),
    }
    # Free-space fluctuations are not approval identity; all capacities are checked again.
    binding = {
        k: v
        for k, v in summary.items()
        if k
        not in (
            "estimated_required_bytes",
            "capacity_breakdown",
            "free_bytes",
            "kit_publication",
            "storage_inspection",
            "estimated_largest_file_bytes",
        )
    }
    summary["approval"] = digest(binding)
    summary["approval_components"] = {key: digest(value) for key, value in binding.items()}
    return summary


TAR_FORMATS = {"pax": tarfile.PAX_FORMAT, "gnu": tarfile.GNU_FORMAT, "ustar": tarfile.USTAR_FORMAT}


@contextlib.contextmanager
def _payload_writer(path, package, progress, tar_format):
    if package["codec"] in recovery.CONTAINER_METHODS:
        with path.open("xb") as raw:
            if package["codec"] in recovery.SEVEN_METHODS:
                writer = seven.Writer(raw, package["codec"], package["level"])
                yield writer, None
                writer.finish()
            else:
                with zipfile.ZipFile(raw, "w", allowZip64=True) as archive:
                    yield archive, None
            raw.flush()
            os.fsync(raw.fileno())
        return
    with encoded_writer(
        path, package["codec"], package["level"], progress, input_bytes=package["estimated_bytes"]
    ) as encoded:
        with tarfile.open(
            fileobj=encoded,
            mode="w|",
            encoding="utf-8",
            format=TAR_FORMATS[tar_format],
            bufsize=CHUNK,
        ) as tar:
            tar.copybufsize = CHUNK
            yield tar, encoded


def tar_info(name, mode, mtime, tar_format):
    """Shared basic header for the writer and small-file sample trials."""
    t = tarfile.TarInfo(name)
    t.uid = t.gid = 0
    t.uname = t.gname = ""
    t.mode = mode & 0o777
    t.mtime = mtime // 1_000_000_000
    if tar_format == "pax":
        t.pax_headers = {"mtime": str(Decimal(mtime) / Decimal(1_000_000_000))}
    return t


def _zip_file(archive, package, record, reader):
    info = zipfile.ZipInfo(record["name"], recovery.zip_time(record["mtime_ns"]))
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | record["mode"]) << 16
    info.compress_type = recovery.ZIP_METHODS[package["codec"]]
    if info.compress_type == zipfile.ZIP_DEFLATED:
        if hasattr(info, "compress_level"):
            info.compress_level = package["level"]
        else:
            # Python 3.8–3.12 expose the per-entry level under its former name.
            info._compresslevel = package["level"]
    info.file_size = record["size"]
    with archive.open(info, "w", force_zip64=info.file_size >= zipfile.ZIP64_LIMIT) as output:
        while reader.done < record["size"]:
            data = reader.read(min(CHUNK, record["size"] - reader.done))
            require(data, "SOURCE_SHORT", "Source became shorter during ZIP packaging")
            output.write(data)


def build_package(
    store,
    plan_id,
    package,
    root,
    namespace,
    folder,
    relative_folder,
    maximum,
    progress,
    rebound=False,
    preservation=preservation_profiles.BASE,
    parity_percent=0,
    output_guard=None,
    maximum_file=None,
    tar_format="pax",
    origin=None,
    parent_ref=None,
    reader_limit=recovery.MAX_BYTES,
):
    require(
        tar_format == "pax"
        or (
            tar_format in recovery.TAR_HEADERS
            and preservation == preservation_profiles.BASE
            and package["kind"] == "data"
            and package["codec"] not in recovery.CONTAINER_METHODS
        ),
        "TAR_PROFILE",
        "Invalid TAR profile",
    )
    preservation_profiles.check_profile(preservation)
    zipped = package["codec"] in recovery.ZIP_METHODS
    is_seven = package["codec"] in recovery.SEVEN_METHODS
    if is_seven or zipped:
        require(
            preservation == preservation_profiles.BASE
            and package["kind"] == "data"
            and 0 < package["file_count"] <= recovery.payload_member_limit(package["codec"]),
            "SEVEN_PROFILE" if is_seven else "ZIP_PROFILE",
            "Unsupported container package or preservation policy",
        )
    observation = store.need("snapshots", package["snapshot_id"])
    hash_required = json.loads(observation["provenance"]).get("hash_files", False)
    capacity.require_readable_count(package["file_count"] + package["dir_count"])
    parity.check_options(parity_percent)
    if output_guard is not None:
        output_guard()
    temp = partial_sibling(folder, hidden=True)
    temp.mkdir(parents=True, mode=0o700)
    artifact = temp / ("payload" + EXTENSIONS[package["codec"]])
    manifest = temp / "members.jsonl.gz"
    native_path = (
        temp / "native-streams.bin" if preservation in preservation_profiles.NATIVE else None
    )
    member_count = logical_bytes = 0
    progress.phase(
        "Build " + package["id"],
        None if native_path is not None else package["logical_bytes"],
        "bytes",
    )
    with manifest.open("xb") as raw_manifest:
        with contextlib.ExitStack() as stack:
            native_sink = (
                stack.enter_context(native_path.open("xb")) if native_path is not None else None
            )
            rows = stack.enter_context(
                gzip.GzipFile(filename="", fileobj=raw_manifest, mode="wb", mtime=0)
            )
            parent_rows = (
                stack.enter_context(
                    conversion.ordered_input(
                        store, plan_id, package["id"], origin, parent_ref, progress
                    )
                )
                if origin
                else None
            )
            with _payload_writer(artifact, package, progress, tar_format) as (archive, encoded):
                with membership.ordered(store, plan_id, package["id"]) as member_rows:
                    for row in member_rows:
                        node = dict(row)
                        progress.check()
                        relative = store.observed_path(node)
                        name = namespace + ("/" + relative if relative else "")
                        mode = preservation_profiles.member_mode(node)
                        mtime = node["mtime_ns"]
                        if parent_rows is not None:
                            prior, payload = conversion.take(parent_rows)
                            if mtime is None and node["kind"] == "directory":
                                mtime = prior["mtime_ns"]
                        elif node["kind"] == "directory":
                            source = root.joinpath(*relative.split("/")) if relative else root
                            observed = directory_stat(source)
                            require(
                                stat.S_ISDIR(observed.st_mode),
                                "DIRECTORY_CHANGED",
                                "Recorded directory is not present",
                                path=relative,
                            )
                            # Inferred directories have no recorded time; disclose build-time observation.
                            if mtime is None:
                                mtime = observed.st_mtime_ns
                        require(
                            mtime is not None,
                            "MTIME_UNKNOWN",
                            "A file modification time is required",
                        )
                        t = tar_info(name, mode, mtime, tar_format)
                        record = preservation_profiles.member_record(
                            name, relative, node, mode, mtime
                        )
                        if parent_rows is not None:
                            require(
                                all(prior.get(k) == value for k, value in record.items())
                                and (payload is None) == (node["kind"] == "directory"),
                                "CONVERSION_MEMBER",
                                "Input manifest differs from the saved inventory",
                                path=relative,
                            )
                        if node["kind"] == "directory":
                            t.type = tarfile.DIRTYPE
                            t.size = 0
                            if preservation != preservation_profiles.BASE:
                                with recovery.native_owner(source) as fd:
                                    require(
                                        stat.S_ISDIR(os.fstat(fd).st_mode),
                                        "DIRECTORY_CHANGED",
                                        "Source directory changed before metadata capture",
                                    )
                                    if preservation == preservation_profiles.XATTRS:
                                        captured = preservation_profiles.capture(fd, t, record)
                                    else:
                                        captured = preservation_profiles.native_begin(
                                            source, fd, preservation
                                        )
                                    archive.addfile(t)
                                    if preservation == preservation_profiles.XATTRS:
                                        preservation_profiles.unchanged(fd, captured)
                                    else:
                                        record["native_metadata"] = (
                                            preservation_profiles.native_finish(
                                                source,
                                                fd,
                                                preservation,
                                                captured,
                                                native_sink,
                                                progress,
                                                maximum_file=maximum_file,
                                            )
                                        )
                            else:
                                archive.addfile(t)
                        else:
                            expected_hash = node["sha256"]
                            if hash_required or expected_hash is not None:
                                require(
                                    recovery.sha_text(expected_hash),
                                    "SCAN_HASH_EVIDENCE",
                                    "Missing or invalid scan digest. Review the observation before rebuilding.",
                                    path=relative,
                                )
                            t.type = tarfile.REGTYPE
                            t.size = node["size"]
                            incoming = (
                                contextlib.nullcontext((payload, None))
                                if parent_rows is not None
                                else regular_source(root, relative)
                            )
                            with incoming as (stream, opened):
                                if opened is not None:
                                    source_check(opened, node, rebound)
                                if preservation == preservation_profiles.XATTRS:
                                    captured = preservation_profiles.capture(
                                        stream.fileno(), t, record
                                    )
                                elif preservation in preservation_profiles.NATIVE:
                                    source = root.joinpath(*relative.split("/"))
                                    captured = preservation_profiles.native_begin(
                                        source, stream.fileno(), preservation
                                    )
                                reader = HashReader(stream, progress, relative)
                                if is_seven:
                                    archive.add(name, record["size"], reader)
                                elif zipped:
                                    _zip_file(archive, package, record, reader)
                                else:
                                    archive.addfile(t, reader)
                                if preservation == preservation_profiles.XATTRS:
                                    preservation_profiles.unchanged(stream.fileno(), captured)
                                elif preservation in preservation_profiles.NATIVE:
                                    record["native_metadata"] = preservation_profiles.native_finish(
                                        source,
                                        stream.fileno(),
                                        preservation,
                                        captured,
                                        native_sink,
                                        progress,
                                        maximum_file=maximum_file,
                                    )
                                if parent_rows is not None:
                                    require(
                                        not stream.read(1)
                                        and reader.hash.hexdigest() == prior.get("sha256"),
                                        "CONVERSION_CONTENT",
                                        "Decoded content differs from the input manifest",
                                        path=relative,
                                    )
                                else:
                                    after = os.fstat(stream.fileno())
                                    require(
                                        (
                                            opened.st_dev,
                                            opened.st_ino,
                                            opened.st_size,
                                            opened.st_mtime_ns,
                                            opened.st_ctime_ns,
                                        )
                                        == (
                                            after.st_dev,
                                            after.st_ino,
                                            after.st_size,
                                            after.st_mtime_ns,
                                            after.st_ctime_ns,
                                        ),
                                        "SOURCE_CHANGED",
                                        "Source changed during packaging",
                                        path=relative,
                                    )
                                sha = reader.hash.hexdigest()
                                require(
                                    reader.done == node["size"],
                                    "SOURCE_SHORT",
                                    "Source became shorter during packaging",
                                    path=relative,
                                )
                                if expected_hash is not None:
                                    require(
                                        sha == expected_hash,
                                        "SOURCE_HASH_CHANGED",
                                        "Content differs from the optional scan hash",
                                        path=relative,
                                    )
                                record["sha256"] = sha
                                logical_bytes += reader.done
                        rows.write(preservation_profiles.member_line(record))
                        member_count += 1
                        # tarfile's writer also retains TarInfo entries unless cleared.
                        if encoded is not None:
                            archive.members.clear()
            if native_sink is not None:
                native_sink.flush()
                os.fsync(native_sink.fileno())
        raw_manifest.flush()
        os.fsync(raw_manifest.fileno())
    actual = artifact.stat().st_size
    require(
        actual <= maximum,
        "ACTUAL_SIZE_LIMIT",
        "Completed encoded package exceeds the maximum; partial output retained, not committed",
        actual=actual,
        maximum=maximum,
        path=str(temp),
    )
    progress.phase("Hash package", actual, "bytes")
    artifact_hash = hash_file(artifact, progress)
    sidecars = (
        parity.create(
            temp,
            artifact,
            manifest,
            relative_folder,
            parity_percent,
            progress,
            extra_paths=[native_path] if native_path is not None else (),
        )
        if parity_percent
        else []
    )
    features = preservation_profiles.features(preservation) + (
        ["par2-sidecars-v1"] if parity_percent else []
    )
    if zipped:
        features.append(recovery.ZIP_FEATURE)
    if is_seven:
        features.append(recovery.SEVEN_FEATURE)
    if package["codec"] in recovery.TAR_FILTERS:
        features.append(recovery.TAR_FILTER_FEATURE)
    if tar_format != "pax":
        features.append(recovery.TAR_HEADER_FEATURE)
    receipt = {
        **({"tar_format": tar_format} if tar_format != "pax" else {}),
        "format": "AP20Package/2" if features else "AP20Package/1",
        "package_id": package["id"],
        "logical_package_id": package["logical_id"],
        "plan_id": plan_id,
        "source_namespace": namespace,
        "codec": package["codec"],
        "level": package["level"],
        "artifact": relative_folder + "/" + artifact.name,
        "artifact_bytes": actual,
        "artifact_sha256": artifact_hash,
        "manifest": relative_folder + "/" + manifest.name,
        "manifest_bytes": manifest.stat().st_size,
        "manifest_sha256": hash_file(manifest),
        **({"tar_bytes": encoded.done} if encoded is not None else {}),
        "logical_bytes": logical_bytes,
        "member_count": member_count,
        "preservation": preservation,
        "created": now(),
        "verification": "DECODE_PENDING",
    }
    if origin:
        receipt["converted_from"] = conversion.lineage(origin, parent_ref)
    if features:
        receipt.update(required_features=features, parity_percent=parity_percent, sidecars=sidecars)
    if native_path is not None:
        receipt["native_streams"] = {
            "path": relative_folder + "/" + native_path.name,
            "bytes": native_path.stat().st_size,
            "sha256": hash_file(native_path, progress),
            "role": "native-streams",
        }
    _check_receipt_lengths(reader_limit, receipt)
    # Verify while still staged. Temporarily map receipt paths to this owned directory.
    local = {**receipt, "artifact": artifact.name, "manifest": manifest.name}
    if features:
        local["sidecars"] = [{**item, "path": item["path"].rsplit("/", 1)[-1]} for item in sidecars]
    if native_path is not None:
        local["native_streams"] = {**receipt["native_streams"], "path": native_path.name}
    atomic_json(temp / "receipt.json", local)
    ref = {
        "package_id": package["id"],
        "receipt": "receipt.json",
        "receipt_sha256": hash_file(temp / "receipt.json"),
    }
    recovery.verify_package(temp, ref, progress=recovery_progress(progress))
    recovery.sidecar_status(temp, local, progress=recovery_progress(progress), required=True)
    if output_guard is not None:
        output_guard()
    receipt["verification"] = "DECODE_VERIFIED"
    require(
        len(canonical(receipt)) + 1 <= recovery.MAX_JSON,
        "RECEIPT_LIMIT",
        "Package receipt exceeds the standalone reader limit",
        package=package["id"],
    )
    atomic_json(temp / "receipt.json", receipt)
    fsync_dir(temp)
    if output_guard is not None:
        output_guard()
    require(not folder.exists(), "PACKAGE_EXISTS", "Package output appeared; refusing overwrite")
    recovery.publish_new(temp, folder)
    fsync_dir(folder.parent)
    return {
        "package_id": package["id"],
        "receipt": relative_folder + "/receipt.json",
        "receipt_sha256": hash_file(folder / "receipt.json"),
        "artifact_sha256": artifact_hash,
        "actual_bytes": actual,
        "logical_bytes": logical_bytes,
    }


def recovery_progress(progress):
    return progress.recovery_callback()


def build(
    store,
    plan_id,
    output,
    progress,
    approval,
    packages=None,
    accept_exclusions=False,
    *,
    preservation=preservation_profiles.BASE,
    parity_percent=0,
    from_archive=None,
    conversion_scratch=0,
):
    review = preflight_build(
        store,
        plan_id,
        output,
        progress,
        packages,
        accept_exclusions,
        preservation=preservation,
        parity_percent=parity_percent,
        from_archive=from_archive,
        conversion_scratch=conversion_scratch,
    )
    require(
        approval == review["approval"],
        "APPROVAL",
        "Build requires confirmation of the current preflight",
        required=review["approval"],
        current_approval_components=review["approval_components"],
    )
    output = Path(review["output"])
    if review["kit_publication"]["pending"]:
        recovered = kit_publication.recover(output, recovery_progress(progress))
        progress.event("INFO", "RECOVERED_KIT_PUBLICATION", **recovered)
        review = preflight_build(
            store,
            plan_id,
            output,
            progress,
            packages,
            accept_exclusions,
            preservation=preservation,
            parity_percent=parity_percent,
            from_archive=from_archive,
            conversion_scratch=conversion_scratch,
        )
        require(
            approval == review["approval"],
            "APPROVAL",
            "Build preflight changed during publication recovery",
            required=review["approval"],
        )
    origin = review.get("conversion")
    parent_refs = conversion.reopen(origin, recovery_progress(progress)) if origin else {}
    plan = store.need("plans", plan_id)
    policy = Policy(**json.loads(plan["policy"]))
    check_staging_location(review["staging_location"])
    storage_check = storage_probe.probe(review["staging_location"]["path"], "staging", progress)
    progress.event("INFO", "STAGING_CAPABILITIES_CHECKED", **storage_check)
    check_staging_location(review["staging_location"])
    output.mkdir(parents=True, exist_ok=True)
    output_location = staging_location(output)
    expected_build_id = None

    def check_output():
        check_staging_location(review["staging_location"])
        check_staging_location(output_location)
        if expected_build_id is not None:
            current = json_read(no_links(output / "BUILD.json"))
            require(
                current.get("id") == expected_build_id
                and conversion.same_input(current.get("conversion"), origin)
                and current.get("plan_fingerprint") == plan["fingerprint"],
                "STAGING_CHANGED",
                "Staging build marker changed; refusing writes to a replacement directory",
            )

    check_output()
    marker = output / "BUILD.json"
    if marker.exists():
        state = json_read(marker)
        _check_build_path(store, output, state.get("id"))
    else:
        _check_build_path(store, output, None)
        state = {
            "format": "AP20Build/1",
            **({"conversion": origin} if origin else {}),
            "id": uid("build"),
            "plan_id": plan_id,
            "plan_fingerprint": plan["fingerprint"],
            "created": now(),
            "state": "RUNNING",
            "preservation": preservation,
            "parity_percent": parity_percent,
            "staging_location": review["staging_location"],
        }
        atomic_json(marker, state)
    build_id = state["id"]
    expected_build_id = build_id
    store.db.execute(
        "INSERT INTO builds VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,updated=excluded.updated,detail=excluded.detail",
        (
            build_id,
            plan_id,
            str(output),
            "RUNNING",
            state["created"],
            now(),
            canonical({"approval": approval}).decode(),
        ),
    )
    store.commit()
    sources = {
        r["snapshot_id"]: r
        for r in store.rows(
            "SELECT ps.snapshot_id,ps.namespace,s.* FROM plan_sources ps JOIN snapshots sn ON sn.id=ps.snapshot_id JOIN sources s ON s.id=sn.source_id WHERE ps.plan_id=?",
            (plan_id,),
        )
    }
    catalogue_path = output / "ARCHIVE.json"
    previous, current_hash = (
        recovery.read_catalogue(no_links(catalogue_path), recovery_progress(progress))
        if catalogue_path.is_file()
        else (None, None)
    )
    refs = {r["package_id"]: r for r in previous.get("packages", [])} if previous else {}
    try:
        anchor = build_history.latest(store, build_id)
        if previous and (not anchor or current_hash != anchor["catalogue_sha256"]):
            accepted = {
                r["package_id"]
                for r in store.rows(
                    "SELECT package_id FROM build_accepted_packages WHERE build_id=?",
                    (build_id,),
                )
            }
            for ref in previous["packages"]:
                if ref["package_id"] in accepted:
                    continue
                receipt, _, _ = recovery.validate_receipt(
                    output, ref, recovery_progress(progress), hash_payload=False
                )
                package = store.one(
                    "SELECT * FROM packages WHERE plan_id=? AND id=?",
                    (plan_id, ref["package_id"]),
                )
                build_history.require_recipe(
                    receipt, plan_id, package, policy, preservation, parity_percent
                )
                require(
                    receipt.get("converted_from")
                    == conversion.lineage(
                        origin,
                        conversion.inputs_for(store, origin, parent_refs, package, progress),
                    ),
                    "RESUME_MISMATCH",
                    "Unrecorded published package differs from the approved conversion",
                )
                recovery.verify_package(output, ref, recovery_progress(progress))
                recovery.sidecar_status(output, receipt, recovery_progress(progress), required=True)
            build_history.record(store, output, previous, current_hash)
        sealed = len(refs)
        total = len(review["packages"])
        progress.set_overall(0, total, "built and verified packages")
        with conversion.scratch_session(
            origin, review.get("conversion_reads"), progress
        ) as prepare:
            for position, pid in enumerate(review["packages"], 1):
                progress.check()
                check_output()
                progress.set_package(pid, position, len(review["packages"]))
                p = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, pid))
                src = sources[p["snapshot_id"]]
                inputs = conversion.reviewed_inputs(
                    parent_refs, review.get("conversion_reads"), pid
                )
                rel = package_path(src["namespace"], p, policy.outer_depth)
                folder = output.joinpath(*rel.split("/"))
                ensure_directories(folder.parent)
                no_links(folder, missing_ok=True)
                retained = pid in refs or pid in review["unsealed_package_receipts"]
                require(
                    folder.exists() == retained,
                    "STAGING_CHANGED",
                    "The reviewed package directory appeared or disappeared",
                    package=pid,
                )
                if retained:
                    # A crash after package commit but before catalogue publication is recoverable.
                    ref = {
                        "package_id": pid,
                        "receipt": rel + "/receipt.json",
                        "receipt_sha256": hash_file(folder / "receipt.json"),
                    }
                    expected = (
                        refs[pid]["receipt_sha256"]
                        if pid in refs
                        else review["unsealed_package_receipts"][pid]
                    )
                    require(
                        ref["receipt_sha256"] == expected
                        and (pid not in refs or refs[pid]["receipt"] == ref["receipt"]),
                        "STAGING_CHANGED",
                        "A reviewed package receipt changed during the build",
                    )
                    r, _, _ = recovery.validate_receipt(
                        output, ref, recovery_progress(progress), hash_payload=False
                    )
                    build_history.require_recipe(
                        r, plan_id, p, policy, preservation, parity_percent
                    )
                    require(
                        r.get("converted_from") == conversion.lineage(origin, inputs),
                        "RESUME_MISMATCH",
                        "Existing package conversion lineage differs",
                    )
                    _check_receipt_lengths(review["reader_object_limit"], r)
                    recovery.verify_package(output, ref, recovery_progress(progress))
                    recovery.sidecar_status(output, r, recovery_progress(progress), required=True)
                    refs.setdefault(
                        pid,
                        {
                            **ref,
                            "artifact_sha256": r["artifact_sha256"],
                            "actual_bytes": r["artifact_bytes"],
                            "logical_bytes": r["logical_bytes"],
                        },
                    )
                    progress.event("INFO", "REUSED_VERIFIED_PACKAGE", package=pid)
                else:
                    if origin is None:
                        source_consistency(store, [src], progress)
                    prepare(inputs)
                    refs[pid] = build_package(
                        store,
                        plan_id,
                        p,
                        Path(src["root"]),
                        src["namespace"],
                        folder,
                        rel,
                        policy.maximum,
                        progress,
                        json.loads(src["identity"]).get("rebound", False),
                        preservation,
                        parity_percent,
                        output_guard=check_output,
                        maximum_file=review["effective_max_file_bytes"],
                        reader_limit=review["reader_object_limit"],
                        tar_format=policy.headers(p),
                        origin=origin,
                        parent_ref=inputs,
                    )
                if origin is None and not retained:
                    source_consistency(store, [src], progress)
                check_output()
                # Packages commit individually. Doubling the last sealed count bounds
                # cumulative catalogue work, including a final partial selection.
                if len(refs) > sealed and (len(refs) >= 2 * sealed or position == total):
                    publish_bundle(
                        output,
                        store,
                        plan,
                        sources,
                        list(refs.values()),
                        build_id,
                        progress=progress,
                        preservation=preservation,
                        parity_percent=parity_percent,
                        converted_from=conversion.lineage(origin),
                    )
                    published, current_hash = recovery.read_catalogue(
                        no_links(catalogue_path), recovery_progress(progress)
                    )
                    build_history.record(store, output, published, current_hash)
                    sealed = len(refs)
                progress.set_overall(position, total, "built and verified packages")
        final = recovery.validate_kit(output, progress=recovery_progress(progress))
        require(
            final["catalogue_sha256"] == current_hash
            and len(final["index"]["packages"]) == len(refs),
            "BUILD_REBIND_GENERATION",
            "The final recovery catalogue differs from the accepted build",
        )
        # Observer notifications can fail or request cancellation. Emit before
        # the durable completion fence, never convert a committed build later.
        progress.set_package(None)
        progress.check()
        check_output()
        # An observer can change the catalogue after kit validation. Poll for
        # cancellation during the last read without emitting another notification.
        require(
            recovery.file_hash(no_links(catalogue_path), lambda *_: progress.check())
            == current_hash,
            "BUILD_REBIND_GENERATION",
            "Recovery catalogue changed before build completion",
        )
        check_output()
        state["state"] = (
            "COMPLETE" if len(refs) == json.loads(plan["counts"])["packages"] else "PARTIAL_PLAN"
        )
        state["updated"] = now()
        state.pop("error", None)
        atomic_json(marker, state)
        store.db.execute(
            "UPDATE builds SET state=?,updated=?,detail=? WHERE id=?",
            (
                state["state"],
                now(),
                canonical(
                    {
                        "packages": len(refs),
                        "catalogue_sha256": current_hash,
                        "archive_bytes": sum(ref["actual_bytes"] for ref in refs.values())
                        if all(type(ref.get("actual_bytes")) is int for ref in refs.values())
                        else None,
                    }
                ).decode(),
                build_id,
            ),
        )
        store.commit()
        return {
            "build_id": build_id,
            "path": str(output),
            "state": state["state"],
            "packages": len(refs),
            "verified_package_ids": list(review["packages"]),
            "root_identity": output_location["identity"],
            "catalogue_sha256": current_hash,
            "storage_check": storage_check,
        }
    except BaseException as exc:
        state["state"] = "INTERRUPTED"
        state["error"] = str(exc)
        cleanup_errors = []
        try:
            # Do not write an interruption marker onto a replacement disk.
            check_output()
            atomic_json(marker, state)
        except BaseException as cleanup:
            cleanup_errors.append("Staging interruption record: " + str(cleanup))
        try:
            store.db.execute(
                "UPDATE builds SET state='INTERRUPTED',updated=?,detail=? WHERE id=?",
                (
                    now(),
                    canonical({"error": str(exc), "cleanup_errors": cleanup_errors}).decode(),
                    build_id,
                ),
            )
            store.commit()
        except BaseException as cleanup:
            cleanup_errors.append("Workspace interruption record: " + str(cleanup))
        if cleanup_errors:
            exc.build_cleanup_errors = cleanup_errors
            progress.event("WARN", "BUILD_INTERRUPTION_RECORD_FAILED", errors=cleanup_errors)
        raise


def publish_bundle(
    output,
    store,
    plan,
    sources,
    refs,
    build_id,
    progress=None,
    *,
    preservation=preservation_profiles.BASE,
    parity_percent=0,
    converted_from=None,
):
    # Reverification preserves an already sealed generation across application
    # upgrades and source remounts. New packages use normal strict extensions.
    if (output / "ARCHIVE.json").is_file():
        existing = recovery.validate_kit(output, progress=recovery_progress(progress))["index"]
        if (
            existing["build_id"] == build_id
            and existing.get("converted_from") == converted_from
            and existing["plan_id"] == plan["id"]
            and existing["plan_fingerprint"] == plan["fingerprint"]
            and existing["packages"] == sorted(refs, key=lambda r: r["package_id"])
            and existing.get("preservation", preservation_profiles.BASE) == preservation
            and existing.get("parity_percent", 0) == parity_percent
        ):
            return
    expected = json.loads(plan["counts"])["packages"]
    all_packages = catalogue_format.PlanPackages(store, plan["id"])
    consistency = source_consistency(store, sources.values(), progress, validate=False)
    features, fields = _archive_features(
        all_packages.formats(), Policy(**json.loads(plan["policy"])), preservation, parity_percent
    )
    index = {
        **({"converted_from": converted_from} if converted_from else {}),
        **fields,
        "format": "AP20Archive/2" if features else "AP20Archive/1",
        "producer": __version__,
        "collection_id": store.db.execute(
            "SELECT value FROM meta WHERE key='collection_id'"
        ).fetchone()[0],
        "build_id": build_id,
        "plan_id": plan["id"],
        "plan_fingerprint": plan["fingerprint"],
        "scope": "COMPLETE_PLAN" if len(refs) == expected else "PARTIAL_PLAN",
        "planned_packages": expected,
        "preservation": preservation,
        "human_manifest": "ARCHIVE.html",
        "consistency": "See each source's recorded consistency evidence; separate source snapshots are not necessarily simultaneous",
        "sources": [
            {
                "source_id": r["id"],
                "snapshot_id": r["snapshot_id"],
                "namespace": r["namespace"],
                "label": r["label"],
                "original_root": r["root"],
                "consistency_evidence": consistency[r["snapshot_id"]],
            }
            for r in sources.values()
        ],
        "packages": sorted(refs, key=lambda r: r["package_id"]),
        "excluded_observations": json.loads(plan["counts"])["excluded_observations"],
    }
    if features:
        index.update(required_features=features, parity_percent=parity_percent)
    helper_path = output / "RESTORE.py"
    if not helper_path.exists() or hash_file(helper_path) == hash_file(Path(recovery.__file__)):
        index["helper_capabilities"] = list(recovery.HELPER_CAPABILITIES)
    elif (output / "ARCHIVE.json").is_file():
        previous = recovery.validate_kit(
            output, progress=recovery_progress(progress) if progress else None
        )["index"]
        # Preserve only previously sealed promises when retaining an old helper.
        # Updating the application does not silently upgrade that helper's bytes.
        if previous.get("helper_capabilities"):
            index["helper_capabilities"] = list(previous["helper_capabilities"])
    _require_reader(index, expected, features)
    index = catalogue_format.with_dependencies(index, all_packages)
    commands, verify_command, restore_command = recovery_commands.guidance(index)
    if commands["available"]:
        recovery_steps = (
            "2. Verify: " + verify_command + "\n"
            "3. Restore to a NEW directory: " + restore_command + "\n"
        )
    else:
        recovery_steps = "2. Reader interface: " + commands["reason"] + "\n"
    if commands.get("interface") == recovery.WRITE_APPROVAL_CAPABILITY:
        recovery_steps += (
            "   Replace all placeholders with your selected paths. Scratch must already\n"
            "   exist on ordinary local storage, separate from archive and output; it\n"
            "   cannot contain either location or be inside either one. Verification\n"
            "   also writes temporary indexes in scratch. Review the locations and\n"
            "   type YES at the reader prompt. This example supplies no approval.\n"
        )
    readme = (
        "ARCHIVIST — PORTABLE ARCHIVE SET\n\n"
        "1. Keep ARCHIVE.json, package receipts, manifests and payloads together.\n"
        + recovery_steps
        + "   Use --permissions to restore ordinary permission bits where supported.\n"
        "4. Current Archivist readers support Python 3.8+. A resumed legacy set\n"
        "   may retain an older RESTORE.py with its original Python requirement.\n"
        "   Follow this included helper's --help; do not replace sealed reader bytes.\n"
        "   .tar.zst requires the zstd command. For .tar.bz2 and .tar.xz use\n"
        "   Python with the bz2 and lzma modules respectively. Non-solid 7z\n"
        "   LZMA2 also uses Python lzma. The 7z Copy method needs no compressor.\n"
        "5. Open ZIP or 7z directly or decode zstd/gzip/bzip2/XZ and extract TAR\n"
        "   (PAX, GNU or USTAR). GNU and USTAR store seconds. Use RESTORE.py\n"
        "   to recover manifest nanoseconds. Extract all selected groups\n"
        "   into one destination; members are source-namespaced relative paths.\n"
        "   Directory-metadata packages follow payloads to restore directory times.\n\n"
        "SHA256SUMS covers receipts and metadata. Receipts hash payloads and gzip\n"
        "JSONL manifests; manifests hash individual files. Keep a catalogue digest\n"
        "separately. These hashes are not digital signatures.\n\n"
        "Scope: " + index["scope"] + ". A partial plan is NOT a complete backup.\n"
        "Preserves ordinary files, paths, empty directories, modification times and\n"
        "recorded ordinary modes. Does not preserve ACL/EFS, link relationships,\n"
        "sparse allocation or an exact filesystem image. ARCHIVE.json records each\n"
        "source's consistency evidence. Live sources have per-file checks only;\n"
        "owned read-only snapshots freeze their own source, not applications or\n"
        "separate sources at a guaranteed common instant.\n"
        "Immediate readback is not proof of offline tape readability. Finalize,\n"
        "unmount/reload and verify through a qualified LTFS implementation.\n"
    )
    if preservation == preservation_profiles.XATTRS:
        readme += (
            "\nEXTENDED PROFILE: posix-user-xattrs-v1\n"
            "Included user.* xattrs are recorded during build, preserved as raw\n"
            "SCHILY.xattr PAX values, and restored/read back by RESTORE.py. Other\n"
            "xattr names are listed in each member's exclusion ledger. This is\n"
            "not ownership/ACL/security-label/ADS preservation. A filesystem\n"
            "without xattr support fails explicitly; --discard-xattrs requests\n"
            "bytes-only recovery and records metadata loss. GNU tar supports\n"
            "independent extraction with --xattrs --xattrs-include='user.*'.\n"
        )
    elif preservation in preservation_profiles.NATIVE:
        readme += (
            "\nNATIVE METADATA PROFILE: " + preservation + "\n"
            "The package's native-streams.bin contains streamed resource forks or\n"
            "Windows named data streams, with per-member references and hashes in\n"
            "members.jsonl.gz. Keep this object with every package copy. Selected\n"
            "bounded attributes and names of omitted attributes are in the manifest.\n"
            "The default --native-metadata native requires the matching native OS\n"
            "and filesystem APIs. --native-metadata portable writes independently\n"
            "readable binary sidecars and JSON mappings under the reserved\n"
            ".archivist-native-metadata directory. --native-metadata discard\n"
            "explicitly reports metadata loss. TAR extraction alone recovers only\n"
            "ordinary data and is incomplete for this profile. Ownership, ACLs,\n"
            "EFS, creation time and physical allocation remain outside the contract.\n"
        )
    else:
        readme += "\nThe logical-files-v1 profile does not preserve native forks or ADS.\n"
    if parity_percent:
        readme += (
            "\nOPTIONAL PAR2 RECOVERY DATA\n"
            "Each package's recovery.par2 and recovery.vol*.par2 protect its\n"
            "encoded payload, members.jsonl.gz and any native-streams.bin. Keep a separate copy of this\n"
            "catalogue and receipts. For damage repair, COPY the package directory\n"
            "to writable scratch storage, keep all recovery files together, and\n"
            "run: par2 repair recovery.par2\n"
            "Repair may rename damaged files; never repair your only archive copy.\n"
            "Reassemble the copied set and run RESTORE.py to compare repaired bytes\n"
            "against the original SHA-256 receipts. Intact payloads decode without\n"
            "PAR2 or its sidecars; missing/damaged parity is reported separately.\n"
        )
    kit_publication.publish(
        output,
        index,
        readme.encode("utf-8"),
        progress=recovery_progress(progress) if progress is not None else None,
    )
