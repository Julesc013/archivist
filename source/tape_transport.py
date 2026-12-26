"""Complete archive groups on explicit sequential file-backed volumes.

The device model uses ordinary TAR tape files and explicit filemarks. Native
transport is a separate adapter; this module never guesses a device from a path.
"""

from __future__ import annotations
from . import recovery
import contextlib
import hashlib
import io
import os
import shutil
import tarfile
import tempfile
from pathlib import Path

from . import destinations, linux_tape, storage_capabilities, transport_reader
from .progress import Progress
from .util import (
    MAX_AGGREGATE,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    no_links,
    require,
    root_identity,
)

CHUNK = 1024 * 1024
MODEL_OVERHEAD = 64 * 1024


def _header(name, size):
    transport_reader.safe_parts(name)
    info = tarfile.TarInfo(name)
    info.size, info.mode = size, 0o644
    return info.tobuf(format=tarfile.PAX_FORMAT, encoding="ascii", errors="strict")


def _member_length(name, size):
    return len(_header(name, size)) + ((size + 511) // 512) * 512


def _tape_length(length):
    return ((length + 1024 + 10239) // 10240) * 10240


def tar_length(entries):
    """Charge the complete emitted PAX header, including local path/size records."""
    return _tape_length(sum(_member_length(name, item["bytes"]) for name, item in entries))


def _literal(data):
    return {"data": data, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _control(name, value):
    data = canonical(value)
    require(
        len(data) <= transport_reader.MAX_JSON,
        "TAPE_RECORD",
        "Transport inventory exceeds the independent reader's JSON limit",
        record=name,
        actual=len(data),
        maximum=transport_reader.MAX_JSON,
    )
    return name, _literal(data)


class RecordWriter:
    """Coalesce small TAR writes into bounded records; short writes are uncertain.

    Retrying a short tape write as if it were a filesystem write would change
    record semantics and conceal EOM. A model or native adapter must acknowledge
    a whole record or the current volume remains uncertain.
    """

    def __init__(self, device, progress):
        self.device, self.progress = device, progress
        self.buffer = bytearray()
        self.length = 0
        self.sha = hashlib.sha256()

    def write(self, data):
        self.sha.update(data)
        self.length += len(data)
        self.buffer.extend(data)
        while len(self.buffer) >= CHUNK:
            self._record(bytes(self.buffer[:CHUNK]))
            del self.buffer[:CHUNK]

    def _record(self, data):
        self.progress.check()
        written = self.device.write_record(data)
        require(
            written == len(data),
            "TAPE_UNCERTAIN",
            "Positive short tape write; position/tail must be inspected before any further write",
            acknowledged_bytes=written,
            attempted_bytes=len(data),
        )
        self.progress.advance(written)

    def finish(self):
        if self.buffer:
            self._record(bytes(self.buffer))
            self.buffer.clear()
        self.progress.check()
        return self.device.filemark(self.length, self.sha.hexdigest())


def write_tar(device, entries, progress):
    progress.phase("Write tape file", tar_length(entries), "bytes")
    writer = RecordWriter(device, progress)
    device.begin_file()
    for name, item in entries:
        progress.check()
        writer.write(_header(name, item["bytes"]))
        sha = hashlib.sha256()
        source = io.BytesIO(item["data"]) if "data" in item else no_links(item["source"]).open("rb")
        with source:
            remaining = item["bytes"]
            while remaining:
                progress.check()
                data = source.read(min(CHUNK, remaining))
                require(
                    data,
                    "TAPE_SOURCE_CHANGED",
                    "Staged object shortened during transport",
                    path=name,
                )
                sha.update(data)
                writer.write(data)
                remaining -= len(data)
            require(
                not source.read(1),
                "TAPE_SOURCE_CHANGED",
                "Staged object grew during transport",
                path=name,
            )
        require(
            sha.hexdigest() == item["sha256"],
            "TAPE_SOURCE_CHANGED",
            "Staged object changed during transport; current tail is uncertain",
            path=name,
        )
        writer.write(b"\0" * ((-item["bytes"]) % 512))
    writer.write(b"\0" * (tar_length(entries) - writer.length))
    return writer.finish()


def _device_record(volume, approval):
    """Keep advisory aggregate budgets independent of bounded tape-file lengths."""
    marker = {
        "format": "ArchivistTapeImage/1",
        "volume_id": volume["volume_id"],
        "approval": approval,
        "model": "sequential-filemarks-v1",
    }
    for field in ("capacity", "reserve"):
        value = volume[field]
        # Original independent readers accept at most 20 digits per JSON integer.
        if value < 10**20:
            marker[field] = value
        else:
            marker[field + "_decimal"] = str(value)
    return canonical(marker)


class FileTape:
    """Deterministic file-backed device with retained partials and bounded faults.

    Faults are injected only by tests, not through external application arguments.
    No method truncates an existing tape file, appends to an unknown tail, erases
    a medium or removes staging. A failed filemark stays uncommitted.
    """

    def __init__(self, path, volume, *, faults=None):
        self.path = no_links(Path(path), missing_ok=True)
        self.volume, self.faults = dict(volume), dict(faults or {})
        self.used, self.position, self.stream = 0, 0, None
        self.path.mkdir(mode=0o700)
        (self.path / "tape").mkdir(mode=0o700)
        with (self.path / "DEVICE.json").open("xb") as output:
            output.write(_device_record(volume, volume["approval"]))
            output.flush()
            os.fsync(output.fileno())
        fsync_dir(self.path)
        self.identity = root_identity(self.path)
        self.parent_identity = root_identity(self.path.parent)

    def _check_identity(self):
        no_links(self.path)
        require(
            root_identity(self.path) == self.identity
            and root_identity(self.path.parent) == self.parent_identity,
            "TAPE_IDENTITY",
            "Transport attachment changed during the operation",
        )

    def begin_file(self):
        self._check_identity()
        require(self.stream is None, "TAPE_STATE", "Previous tape file is not synchronized")
        self.stream = (self.path / "tape" / ("%06d.tar" % self.position)).open("xb", buffering=0)

    def write_record(self, data):
        self._check_identity()
        require(self.stream is not None, "TAPE_STATE", "No active tape file")
        maximum = self.volume["capacity"] - self.volume["reserve"]
        if "fail_after_bytes" in self.faults:
            maximum = min(maximum, self.faults["fail_after_bytes"])
        allowed = max(0, min(len(data), maximum - self.used))
        if not allowed:
            raise OSError(28, "Modeled end of medium or injected device failure")
        written = self.stream.write(data[:allowed])
        self.used += written
        return written

    def filemark(self, length, sha):
        self._check_identity()
        require(self.stream is not None, "TAPE_STATE", "No active filemark")
        self.stream.flush()
        os.fsync(self.stream.fileno())
        self.stream.close()
        self.stream = None
        if self.faults.get("filemark_at") == self.position:
            raise OSError(5, "Injected synchronous filemark failure")
        mark = {
            "format": "ArchivistTapeFilemark/1",
            "volume_id": self.volume["volume_id"],
            "position": self.position,
            "bytes": length,
            "sha256": sha,
        }
        with (self.path / "tape" / ("%06d.mark.json" % self.position)).open("xb") as output:
            output.write(canonical(mark))
            output.flush()
            os.fsync(output.fileno())
        fsync_dir(self.path / "tape")
        self.position += 1
        return mark

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None


@contextlib.contextmanager
def group_recipe(bundle, package_ids, progress, validated=None):
    """Build only small controls; payloads remain immutable streamed inputs."""
    if validated is None:
        root, kit, refs = recovery.inspect_kit(bundle, package_ids, progress.recovery_callback())
        index = kit["index"]
    else:
        root, index, kit = validated
        refs = [ref for ref in index["packages"] if ref["package_id"] in package_ids]
        require(len(refs) == len(package_ids), "TAPE_GROUP", "Unknown selected group package")
    selected = destinations.selected_index(index, refs, kit)
    with tempfile.TemporaryDirectory(
        prefix="archivist-transport-kit-", dir=recovery.scratch_directory()
    ) as temporary:
        controls = destinations.prepare_exclusive_kit(root, selected, refs, kit, Path(temporary))
        objects = {
            name: {"source": item["source"], "bytes": item["size"], "sha256": item["sha256"]}
            for name, item in controls.items()
        }
        for ref in refs:
            receipt, _, _ = recovery.validate_receipt(
                root, ref, progress.recovery_callback(), hash_payload=False
            )
            recovery.sidecar_status(root, receipt, progress.recovery_callback(), required=True)
            for item in recovery.package_objects(receipt, ref):
                name = item["path"]
                require(name not in objects, "TAPE_GROUP_DUPLICATE", "Duplicate transport object")
                path = recovery.located(root, name)
                objects[name] = {
                    "source": path,
                    "bytes": path.stat().st_size,
                    "sha256": item["sha256"],
                }
        record = {
            "format": "ArchivistTransportGroup/1",
            "required_features": [transport_reader.PATH_FEATURE]
            if any(not transport_reader.legacy_name("archive/" + name) for name in objects)
            else [],
            "archive": {
                "collection_id": index.get("collection_id"),
                "plan_id": index.get("plan_id"),
                "build_id": index.get("build_id"),
                "package_ids": [r["package_id"] for r in refs],
            },
            "objects": [
                {"path": name, "bytes": item["bytes"], "sha256": item["sha256"]}
                for name, item in sorted(objects.items())
            ],
        }
        record["group_id"] = digest(record)
        transport_reader.group_document(record)
        entries = [_control("GROUP.json", record)] + [
            ("archive/" + name, item) for name, item in sorted(objects.items())
        ]
        yield {
            "group_id": record["group_id"],
            "required_features": record["required_features"],
            "bundle": str(root),
            "package_ids": package_ids,
            "bytes": tar_length(entries),
            "object_bytes": sum(item["bytes"] for item in objects.values()),
            "recovery_kit_bytes": sum(item["size"] for item in controls.values()),
            "entries": entries,
        }


def _selections(index):
    refs = {item["package_id"]: item for item in index["packages"]}
    dependencies, metadata_ids = recovery.directory_dependencies(index)
    if dependencies is None:
        return [sorted(refs)]
    metadata = set(metadata_ids)
    groups, covered = [], set()
    for ident in sorted(refs.keys() - metadata):
        require(
            isinstance(dependencies.get(ident), list),
            "TAPE_METADATA",
            "Missing directory-metadata dependency declaration",
        )
        group = sorted({ident, *dependencies.get(ident)})
        require(
            set(group) <= refs.keys(),
            "TAPE_METADATA",
            "A staged payload lacks required directory metadata",
            package_id=ident,
        )
        groups.append(group)
        covered.update(group)
    groups.extend([[ident] for ident in sorted(refs.keys() - covered)])
    return groups


def _bootstrap_objects():
    reader_path = Path(transport_reader.__file__)
    reader_bytes = reader_path.read_bytes()
    native_path = Path(linux_tape.__file__)
    native_bytes = native_path.read_bytes()
    instructions = (
        "Archivist sequential transport volume. Each tape file is ordinary PAX TAR.\n"
        "Keep tape-file boundaries intact when reading a native tape.\n"
        "READ_NATIVE_TAPE.py captures an explicitly selected Linux st tape; use --help.\n"
        "Capture requires reviewed output, drive/media identity and tape motion.\n"
        "Use --yes only to approve that specific capture, or confirm interactively.\n"
        "A file-backed image can be checked/extracted without Archivist:\n"
        "  python3 READ_TAPE.py IMAGE --output NEW_DIRECTORY --yes\n"
        "Replace the placeholders with selected paths. --yes explicitly approves\n"
        "that new extraction output; omit it for interactive confirmation.\n"
        "Run each recovered group's sealed RESTORE.py against that group afterward.\n"
        "Follow that included helper's --help and README: current readers require\n"
        "explicit existing scratch separate from archive/output and --yes or\n"
        "interactive consent. Older sealed readers retain their original interface.\n"
        "Unknown/missing tails remain incomplete. Never append from a stale position.\n"
        "Hashes establish consistency, not authorship. Native readback and media\n"
        "reload qualification must be recorded separately.\n"
    ).encode("ascii")
    return [
        ("README.txt", _literal(instructions)),
        (
            "READ_NATIVE_TAPE.py",
            {
                "source": native_path,
                "bytes": len(native_bytes),
                "sha256": hashlib.sha256(native_bytes).hexdigest(),
            },
        ),
        (
            "READ_TAPE.py",
            {
                "source": reader_path,
                "bytes": len(reader_bytes),
                "sha256": hashlib.sha256(reader_bytes).hexdigest(),
            },
        ),
    ]


def _bootstrap_entries(bootstrap, helpers=None):
    return [_control("VOLUME.json", bootstrap)] + (
        helpers if helpers is not None else _bootstrap_objects()
    )


def _terminal_entry(group, position, checksum="0" * 64):
    return {
        "group_id": group["group_id"],
        "tape_file": position,
        "bytes": group["bytes"],
        "sha256": checksum,
    }


def _volume_records(
    volume, groups, set_id, sequence, bootstrap_sha="0" * 64, written=None, *, helpers=None
):
    features = sorted(
        {feature for group in groups for feature in group.get("required_features", [])}
    )
    bootstrap = {
        "format": "ArchivistTransportVolume/1",
        "required_features": features,
        "set_id": set_id,
        "volume_id": volume["volume_id"],
        "sequence": sequence,
        "record_bytes": linux_tape.RECORD_BYTES,
        "groups": [item["group_id"] for item in groups],
        "bootstrap_objects": [
            {"path": name, "bytes": item["bytes"], "sha256": item["sha256"]}
            for name, item in (helpers if helpers is not None else _bootstrap_objects())
        ],
    }
    terminal = {
        "format": "ArchivistTransportTerminal/1",
        "required_features": features,
        "set_id": set_id,
        "volume_id": volume["volume_id"],
        "sequence": sequence,
        "state": "COMPLETE",
        "bootstrap_sha256": bootstrap_sha,
        "groups": written
        if written is not None
        else [_terminal_entry(item, n) for n, item in enumerate(groups, 1)],
    }
    return bootstrap, terminal


class _VolumeFit:
    """Price two growing JSON arrays without rebuilding all prior groups."""

    def __init__(self, volume, set_id, helpers):
        self.volume = volume
        head, tail = _volume_records(volume, [], set_id, volume["sequence"], helpers=helpers)
        self.head = len(canonical(head))
        self.tail = len(canonical(tail))
        self.helpers = sum(_member_length(name, item["bytes"]) for name, item in helpers)
        self.features = set()
        self.payload = self.total = 0

    def place(self, group):
        """Commit a placement only if both records and the complete TARs fit."""
        count = len(self.volume["groups"])
        size = group["bytes"]
        available = self.volume["capacity"] - self.volume["reserve"]
        if (
            count + 3 > transport_reader.MAX_FILES  # bootstrap, groups, terminal
            or size > transport_reader.MAX_BYTES
            or self.total + size > available
        ):
            return False
        features = self.features.union(group.get("required_features", ()))
        extra = int(count > 0)  # separator in each inventory
        if features != self.features:
            extra += len(canonical(sorted(features))) - len(canonical(sorted(self.features)))
        head = self.head + extra + len(canonical(group["group_id"]))
        tail = self.tail + extra + len(canonical(_terminal_entry(group, count + 1)))
        if max(head, tail) > transport_reader.MAX_JSON:
            return False
        total = (
            self.payload
            + size
            + _tape_length(self.helpers + _member_length("VOLUME.json", head))
            + _tape_length(_member_length("TERMINAL.json", tail))
        )
        if total > available:
            return False
        self.head, self.tail, self.features = head, tail, features
        self.payload += size
        self.total = total
        self.volume["groups"].append(group)
        return True


def _image_sidecar_bytes(volume, helpers):
    """Exact logical lengths outside TAR files; metadata allowance is separate."""
    marker = _device_record(volume, "0" * 64)
    lengths = (
        [volume["bootstrap_bytes"]]
        + [g["bytes"] for g in volume["groups"]]
        + [volume["terminal_bytes"]]
    )
    marks = sum(
        len(
            canonical(
                {
                    "format": "ArchivistTapeFilemark/1",
                    "volume_id": volume["volume_id"],
                    "position": position,
                    "bytes": length,
                    "sha256": "0" * 64,
                }
            )
        )
        for position, length in enumerate(lengths)
    )
    helper_bytes = sum(
        item["bytes"] for name, item in helpers if name in ("READ_TAPE.py", "READ_NATIVE_TAPE.py")
    )
    return len(marker) + marks + helper_bytes


def preflight(store, bundles, media, progress=None):
    progress = progress or Progress()
    require(
        isinstance(bundles, list)
        and bundles
        and all(isinstance(path, (str, Path)) for path in bundles)
        and len(set(bundles)) == len(bundles),
        "TAPE_INPUT",
        "Choose distinct staged archive-set paths",
    )
    require(
        isinstance(media, list) and 1 <= len(media) <= transport_reader.MAX_FILES,
        "TAPE_MEDIA",
        "Choose explicit transport image destinations within the reader sequence range",
        maximum=transport_reader.MAX_FILES,
    )
    groups = []
    roots = []
    for bundle in bundles:
        root, index, _ = recovery.inspect(bundle, progress=progress.recovery_callback())
        roots.append(root)
        recovery.run(root, progress=progress.recovery_callback())
        kit = recovery.validate_kit(root, index, progress.recovery_callback())
        for selection in _selections(index):
            progress.check()
            with group_recipe(root, selection, progress, (root, index, kit)) as recipe:
                groups.append({key: value for key, value in recipe.items() if key != "entries"})
    require(
        len({item["group_id"] for item in groups}) == len(groups),
        "TAPE_GROUPS",
        "Duplicate transport group selection",
    )
    set_id = digest([item["group_id"] for item in groups])[:32]
    volumes = []
    for number, item in enumerate(media, 1):
        progress.check()
        require(
            isinstance(item, dict)
            and set(item) <= {"id", "path", "capacity", "reserve", "volume_id"},
            "TAPE_MEDIA",
            "Invalid file-backed transport medium descriptor",
        )
        label, capacity, reserve = item.get("id"), item.get("capacity"), item.get("reserve", 0)
        require(
            isinstance(label, str)
            and 1 <= len(label) <= 128
            and type(capacity) is int
            and type(reserve) is int
            and 0 <= reserve < capacity <= MAX_AGGREGATE,
            "TAPE_CAPACITY",
            "Use explicit native byte budgets and a nonnegative reserve",
        )
        target = no_links(Path(item["path"]), missing_ok=True)
        require(target.parent.is_dir(), "TAPE_PARENT", "Transport image parent must exist")
        require(
            not target.exists(),
            "TAPE_EXISTING",
            "Existing volume requires read-only inspection; no append, erase or automatic tail recovery is permitted",
            path=str(target),
        )
        require(
            all(disjoint(root, target) for root in roots),
            "TAPE_OVERLAP",
            "Transport output and staged archives must be separate",
        )
        destinations.destination_boundaries(store, target)
        volume_id = item.get(
            "volume_id",
            digest(
                {
                    "set": set_id,
                    "label": label,
                    "path": str(target),
                    "parent": root_identity(target.parent),
                }
            )[:32],
        )
        transport_reader.identifier(volume_id, 32)
        volumes.append(
            {
                "id": label,
                "path": str(target),
                "capacity": capacity,
                "reserve": reserve,
                "volume_id": volume_id,
                "parent_identity": root_identity(target.parent),
                "groups": [],
                "sequence": number,
            }
        )
    require(
        len({v["id"] for v in volumes}) == len(volumes)
        and len({v["path"] for v in volumes}) == len(volumes)
        and len({v["volume_id"] for v in volumes}) == len(volumes),
        "TAPE_MEDIA",
        "Media labels, paths and volume IDs must be distinct",
    )
    helpers = _bootstrap_objects()
    fits = [_VolumeFit(volume, set_id, helpers) for volume in volumes]
    unallocated = []
    for group in sorted(groups, key=lambda item: (-item["bytes"], item["group_id"])):
        progress.check()
        for fit in fits:
            if fit.place(group):
                break
        else:
            unallocated.append(
                {
                    "group_id": group["group_id"],
                    "bytes": group["bytes"],
                    "reason": "Complete group and local recovery material do not fit a remaining medium",
                }
            )
    require(
        not unallocated,
        "TAPE_CAPACITY",
        "Not every complete group fits; use more/larger media or rebuild smaller logical packages",
        unallocated=unallocated,
    )
    filesystem_budgets, filesystem_available = {}, {}
    for volume, fit in zip(volumes, fits):
        progress.check()
        bootstrap, terminal = _volume_records(
            volume, volume["groups"], set_id, volume["sequence"], helpers=helpers
        )
        volume["bootstrap_bytes"] = tar_length(_bootstrap_entries(bootstrap, helpers))
        volume["terminal_bytes"] = tar_length([_control("TERMINAL.json", terminal)])
        volume["required_bytes"] = fit.total
        if volume["groups"]:
            require(
                fit.total
                == volume["bootstrap_bytes"]
                + volume["terminal_bytes"]
                + sum(group["bytes"] for group in volume["groups"]),
                "TAPE_RECORD",
                "Transport sizing differs from the final encoded inventory",
            )
        parent = Path(volume["path"]).parent
        storage = storage_capabilities.inspect_path(parent, "destination")
        require(
            storage["read_only"] is not True, "TAPE_READ_ONLY", "Image destination is read-only"
        )
        largest_file = max(
            [volume["bootstrap_bytes"], volume["terminal_bytes"]]
            + [item["bytes"] for item in volume["groups"]]
        )
        limit = storage["max_file_bytes"]
        require(
            limit is None or largest_file <= limit,
            "TAPE_FILE_LIMIT",
            "A tape-file image exceeds the destination filesystem limit",
        )
        volume["capacity_domain"] = key = storage_capabilities.capacity_domain(storage)
        volume["storage_binding"] = storage["binding"]
        volume["image_sidecar_bytes"] = (
            _image_sidecar_bytes(volume, helpers) if volume["groups"] else 0
        )
        volume["image_file_bytes"] = volume["required_bytes"] + volume["image_sidecar_bytes"]
        volume["image_metadata_allowance"] = MODEL_OVERHEAD if volume["groups"] else 0
        volume["image_required_bytes"] = (
            volume["image_file_bytes"] + volume["image_metadata_allowance"]
        )
        if volume["groups"]:
            filesystem_budgets[key] = (
                filesystem_budgets.get(key, 0) + volume["image_required_bytes"]
            )
            filesystem_available[key] = min(
                filesystem_available.get(key, storage["free_bytes"]), storage["free_bytes"]
            )
    for key, required in filesystem_budgets.items():
        require(
            filesystem_available[key] >= required,
            "TAPE_IMAGE_SPACE",
            "Aggregate transport images and sidecars exceed observed free space on this filesystem",
            capacity_domain=key,
            required_bytes=required,
            available_bytes=filesystem_available[key],
        )
    selection = {
        "set_id": set_id,
        "volumes": volumes,
        "reader_sha256": hashlib.sha256(Path(transport_reader.__file__).read_bytes()).hexdigest(),
        "native_reader_sha256": hashlib.sha256(Path(linux_tape.__file__).read_bytes()).hexdigest(),
    }
    return {
        "operation": "transport_write",
        "adapter": "file-backed",
        **selection,
        "approval": digest(selection),
        "group_count": len(groups),
        "required_bytes": sum(v["required_bytes"] for v in volumes),
        "image_required_bytes": sum(v["image_required_bytes"] for v in volumes),
        "image_space_basis": "Exact logical TAR, marker, helper and filemark lengths plus explicit per-image metadata allowance; physical allocation can differ",
        "packing": "first-fit decreasing complete groups; not globally optimal",
        "physical_tape_qualified": False,
        "staging_retained": True,
        "append_allowed": False,
    }


def write(store, bundles, media, approval, progress=None, *, _faults=None):
    progress = progress or Progress()
    review = preflight(store, bundles, media, progress)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Transport inputs or destinations changed; review again",
        required=review["approval"],
    )
    results = []
    bundle_cache = {}
    for volume in review["volumes"]:
        if not volume["groups"]:
            continue
        progress.check()
        require(
            root_identity(Path(volume["path"]).parent) == volume["parent_identity"],
            "TAPE_PARENT_CHANGED",
            "Transport destination parent changed",
        )
        device = FileTape(volume["path"], {**volume, "approval": approval}, faults=_faults)
        try:
            progress.phase("Write sequential volume", volume["required_bytes"], "bytes")
            bootstrap, _ = _volume_records(
                volume, volume["groups"], review["set_id"], volume["sequence"]
            )
            mark = write_tar(device, _bootstrap_entries(bootstrap), progress)
            written = []
            for number, group in enumerate(volume["groups"], 1):
                progress.set_overall(number - 1, len(volume["groups"]), "transport groups")
                if group["bundle"] not in bundle_cache:
                    root = Path(group["bundle"])
                    kit = recovery.validate_kit(root, progress=progress.recovery_callback())
                    bundle_cache[group["bundle"]] = (root, kit["index"], kit)
                with group_recipe(
                    group["bundle"], group["package_ids"], progress, bundle_cache[group["bundle"]]
                ) as recipe:
                    require(
                        recipe["group_id"] == group["group_id"]
                        and recipe["bytes"] == group["bytes"],
                        "TAPE_SOURCE_CHANGED",
                        "Transport group changed after approval",
                    )
                    item = write_tar(device, recipe["entries"], progress)
                require(item["bytes"] == group["bytes"], "TAPE_RECORD", "Tape file length changed")
                written.append(_terminal_entry(group, number, item["sha256"]))
            _, terminal = _volume_records(
                volume,
                volume["groups"],
                review["set_id"],
                volume["sequence"],
                mark["sha256"],
                written,
            )
            write_tar(device, [_control("TERMINAL.json", terminal)], progress)
        except BaseException as exc:
            try:
                device.close()
            except BaseException as cleanup:
                exc.transport_cleanup_error = str(cleanup)
            raise
        else:
            device.close()
        result = transport_reader.inspect_volume(
            volume["path"], volume["volume_id"], progress=progress.recovery_callback()
        )
        require(
            result["state"] == "READBACK_VERIFIED",
            "TAPE_VERIFY",
            "Closed transport volume failed readback",
            result=result,
        )
        # Convenience copy; its SHA-256 is bound into the preflight, while the
        # sealed ordinary helpers remain inside every transport group.
        for filename, module, key in (
            ("READ_TAPE.py", transport_reader, "reader_sha256"),
            ("READ_NATIVE_TAPE.py", linux_tape, "native_reader_sha256"),
        ):
            helper = Path(module.__file__).read_bytes()
            require(
                hashlib.sha256(helper).hexdigest() == review[key],
                "TAPE_HELPER_CHANGED",
                "Transport helper changed after approval",
            )
            with (Path(volume["path"]) / filename).open("xb") as output:
                output.write(helper)
                output.flush()
                os.fsync(output.fileno())
        results.append({**result, "path": volume["path"], "label": volume["id"]})
    return {
        "state": "TRANSPORT_READBACK_VERIFIED",
        "adapter": "file-backed",
        "set_id": review["set_id"],
        "volumes": results,
        "staging_retained": True,
        "physical_tape_qualified": False,
    }


def preflight_read(store, image, output, expected_volume=None, progress=None):
    progress = progress or Progress()
    target = no_links(Path(output), missing_ok=True)
    require(
        target.parent.is_dir() and not target.exists(),
        "TAPE_READ_OUTPUT",
        "Recover transport groups into a NEW directory under an existing parent",
    )
    root = no_links(Path(image))
    require(
        disjoint(root, target),
        "TAPE_READ_OVERLAP",
        "Input image and recovery output must be separate",
    )
    destinations.destination_boundaries(store, target)
    report = transport_reader.inspect_volume(
        root, expected_volume, progress=progress.recovery_callback()
    )
    require(
        report["groups"], "TAPE_NO_GROUPS", "No fully synchronized readable groups are available"
    )
    required = sum(item["bytes"] for item in report["groups"]) + MODEL_OVERHEAD
    storage = storage_capabilities.inspect_path(target.parent, "restore")
    require(storage["read_only"] is not True, "TAPE_READ_ONLY", "Recovery destination is read-only")
    # Whole outer TAR length is a conservative upper bound for each extracted
    # encoded object. A known smaller filesystem cap refuses before output I/O.
    limit = storage["max_file_bytes"]
    require(
        limit is None or all(item["bytes"] <= limit for item in report["groups"]),
        "TAPE_FILE_LIMIT",
        "Transport group may contain an object exceeding this filesystem limit",
    )
    require(
        shutil.disk_usage(target.parent).free >= required,
        "TAPE_READ_SPACE",
        "Insufficient observed space for recovered archive groups",
    )
    selection = {
        "image": str(root),
        "image_identity": root_identity(root),
        "volume_id": report["volume_id"],
        "bootstrap_sha256": report["bootstrap_sha256"],
        "groups": report["groups"],
        "terminal_sha256": report.get("terminal_sha256"),
        "output": str(target),
        "output_parent_identity": root_identity(target.parent),
    }
    return {
        "operation": "transport_read",
        **selection,
        "approval": digest(selection),
        "required_bytes": required,
        "volume_state": report["state"],
        "issues": report["issues"],
        "missing_group_ids": report["missing_group_ids"],
        "physical_tape_qualified": False,
    }


def read(store, image, output, approval, expected_volume=None, progress=None):
    progress = progress or Progress()
    review = preflight_read(store, image, output, expected_volume, progress)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Transport image or restore destination changed; review again",
        required=review["approval"],
    )
    output_review = transport_reader.write_review(image, output, review["volume_id"])
    result = transport_reader.inspect_volume(
        image,
        review["volume_id"],
        output,
        progress.recovery_callback(),
        write_approval=output_review["approval"],
    )
    verified = []
    for group in result["groups"]:
        report = recovery.run(group["output"], progress=progress.recovery_callback())
        verified.append(
            {"group_id": group["group_id"], "output": group["output"], "verification": report}
        )
    return {
        "state": "ARCHIVE_GROUPS_VERIFIED"
        if result["state"] == "READBACK_VERIFIED"
        else "PARTIAL_ARCHIVE_GROUPS_VERIFIED",
        "volume": result,
        "groups": verified,
        "physical_tape_qualified": False,
    }
