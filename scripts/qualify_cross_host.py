#!/usr/bin/env python3
"""Create trusted tiny native corpora and restore other hosts' exact-source sets.

No device, mount or existing source target is accepted. All operation fixtures
are created inside an owned TemporaryDirectory, capped at 256 MiB per corpus.
Only an exact copy of this checkout's trusted recovery helper is executed.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from archivist import __version__, recovery, storage_capabilities
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.compat import platform_description
from archivist.util import Problem, canonical, hash_file, json_read, no_links, require
from scripts.qualify_additional_filesystems import source_identity
from scripts.qualify_native_metadata import _write_fixture, verify_fixture

MAX_CORPUS_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 4096
MAX_MIXED_BYTES = 256 * 1024
MIXED_METHODS = {"zip-deflate": zipfile.ZIP_DEFLATED, "zip-store": zipfile.ZIP_STORED}
MIXED_CODECS = tuple(sorted(("none", *MIXED_METHODS, *recovery.SEVEN_METHODS)))
MAX_MANIFEST_BYTES = 1024 * 1024
HOSTS = ("linux", "win32", "darwin")


def _path(name, *, empty=False):
    require(isinstance(name, str), "CROSS_MEMBER", "Corpus paths must be text")
    if empty and name == "":
        return name
    require(
        0 < len(name) <= 4096
        and not PurePosixPath(name).is_absolute()
        and not any(ord(char) < 32 or ord(char) == 127 for char in name)
        and not any(char in name for char in '\\:*?"<>|')
        and all(
            part not in ("", ".", "..")
            and not part.endswith((".", " "))
            and not re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?", part)
            for part in name.split("/")
        ),
        "CROSS_MEMBER",
        "Unsafe or nonportable corpus path",
    )
    return name


def _unique_paths(names):
    observed = set()
    for name in names:
        _path(name)
        key = unicodedata.normalize("NFC", name).casefold()
        require(key not in observed, "CROSS_MEMBER", "Corpus paths alias on another host")
        observed.add(key)
    for key in observed:
        require(
            not any(
                parent.as_posix() in observed
                for parent in PurePosixPath(key).parents
                if str(parent) != "."
            ),
            "CROSS_MEMBER",
            "Corpus file is also a parent directory",
        )


def _object_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "CROSS_MANIFEST", "Duplicate corpus JSON key")
        result[key] = value
    return result


def _json(data):
    def invalid_constant(_value):
        raise Problem("CROSS_MANIFEST", "Non-finite corpus JSON number")

    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=_object_pairs, parse_constant=invalid_constant
        )
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Problem("CROSS_MANIFEST", "Invalid bounded corpus JSON") from exc


def _hash_record(record):
    require(
        isinstance(record, dict)
        and type(record.get("bytes")) is int
        and 0 <= record["bytes"] <= MAX_CORPUS_BYTES
        and isinstance(record.get("sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", record["sha256"]) is not None,
        "CROSS_MANIFEST",
        "Invalid corpus byte/hash record",
    )


def _fixture(fixture, source_host, name):
    profile = {
        "ordinary": recovery.BASE_PROFILE,
        "mixed": recovery.BASE_PROFILE,
        "xattrs": recovery.XATTR_PROFILE,
        "native": recovery.APPLE_PROFILE if source_host == "darwin" else recovery.WINDOWS_PROFILE,
    }[name]
    require(
        isinstance(fixture, dict)
        and fixture.get("profile") == profile
        and isinstance(fixture.get("files"), dict)
        and 1 <= len(fixture["files"]) <= 128
        and isinstance(fixture.get("directories"), list)
        and 1 <= len(fixture["directories"]) <= 128
        and isinstance(fixture.get("metadata"), dict)
        and len(fixture["metadata"]) <= 128,
        "CROSS_MANIFEST",
        "Invalid independent fixture oracle",
    )
    _path(fixture.get("namespace"))
    require("/" not in fixture["namespace"], "CROSS_MEMBER", "Namespace must be one safe component")
    _unique_paths(fixture["files"])
    directories = fixture["directories"]
    require(
        all(isinstance(item, str) for item in directories),
        "CROSS_MEMBER",
        "Invalid fixture directory",
    )
    require(
        "" in directories and len(set(directories)) == len(directories),
        "CROSS_MANIFEST",
        "Invalid fixture directories",
    )
    for directory in directories:
        _path(directory, empty=True)
        require(
            directory not in fixture["files"], "CROSS_MEMBER", "Fixture directory aliases a file"
        )
    for record in fixture["files"].values():
        _hash_record(record)
        for field in ("mtime_ns", "mode"):
            if field in record:
                require(
                    type(record[field]) is int, "CROSS_MANIFEST", "Invalid ordinary metadata oracle"
                )
    for member, record in fixture["metadata"].items():
        _path(member, empty=True)
        require(
            member in fixture["files"] or member in directories,
            "CROSS_MEMBER",
            "Metadata owner is absent",
        )
        require(
            isinstance(record, dict)
            and isinstance(record.get("attributes"), dict)
            and isinstance(record.get("streams"), dict)
            and len(record["attributes"]) <= 64
            and len(record["streams"]) <= 64,
            "CROSS_MANIFEST",
            "Invalid native metadata oracle",
        )
        for attribute, value in record["attributes"].items():
            _path(attribute)
            require(
                "/" not in attribute and isinstance(value, str) and len(value) <= 65536,
                "CROSS_MANIFEST",
                "Invalid native attribute oracle",
            )
            try:
                base64.b64decode(value, validate=True)
            except (ValueError, TypeError) as exc:
                raise Problem("CROSS_MANIFEST", "Invalid native attribute encoding") from exc
        for stream, value in record["streams"].items():
            _path(stream)
            require("/" not in stream, "CROSS_MEMBER", "Native stream name contains a path")
            _hash_record(value)
    if profile == recovery.XATTR_PROFILE:
        attribute = fixture.get("xattr")
        require(isinstance(attribute, dict), "CROSS_MANIFEST", "Missing xattr oracle")
        _path(attribute.get("path"))
        require(
            attribute["path"] in fixture["files"]
            and attribute.get("name") == "user.archivist-cross-host"
            and isinstance(attribute.get("value_hex"), str)
            and len(attribute["value_hex"]) <= 65536
            and re.fullmatch(r"(?:[0-9a-f]{2})*", attribute["value_hex"]) is not None,
            "CROSS_MANIFEST",
            "Invalid xattr oracle",
        )


def _manifest(manifest, expected_commit):
    require(isinstance(manifest, dict), "CROSS_MANIFEST", "Corpus manifest must be an object")
    require(
        manifest.get("format") == "ArchivistCrossHostCorpus/2"
        and manifest.get("source_commit") == expected_commit
        and manifest.get("source_head_sha") == expected_commit
        and isinstance(manifest.get("source_tree_sha"), str)
        and re.fullmatch(r"[0-9a-f]{40}", manifest["source_tree_sha"]) is not None
        and manifest.get("product_version") == __version__
        and manifest.get("host") in HOSTS
        and type(manifest.get("source_dirty")) is bool
        and type(manifest.get("development_only")) is bool,
        "CROSS_SOURCE",
        "Corpus belongs to different or invalid source/version/host",
    )
    entries, files = manifest.get("entries"), manifest.get("files")
    require(
        isinstance(entries, list)
        and len(entries) == 3
        and isinstance(files, list)
        and 1 <= len(files) <= MAX_MEMBERS,
        "CROSS_MANIFEST",
        "Invalid corpus scenario/file inventory",
    )
    wanted = {"ordinary", "mixed", "xattrs" if manifest["host"] == "linux" else "native"}
    require(
        all(isinstance(entry, dict) and isinstance(entry.get("name"), str) for entry in entries)
        and {entry["name"] for entry in entries} == wanted,
        "CROSS_MANIFEST",
        "Missing, duplicate or unsupported corpus scenario",
    )
    for entry in entries:
        require(
            entry.get("archive") == "sets/" + entry["name"],
            "CROSS_MEMBER",
            "Invalid corpus archive reference",
        )
        _fixture(entry.get("fixture"), manifest["host"], entry["name"])
    inventory = {}
    for row in files:
        _hash_record(row)
        name = _path(row.get("name"))
        require(
            name.startswith(tuple("sets/" + entry["name"] + "/" for entry in entries)),
            "CROSS_MEMBER",
            "Corpus member is outside its declared archive",
        )
        require(name not in inventory, "CROSS_MANIFEST", "Duplicate corpus inventory entry")
        inventory[name] = row
    _unique_paths(inventory)
    require(
        sum(row["bytes"] for row in files) <= MAX_CORPUS_BYTES,
        "CROSS_LIMIT",
        "Corpus inventory exceeds budget",
    )
    for entry in entries:
        helper = inventory.get(entry["archive"] + "/RESTORE.py")
        require(
            helper is not None and entry.get("helper_sha256") == helper["sha256"],
            "CROSS_HELPER",
            "Corpus helper inventory differs",
        )
    refusals = manifest.get("source_refusals")
    require(isinstance(refusals, list), "CROSS_MANIFEST", "Invalid source-refusal inventory")
    if manifest["host"] == "linux":
        require(
            len(refusals) == 1
            and isinstance(refusals[0], dict)
            and refusals[0].get("scenario") == "case-collision"
            and refusals[0].get("state") == "PASS"
            and refusals[0].get("code") == "SOURCE_ERRORS"
            and refusals[0].get("reason_code") == "PORTABLE_COLLISION"
            and refusals[0].get("output_created") is False
            and refusals[0].get("source_payload_unchanged") is True,
            "CROSS_MANIFEST",
            "Missing explicit Linux source-collision refusal",
        )
    else:
        require(not refusals, "CROSS_MANIFEST", "Unexpected source-refusal scenario")
    return inventory


def host():
    return "linux" if sys.platform.startswith("linux") else sys.platform


def source_record():
    measured = source_identity()
    return {
        "source_commit": measured["source_head_sha"],
        "product_version": __version__,
        **measured,
        "platform": platform_description(),
        "host": host(),
        "python": sys.version,
    }


def _source_unchanged(before):
    after = source_record()
    require(
        all(
            before[key] == after[key]
            for key in ("source_commit", "source_tree_sha", "source_dirty", "product_version")
        ),
        "CROSS_SOURCE",
        "Source identity changed during qualification",
    )


def _check_mixed_tree(output, fixture):
    """Reject extra children as well as omissions in the restored source namespace."""
    root = no_links(output / fixture["namespace"])
    expected = sorted(
        (unicodedata.normalize("NFC", name), directory)
        for directory, paths in ((True, fixture["directories"]), (False, fixture["files"]))
        for name in paths
        if name
    )
    observed = []
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            require(len(observed) < len(expected), "CROSS_TREE", "Unexpected restored entry")
            path = no_links(path)
            directory = path.is_dir()
            require(directory or path.is_file(), "CROSS_TREE", "Unexpected restored file type")
            observed.append(
                (unicodedata.normalize("NFC", path.relative_to(root).as_posix()), directory)
            )
            if directory:
                pending.append(path)
    require(sorted(observed) == expected, "CROSS_TREE", "Mixed restored namespace differs")


def _ordinary_metadata(output, fixture):
    """Independent stat oracle; do not turn OS precision/mode loss into fidelity."""
    checked = 0
    mismatches = []
    for relative, expected in fixture["files"].items():
        actual = no_links(output / fixture["namespace"] / relative).stat()
        for field, observed in (
            ("mtime_ns", actual.st_mtime_ns),
            ("mode", stat.S_IMODE(actual.st_mode)),
        ):
            if field in expected:
                checked += 1
                if expected[field] != observed:
                    mismatches.append(
                        {
                            "path": relative,
                            "field": field,
                            "expected": str(expected[field]),
                            "observed": str(observed),
                        }
                    )
    return {
        "state": "DEGRADED" if mismatches else "VERIFIED",
        "fields_checked": checked,
        "mismatches": mismatches,
        "boundary": "Ordinary file modification times and mode bits; directory times, ACLs, ownership and birth times are not qualified. Cross-host precision/mode differences are recorded, never claimed preserved.",
    }


def _native_refusal(process, destination, profile):
    reason = {
        recovery.APPLE_PROFILE: "Apple forks require native macOS APIs; choose portable or discard recovery explicitly",
        recovery.WINDOWS_PROFILE: "Windows ADS require native Windows APIs; choose portable or discard recovery explicitly",
    }[profile]
    # The trusted standalone CLI prints its write-location review before the
    # final diagnostic, even for an incompatible native host. Accept that one
    # documented JSON prelude, never arbitrary text containing a refusal.
    prelude, separator, diagnostic = process.stderr.strip().rpartition("\n")
    try:
        review = _json(prelude.encode("utf-8"))
    except Problem:
        review = None
    require(
        isinstance(review, dict)
        and set(review)
        == {"scratch", "scratch_identity", "restore", "archive_read_only", "os_read_only_changed"}
        and isinstance(review["scratch"], str)
        and isinstance(review["scratch_identity"], dict)
        and isinstance(review["archive_read_only"], str)
        and review["os_read_only_changed"] is False
        and isinstance(review["restore"], dict)
        and review["restore"].get("format") == "ArchivistRecoveryWriteApproval/1"
        and review["restore"].get("archive") == review["archive_read_only"]
        and review["restore"].get("output") == str(destination)
        and review["restore"].get("role") == "restore",
        "CROSS_REFUSAL",
        "Native refusal must follow the standalone CLI's exact write-location review",
    )
    require(
        process.returncode == 1
        and not process.stdout.strip()
        and not destination.exists()
        and not destination.is_symlink()
        and not list(destination.parent.glob("." + destination.name + ".partial-*"))
        and separator
        and diagnostic == "ERROR: " + reason,
        "CROSS_REFUSAL",
        "Incompatible native metadata must give its specific refusal before publication",
    )
    return {
        "state": "PASS",
        "outcome": "EXPLICIT_NATIVE_REFUSAL",
        "output_created": False,
        "reason": reason,
    }


def _ordinary(root, *, collision=False, mixed=False):
    root.mkdir()
    (root / "empty-directory").mkdir()
    (root / "nested").mkdir()
    bodies = {
        "zero": b"",
        "plain.txt": b"ordinary bytes\0\n",
        "nested/Café-日本語.txt": "Unicode content α\n".encode(),
        "boundary.bin": bytes(range(256)) * 257,
        "readonly.txt": b"read after final modes",
    }
    directories = ["", "empty-directory", "nested"]
    if mixed:
        for group in ("stored", "copy", "lzma"):
            (root / group).mkdir()
            directories.append(group)
        bodies["copy/chunk.bin"] = bytes(range(256)) * 100
        bodies["lzma/tables-λ.txt"] = b"column,value,unit\n" * 4096
        bodies["stored/boundary.bin"] = bodies.pop("boundary.bin")
        bodies["nested/Café-日本語.txt"] *= 1000
    if collision:
        bodies.update({"CasePair": b"upper", "casepair": b"lower"})
    files = {}
    for name, body in bodies.items():
        path = root.joinpath(*name.split("/"))
        path.write_bytes(body)
        os.utime(path, ns=(1700000000123456000, 1700000000123456000))
        if name == "readonly.txt":
            path.chmod(0o400)
        files[name] = {
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "mtime_ns": path.stat().st_mtime_ns,
            "mode": stat.S_IMODE(path.stat().st_mode),
        }
    return {
        "profile": recovery.BASE_PROFILE,
        "files": files,
        "directories": directories,
        "metadata": {},
    }


def _mixed_plan(app, plan):
    groups = app.call("packages", {"plan_id": plan["id"]})["packages"]
    data = {p["anchor"]: p["id"] for p in groups if p["kind"] == "data"}
    require(
        {"stored", "nested", "copy", "lzma"} <= data.keys(),
        "CROSS_PLAN",
        "Missing mixed data groups",
    )
    return approved_call(
        app,
        "revise",
        {
            "plan_id": plan["id"],
            "codec_changes": {
                data["stored"]: {"codec": "zip-store"},
                data["copy"]: {"codec": "7z-copy"},
                data["lzma"]: {"codec": "7z-lzma2", "level": 3},
                data["nested"]: {"codec": "zip-deflate", "level": 6},
            },
        },
    )


def _mixed_replica(app, area, fixture_root, fixture, built):
    """Only send the retained replica. Keep the original offline throughout copying."""
    compared = approved_call(app, "compare_source", {"build_id": built["build_id"]})
    require(
        compared["state"] == "SOURCE_MATCH"
        and compared["source_bytes_read"] == sum(f["bytes"] for f in fixture["files"].values()),
        "CROSS_SOURCE",
        "Mixed source comparison did not cover the fixture",
    )
    fixture_root.rename(area / "offline-mixed-source")
    dest = approved_call(app, "destination", {"path": str(area / "replica"), "label": "Disposable"})
    copied = approved_call(app, "copy", {"bundle": built["path"], "destination": dest["id"]})
    require(copied["state"] == "COPY_READBACK", "CROSS_COPY", "Missing replica readback")
    return shutil.copytree(copied["path"], area / "sets" / "mixed")


def _build(area, fixture_root, profile, fixture, name):
    for relative, record in fixture["files"].items():
        value = (fixture_root / relative).stat()
        record.update(mtime_ns=value.st_mtime_ns, mode=stat.S_IMODE(value.st_mode))
    workspace = area / (name + "-control")
    approval = Application.review_workspace(workspace)
    app = Application(workspace, workspace_approval=approval["approval"])
    observed = approved_call(
        app, "scan", {"root": str(fixture_root), "backend": "filesystem", "hash_files": True}
    )
    plan = approved_call(
        app,
        "plan",
        {
            "snapshots": [observed["snapshot_id"]],
            "policy": {
                "minimum": 0,
                "target": 4 * 1024 * 1024,
                "maximum": 8 * 1024 * 1024,
                "codec": "none",
            },
        },
    )
    output = area / "sets" / name
    if name == "mixed":
        plan = _mixed_plan(app, plan)
        output = area / "mixed-stage"
    args = {"plan_id": plan["id"], "output": str(output), "preservation": profile}
    try:
        review = app.call("preflight_build", args)
    except Problem as exc:
        if name != "case-collision" or exc.code != "SOURCE_ERRORS":
            raise
        issues = app.call("issues", {"snapshot_id": observed["snapshot_id"]})
        require(
            "PORTABLE_COLLISION" in json.dumps(issues),
            "CROSS_REFUSAL",
            "Expected source name-collision evidence",
        )
        require(not Path(args["output"]).exists(), "CROSS_REFUSAL", "Refused source created output")
        for relative, record in fixture["files"].items():
            require(
                hash_file(fixture_root / relative) == record["sha256"],
                "CROSS_SOURCE",
                "Refused source bytes changed",
            )
        return {
            "scenario": name,
            "state": "PASS",
            "stage": "source-preflight",
            "code": exc.code,
            "reason_code": "PORTABLE_COLLISION",
            "output_created": False,
            "source_payload_unchanged": True,
        }
    built = app.call("build", {**args, "approval": review["approval"]})
    storage = storage_capabilities.inspect_path(fixture_root, "source")
    bundle = Path(built["path"])
    if name == "mixed":
        bundle = _mixed_replica(app, area, fixture_root, fixture, built)
        _bounded_bundle(bundle, mixed=True)
    index = json_read(bundle / "ARCHIVE.json")
    fixture["namespace"] = index["sources"][0]["namespace"]
    return {
        "name": name,
        "archive": "sets/" + name,
        "fixture": fixture,
        "source_storage": storage,
        "helper_sha256": hash_file(bundle / "RESTORE.py"),
    }


def create(output, *, allow_dirty=False):
    provenance = source_record()
    require(host() in HOSTS, "CROSS_HOST", "Unsupported corpus host")
    require(
        allow_dirty or not provenance["source_dirty"],
        "CROSS_SOURCE",
        "Corpus requires clean exact source",
    )
    output = no_links(Path(output).absolute(), missing_ok=True)
    require(not output.exists(), "CROSS_OUTPUT", "Corpus output must be new")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="archivist-cross-create-") as td:
        area = Path(td).resolve()
        (area / "sets").mkdir()
        refusals = []
        plain = area / "ordinary-source"
        entries = [_build(area, plain, recovery.BASE_PROFILE, _ordinary(plain), "ordinary")]
        mixed = area / "mixed-source"
        entries.append(
            _build(area, mixed, recovery.BASE_PROFILE, _ordinary(mixed, mixed=True), "mixed")
        )
        if host() in ("darwin", "win32"):
            profile = recovery.APPLE_PROFILE if host() == "darwin" else recovery.WINDOWS_PROFILE
            native = area / "native-source"
            entries.append(_build(area, native, profile, _write_fixture(native, profile), "native"))
        else:
            extended = area / "xattr-source"
            fixture = _ordinary(extended)
            value = b"explicit user attribute\0\xff"
            os.setxattr(extended / "plain.txt", "user.archivist-cross-host", value)
            fixture.update(
                profile=recovery.XATTR_PROFILE,
                xattr={
                    "path": "plain.txt",
                    "name": "user.archivist-cross-host",
                    "value_hex": value.hex(),
                },
            )
            entries.append(_build(area, extended, recovery.XATTR_PROFILE, fixture, "xattrs"))
            collision = area / "collision-source"
            refusals.append(
                _build(
                    area,
                    collision,
                    recovery.BASE_PROFILE,
                    _ordinary(collision, collision=True),
                    "case-collision",
                )
            )
        manifest = {
            "format": "ArchivistCrossHostCorpus/2",
            **provenance,
            "entries": entries,
            "source_refusals": refusals,
            "development_only": bool(allow_dirty),
            "files": [],
        }
        for path in sorted((area / "sets").rglob("*")):
            if path.is_file():
                require(not path.is_symlink(), "CROSS_MEMBER", "Corpus may not contain links")
                manifest["files"].append(
                    {
                        "name": path.relative_to(area).as_posix(),
                        "bytes": path.stat().st_size,
                        "sha256": hash_file(path),
                    }
                )
        require(
            len(manifest["files"]) <= MAX_MEMBERS
            and sum(row["bytes"] for row in manifest["files"]) <= MAX_CORPUS_BYTES,
            "CROSS_LIMIT",
            "Corpus exceeds its owned-fixture budget",
        )
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("CORPUS.json", canonical(manifest))
            for row in manifest["files"]:
                archive.write(area / row["name"], row["name"])
    require(not area.exists(), "CROSS_CLEANUP", "Owned corpus fixture remains")
    _source_unchanged(provenance)
    return {
        "format": "ArchivistCrossHostCreation/2",
        **provenance,
        "state": "PASS",
        "archive": output.name,
        "development_only": bool(allow_dirty),
        "archive_sha256": hash_file(output),
        "bytes": output.stat().st_size,
        "entries": len(entries),
        "cleanup_complete": True,
        "source_unchanged_during_run": True,
        "fixture_budget_bytes": MAX_CORPUS_BYTES,
    }


def extract(archive_path, target, expected_commit):
    """Validate the entire bounded inventory before writing an owned extraction."""
    archive_path, target = Path(archive_path), Path(target)
    no_links(archive_path)
    no_links(target, missing_ok=True)
    require(not target.exists(), "CROSS_OUTPUT", "Corpus extraction requires a new owned directory")
    require(
        archive_path.is_file() and archive_path.stat().st_size <= MAX_CORPUS_BYTES,
        "CROSS_LIMIT",
        "Corpus input exceeds its encoded-size budget",
    )
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            require(
                len(names) == len(set(names)) and len(names) <= MAX_MEMBERS + 1,
                "CROSS_MEMBER",
                "Duplicate or oversized corpus member inventory",
            )
            _unique_paths(names)
            require(
                sum(item.file_size for item in infos) <= MAX_CORPUS_BYTES
                and all(item.file_size >= 0 for item in infos),
                "CROSS_LIMIT",
                "Corpus expanded size exceeds its budget",
            )
            for item in infos:
                require(
                    item.filename == item.orig_filename
                    and not item.is_dir()
                    and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                    and not (item.flag_bits & 1)
                    and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                    "CROSS_MEMBER",
                    "Unsupported corpus member type or encoding",
                )
            require(
                "CORPUS.json" in names
                and archive.getinfo("CORPUS.json").file_size <= MAX_MANIFEST_BYTES,
                "CROSS_MANIFEST",
                "Missing or oversized corpus manifest",
            )
            manifest = _json(archive.read("CORPUS.json"))
            expected = _manifest(manifest, expected_commit)
            require(
                set(expected) | {"CORPUS.json"} == set(names),
                "CROSS_MANIFEST",
                "Corpus inventory differs from manifest",
            )
            for name, row in expected.items():
                require(
                    archive.getinfo(name).file_size == row["bytes"],
                    "CROSS_LENGTH",
                    "Corpus length differs",
                )
            target.mkdir(mode=0o700)
            for name, row in expected.items():
                path = target.joinpath(*name.split("/"))
                path.parent.mkdir(parents=True, exist_ok=True)
                total, digest = 0, hashlib.sha256()
                with archive.open(name) as source, path.open("xb") as destination:
                    while True:
                        chunk = source.read(min(1024 * 1024, row["bytes"] - total + 1))
                        if not chunk:
                            break
                        total += len(chunk)
                        require(
                            total <= row["bytes"],
                            "CROSS_LENGTH",
                            "Corpus expanded beyond declared length",
                        )
                        digest.update(chunk)
                        destination.write(chunk)
                require(
                    total == row["bytes"] and digest.hexdigest() == row["sha256"],
                    "CROSS_HASH",
                    "Corpus content differs",
                )
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        raise Problem("CROSS_ZIP", "Invalid or unsupported corpus ZIP") from exc
    return manifest


def _restore(
    bundle, output, scratch, *, policy="native", discard_xattrs=False, mixed=False, member_paths=()
):
    # Never run helper code merely because it arrived inside a ZIP/archive.
    require(
        hash_file(bundle / "RESTORE.py") == hash_file(Path(recovery.__file__)),
        "CROSS_HELPER",
        "Only this exact source's trusted helper may execute",
    )
    codecs = _bounded_bundle(bundle, mixed=mixed)
    argv = [
        sys.executable,
        "-I",
        "-S",
        str(bundle / "RESTORE.py"),
        str(bundle),
        "--to",
        str(output),
        "--scratch",
        str(scratch),
        "--yes",
        "--permissions",
        "--native-metadata",
        policy,
    ]
    for name in member_paths:
        argv.extend(("--member", name))
    if discard_xattrs:
        argv.append("--discard-xattrs")
    result = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    return result, json.loads(result.stdout) if result.returncode == 0 else None, codecs


def _verify_selection(bundle, destination, scratch, fixture, *, mixed):
    """Compare the copied helper's partial output to the producer's source truth."""
    names = ["zero", "nested", "empty-directory"]
    if mixed:
        names.extend(["copy/chunk.bin", "lzma", "stored/boundary.bin"])
    requested = sorted(fixture["namespace"] + "/" + name for name in names)
    process, result, _ = _restore(bundle, destination, scratch, mixed=mixed, member_paths=requested)
    # Deliberately independent of the reader's path and grouping logic. The
    # ordinary boundary file is only selected in the mixed fixture.
    omitted = {"plain.txt", "readonly.txt"}
    if not mixed:
        omitted.add("boundary.bin")
    files = {name: record for name, record in fixture["files"].items() if name not in omitted}
    expected = {**fixture, "files": files}
    require(
        process.returncode == 0
        and result["state"] == "RESTORED_VERIFIED"
        and result.get("scope") == "PARTIAL_PLAN"
        and result.get("member_paths") == requested
        and result.get("logical_bytes") == sum(file["bytes"] for file in files.values()),
        "CROSS_SELECTION",
        "Selective recovery failed or reported the wrong extent",
        stderr=process.stderr[-4096:],
    )
    require(
        [p.name for p in destination.iterdir()] == [fixture["namespace"]],
        "CROSS_SELECTION",
        "Unexpected output outside the selected namespace",
    )
    _check_mixed_tree(destination, expected)
    oracle = verify_fixture(destination, expected, policy="native")
    return {
        "scope": result["scope"],
        "state": result["state"],
        "requested": len(requested),
        "ordinary_files": oracle["ordinary_files"],
        "directories": oracle["directories"],
        "logical_bytes": result["logical_bytes"],
        "exact_tree": True,
    }


def _mixed_zip_bytes(path, receipt):
    """Check the tiny fixture's central directory and actual decoded length independently."""
    require(
        path.stat().st_size <= MAX_MIXED_BYTES
        and receipt["member_count"] == 1
        and receipt.get("codec") in tuple(MIXED_METHODS),
        "CROSS_LIMIT",
        "Unexpected mixed ZIP size or member count",
    )
    try:
        with zipfile.ZipFile(path) as archive:
            require(len(archive.filelist) == 1, "CROSS_LIMIT", "Expected one ZIP member")
            item = archive.filelist[0]
            require(
                not item.is_dir()
                and not item.flag_bits & 1
                and item.compress_type == MIXED_METHODS[receipt["codec"]]
                and type(receipt.get("logical_bytes")) is int
                and 0 < item.file_size == receipt["logical_bytes"] <= MAX_MIXED_BYTES,
                "CROSS_LIMIT",
                "Wrong mixed method or expanded length",
            )
            with archive.open(item) as stream:
                size = len(stream.read(MAX_MIXED_BYTES + 1))
            require(size == item.file_size, "CROSS_LENGTH", "Mixed ZIP length differs")
            return size
    except (OSError, EOFError, zipfile.BadZipFile) as exc:
        raise Problem("CROSS_ZIP", "Invalid nested mixed ZIP") from exc


def _mixed_seven_bytes(path, receipt):
    """Read a single bounded 7z stream to EOF before admitting the host fixture."""
    length = path.stat().st_size
    require(
        length <= MAX_MIXED_BYTES
        and receipt["member_count"] == 1
        and receipt["codec"] in recovery.SEVEN_METHODS
        and 0 < receipt["logical_bytes"] <= MAX_MIXED_BYTES,
        "CROSS_LIMIT",
        "Unexpected mixed 7z size or member count",
    )
    try:
        with path.open("rb") as raw:
            archive = recovery.SevenArchive(raw, length, receipt["codec"], limit=1)
            entries = archive.infolist()
            require(
                len(entries) == 1 and entries[0]["size"] == receipt["logical_bytes"],
                "CROSS_LIMIT",
                "Unexpected mixed 7z expansion",
            )
            with archive.open(entries[0]) as stream:
                size = len(stream.read(receipt["logical_bytes"] + 1))
            require(size == receipt["logical_bytes"], "CROSS_LENGTH", "Mixed 7z length differs")
            return size
    except (OSError, EOFError, recovery.RecoveryError) as exc:
        raise Problem("CROSS_SEVEN", "Invalid nested mixed 7z") from exc


def _bounded_bundle(bundle, *, mixed=False):
    """ZIP and 7z are restricted to the mixed replica. Check all nested budgets before restoration."""

    def document(path):
        require(
            path.is_file() and path.stat().st_size <= MAX_MANIFEST_BYTES,
            "CROSS_LIMIT",
            "Oversized or absent nested archive metadata",
        )
        return _json(path.read_bytes())

    index = document(bundle / "ARCHIVE.json")
    require(
        isinstance(index, dict)
        and isinstance(index.get("packages"), list)
        and 1 <= len(index["packages"]) <= 128,
        "CROSS_MANIFEST",
        "Invalid bounded archive package list",
    )
    data_codecs = []
    expanded = members = metadata_bytes = 0
    for package in index["packages"]:
        require(isinstance(package, dict), "CROSS_MANIFEST", "Invalid archive package")
        receipt_path = _path(package.get("receipt"))
        receipt = document(no_links(bundle / receipt_path))
        require(
            isinstance(receipt, dict)
            and receipt.get("codec") in (MIXED_CODECS if mixed else ("none",))
            and type(receipt.get("logical_bytes")) is int
            and receipt["logical_bytes"] >= 0
            and type(receipt.get("artifact_bytes")) is int
            and receipt["artifact_bytes"] >= 0
            and type(receipt.get("member_count")) is int
            and receipt["member_count"] >= 0,
            "CROSS_LIMIT",
            "Invalid package for the selected corpus scenario",
        )
        codec = receipt["codec"]
        if receipt["logical_bytes"]:
            data_codecs.append(codec)
        suffix = (
            "/payload.tar"
            if codec == "none"
            else "/payload.7z"
            if codec in recovery.SEVEN_METHODS
            else "/payload.zip"
        )
        artifact, manifest = _path(receipt.get("artifact")), _path(receipt.get("manifest"))
        require(
            artifact.endswith(suffix) and manifest.endswith("/members.jsonl.gz"),
            "CROSS_MEMBER",
            "Unexpected corpus payload or inventory encoding",
        )
        artifact_path, manifest_path = no_links(bundle / artifact), no_links(bundle / manifest)
        size = artifact_path.stat().st_size
        require(size == receipt["artifact_bytes"], "CROSS_LENGTH", "Corpus payload size differs")
        if codec in recovery.SEVEN_METHODS:
            size = max(size, _mixed_seven_bytes(artifact_path, receipt))
        elif codec != "none":
            size = max(size, _mixed_zip_bytes(artifact_path, receipt))
        expanded += size
        members += receipt["member_count"]
        require(
            expanded <= MAX_CORPUS_BYTES and members <= MAX_MEMBERS,
            "CROSS_LIMIT",
            "Nested archive exceeds corpus restore budget",
        )
        try:
            with gzip.open(manifest_path, "rb") as stream:
                inventory = stream.read(MAX_MANIFEST_BYTES + 1)
        except (OSError, EOFError) as exc:
            raise Problem("CROSS_MANIFEST", "Invalid nested gzip inventory") from exc
        metadata_bytes += len(inventory)
        require(
            len(inventory) <= MAX_MANIFEST_BYTES
            and metadata_bytes <= 8 * MAX_MANIFEST_BYTES
            and len(inventory.splitlines()) <= MAX_MEMBERS,
            "CROSS_LIMIT",
            "Nested gzip inventory exceeds its expanded budget",
        )

    if mixed:
        require(
            sorted(set(data_codecs)) == list(MIXED_CODECS),
            "CROSS_MIXED",
            "Missing PAX, ZIP or 7z file payload",
        )
    return sorted(set(data_codecs))


def verify(inputs, output, *, allow_dirty=False, expected_hosts=HOSTS):
    provenance = source_record()
    require(
        allow_dirty or not provenance["source_dirty"],
        "CROSS_SOURCE",
        "Verification requires clean exact source",
    )
    require(
        isinstance(expected_hosts, (list, tuple))
        and 1 <= len(expected_hosts) <= len(HOSTS)
        and all(item in HOSTS for item in expected_hosts)
        and len(set(expected_hosts)) == len(expected_hosts),
        "CROSS_INPUT",
        "Invalid required native-host inventory",
    )
    output = no_links(Path(output), missing_ok=True)
    files = sorted(Path(inputs).rglob("cross-host-*.zip"))
    require(
        1 <= len(files) <= len(HOSTS), "CROSS_INPUT", "Choose one corpus per required native host"
    )
    require(not Path(output).exists(), "CROSS_OUTPUT", "Qualification report must be new")
    report = {
        "format": "ArchivistCrossHostQualification/2",
        **provenance,
        "state": "FAIL",
        "cells": [],
        "corpora": [],
        "cleanup_complete": False,
        "fixture_budget_bytes": MAX_CORPUS_BYTES,
        "hardware_qualified": False,
        "development_only": bool(allow_dirty),
        "expected_hosts": list(expected_hosts),
        "source_unchanged_during_run": False,
        "qualification_boundary": "Owned small logical archives and declared native metadata policies only. No physical hardware, arbitrary driver, hidden pool, ACL/ownership, or exact cross-host time/mode fidelity claim.",
    }
    try:
        with tempfile.TemporaryDirectory(prefix="archivist-cross-verify-") as td:
            area = Path(td).resolve()
            scratch = area / "scratch"
            scratch.mkdir()
            for ordinal, archive in enumerate(files):
                selected = area / ("corpus-" + str(ordinal))
                manifest = extract(archive, selected, provenance["source_commit"])
                require(
                    manifest["source_tree_sha"] == provenance["source_tree_sha"],
                    "CROSS_SOURCE",
                    "Corpus source tree differs from verification checkout",
                )
                require(
                    allow_dirty
                    or (
                        manifest.get("source_dirty") is False
                        and manifest.get("development_only") is False
                    ),
                    "CROSS_SOURCE",
                    "Corpus source was dirty",
                )
                report["corpora"].append(
                    {
                        "host": manifest["host"],
                        "sha256": hash_file(archive),
                        "bytes": archive.stat().st_size,
                        "source_refusals": manifest.get("source_refusals", []),
                        "development_only": manifest["development_only"],
                        "source_dirty": manifest["source_dirty"],
                        "source_commit": manifest["source_commit"],
                        "source_tree_sha": manifest["source_tree_sha"],
                    }
                )
                for entry in manifest["entries"]:
                    fixture, name = entry["fixture"], entry["name"]
                    bundle = selected.joinpath(*entry["archive"].split("/"))
                    profile = fixture["profile"]
                    native = profile in recovery.NATIVE_PROFILES
                    compatible = (profile == recovery.APPLE_PROFILE and host() == "darwin") or (
                        profile == recovery.WINDOWS_PROFILE and host() == "win32"
                    )
                    policies = ["portable", "discard", "native"] if native else ["native"]
                    for policy in policies:
                        destination = area / ("restore-" + str(len(report["cells"])))
                        discard = profile == recovery.XATTR_PROFILE and host() != "linux"
                        process, result, codecs = _restore(
                            bundle,
                            destination,
                            scratch,
                            policy=policy,
                            discard_xattrs=discard,
                            mixed=name == "mixed",
                        )
                        row = {
                            "source_host": manifest["host"],
                            "target_host": host(),
                            "scenario": name,
                            "data_codecs": codecs,
                            "profile": profile,
                            "policy": policy,
                            "state": "FAIL",
                            "returncode": process.returncode,
                        }
                        if native and policy == "native" and not compatible:
                            row.update(_native_refusal(process, destination, profile))
                        elif name == "case-collision" and process.returncode != 0:
                            require(
                                not destination.exists()
                                and (
                                    "collision" in process.stderr.lower()
                                    or "collide" in process.stderr.lower()
                                ),
                                "CROSS_REFUSAL",
                                "Case collision must give its explicit safe refusal",
                            )
                            row.update(
                                state="PASS", outcome="EXPLICIT_NAME_REFUSAL", output_created=False
                            )
                        else:
                            require(
                                process.returncode == 0 and result["state"] == "RESTORED_VERIFIED",
                                "CROSS_RESTORE",
                                "Independent cross-host restore failed",
                                stderr=process.stderr[-4096:],
                            )
                            if name in ("ordinary", "mixed"):
                                _check_mixed_tree(destination, fixture)
                                row["selection"] = _verify_selection(
                                    bundle,
                                    destination.with_name(destination.name + "-selection"),
                                    scratch,
                                    fixture,
                                    mixed=name == "mixed",
                                )
                            oracle_fixture = (
                                fixture if policy != "discard" else {**fixture, "metadata": {}}
                            )
                            oracle = verify_fixture(
                                destination,
                                oracle_fixture,
                                policy="portable" if native and policy == "portable" else "native",
                            )
                            if discard:
                                require(
                                    result["xattrs_discarded"] is True,
                                    "CROSS_LOSS",
                                    "Attribute loss was not explicit",
                                )
                            elif profile == recovery.XATTR_PROFILE:
                                attribute = fixture["xattr"]
                                target = destination / fixture["namespace"] / attribute["path"]
                                require(
                                    os.getxattr(target, attribute["name"])
                                    == bytes.fromhex(attribute["value_hex"]),
                                    "CROSS_XATTR",
                                    "POSIX attribute bytes differ",
                                )
                            if native:
                                require(
                                    result["native_metadata_representation"]
                                    == {
                                        "native": "NATIVE",
                                        "portable": "PORTABLE_EXPORT",
                                        "discard": "DISCARDED",
                                    }[policy],
                                    "CROSS_POLICY",
                                    "Native metadata policy was not reported",
                                )
                            row.update(
                                state="PASS",
                                outcome="RESTORED_VERIFIED",
                                oracle=oracle,
                                xattrs_discarded=bool(discard),
                                metadata_policy=result["native_metadata_representation"],
                                ordinary_metadata=_ordinary_metadata(destination, fixture),
                            )
                        report["cells"].append(row)
            require(
                {item["host"] for item in report["corpora"]} == set(expected_hosts)
                and len(report["corpora"]) == len(expected_hosts),
                "CROSS_INPUT",
                "Missing or duplicate native source corpus",
            )
        report["cleanup_complete"] = not area.exists()
        require(report["cleanup_complete"], "CROSS_CLEANUP", "Owned restore fixture remains")
        _source_unchanged(provenance)
        report["source_unchanged_during_run"] = True
        report["state"] = "PASS"
    except Exception as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)[:4096]}
        raise
    finally:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(canonical(report) + b"\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("create", "verify"))
    parser.add_argument("--output", required=True)
    parser.add_argument("--inputs")
    parser.add_argument(
        "--allow-dirty", action="store_true", help="Development only; cannot satisfy publication"
    )
    args = parser.parse_args()
    if args.mode == "create":
        result = create(args.output, allow_dirty=args.allow_dirty)
        with Path(args.output).with_suffix(".json").open("xb") as stream:
            stream.write(canonical(result) + b"\n")
    else:
        require(
            args.inputs is not None,
            "CROSS_INPUT",
            "Verification needs the exact-source corpus directory",
        )
        result = verify(args.inputs, args.output, allow_dirty=args.allow_dirty)
    print(json.dumps({"state": result["state"], "host": result["host"], "output": args.output}))


if __name__ == "__main__":
    main()
