#!/usr/bin/env python3
"""Native metadata exercises for already-owned Apple/Windows filesystem images.

The caller provisions, identifies and tears down its image. This helper formats
nothing and accepts no device argument. Native API failures in a required cell
are failures, never transformed into empty inventories or successful skips.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from archivist import recovery, storage_capabilities
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.util import hash_file, json_read, no_links, require
from scripts.qualify_filesystems import command, copy_with_interruption, passed


def _xattr(path, name, value=None):
    """The OS command is an oracle independent of the application's ctypes ABI."""
    args = ["/usr/bin/xattr", "-px" if value is None else "-wx", name]
    if value is not None:
        args.append(value.hex())
    result = command([*args, str(path)], timeout=30)
    return bytes.fromhex(result.stdout) if value is None else None


def _hash_record(body):
    return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def _write_fixture(root, profile):
    root.mkdir(mode=0o700)
    (root / "folder").mkdir()
    contents = {
        "document.bin": b"ordinary data\0" * 8192,
        "empty": b"",
        "folder/child.txt": "Caf\u00e9 \u65e5\u672c\u8a9e\n".encode(),
    }
    for relative, body in contents.items():
        root.joinpath(*relative.split("/")).write_bytes(body)
    fixture = {
        "profile": profile,
        "files": {name: _hash_record(body) for name, body in contents.items()},
        "directories": ["", "folder"],
        "metadata": {},
    }
    if profile == recovery.APPLE_PROFILE:
        bodies = {"document.bin": {"com.apple.ResourceFork": b"resource fork\0" * 90000}}
        attributes = {
            "document.bin": {"com.apple.FinderInfo": b"TEXTttxt" + b"\0" * 24},
            "": {"user.archivist-native-test": b"root directory metadata"},
            "folder": {"user.archivist-native-test": b"child directory metadata"},
        }
    else:
        bodies = {
            "document.bin": {
                "details": b"ADS payload\0" * 110000,
                "empty": b"",
                "$DATA": b"literal reserved-looking stream name",
                "\u65e5\u672c\u8a9e": b"Unicode stream name",
            },
            "folder": {"directory": b"directory stream\0" * 100},
            "": {"root-directory": b"root ADS"},
        }
        attributes = {}
    for relative in sorted(set(bodies) | set(attributes)):
        owner = root.joinpath(*relative.split("/")) if relative else root
        selected = attributes.get(relative, {})
        for name, value in selected.items():
            _xattr(owner, name, value)
        streams = {}
        for name, body in bodies.get(relative, {}).items():
            target = (
                str(owner) + "/..namedfork/rsrc"
                if profile == recovery.APPLE_PROFILE
                else str(owner) + ":" + name + ":$DATA"
            )
            with open(target, "wb") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            streams[name] = _hash_record(body)
        fixture["metadata"][relative] = {
            "attributes": {
                name: base64.b64encode(value).decode("ascii") for name, value in selected.items()
            },
            "streams": streams,
        }
    return fixture


def verify_fixture(output, fixture, *, policy):
    """Use saved hashes and direct native paths/OS xattr oracle, not restore code."""
    require(policy in ("native", "portable"), "FIXTURE_POLICY", "Unexpected fixture policy")
    namespace = fixture["namespace"]
    base = no_links(output / namespace)
    for directory in fixture["directories"]:
        target = base.joinpath(*directory.split("/")) if directory else base
        require(
            target.is_dir(), "FIXTURE_DIRECTORY", "Restored metadata fixture directory is missing"
        )
    for relative, expected in fixture["files"].items():
        target = no_links(base.joinpath(*relative.split("/")))
        require(
            target.stat().st_size == expected["bytes"] and hash_file(target) == expected["sha256"],
            "FIXTURE_BYTES",
            "Ordinary metadata-fixture bytes differ",
            path=relative,
        )
    stream_count = attribute_count = 0
    for relative, expected in fixture["metadata"].items():
        target = base.joinpath(*relative.split("/")) if relative else base
        member = namespace + ("/" + relative if relative else "")
        if policy == "portable":
            key = hashlib.sha256(member.encode("utf-8")).hexdigest()
            folder = no_links(output / ".archivist-native-metadata" / key)
            mapping = json_read(folder / "metadata.json")
            require(
                mapping.get("format") == "ArchivistNativeMetadataExport/1"
                and mapping.get("member") == member
                and mapping.get("profile") == fixture["profile"]
                and mapping.get("attributes") == expected["attributes"],
                "FIXTURE_EXPORT",
                "Portable metadata mapping differs from native source fixture",
            )
            streams = {entry["name"]: entry for entry in mapping["streams"]}
            require(
                set(streams) == set(expected["streams"]),
                "FIXTURE_EXPORT",
                "Portable native stream inventory differs",
            )
        else:
            require(
                (sys.platform == "darwin" and fixture["profile"] == recovery.APPLE_PROFILE)
                or (sys.platform == "win32" and fixture["profile"] == recovery.WINDOWS_PROFILE),
                "FIXTURE_PLATFORM",
                "Native oracle needs its actual host APIs",
            )
            for name, encoded in expected["attributes"].items():
                require(
                    _xattr(target, name) == base64.b64decode(encoded),
                    "FIXTURE_ATTRIBUTE",
                    "Native attribute oracle differs",
                    member=member,
                    attribute=name,
                )
        for name, record in expected["streams"].items():
            if policy == "portable":
                entry = streams[name]
                require(
                    entry["file"] == "stream-%04d.bin" % sorted(streams).index(name),
                    "FIXTURE_EXPORT",
                    "Portable stream does not have its safe ordered filename",
                )
                stream_path = no_links(folder / entry["file"])
            else:
                stream_path = Path(
                    str(target) + "/..namedfork/rsrc"
                    if fixture["profile"] == recovery.APPLE_PROFILE
                    else str(target) + ":" + name + ":$DATA"
                )
            require(
                stream_path.stat().st_size == record["bytes"]
                and hash_file(stream_path) == record["sha256"],
                "FIXTURE_STREAM",
                "Native stream oracle differs",
                member=member,
                stream=name,
            )
            stream_count += 1
        attribute_count += len(expected["attributes"])
    return {
        "ordinary_files": len(fixture["files"]),
        "directories": len(fixture["directories"]),
        "native_streams": stream_count,
        "selected_attributes": attribute_count,
        "policy": policy,
    }


def _helper_restore(bundle, destination, fixture, policy, *, scratch):
    Path(scratch).mkdir(exist_ok=True)
    process = command(
        [
            sys.executable,
            "-I",
            "-S",
            str(bundle / "RESTORE.py"),
            str(bundle),
            "--to",
            str(destination),
            "--native-metadata",
            policy,
            "--yes",
            "--scratch",
            str(scratch),
        ],
        timeout=120,
    )
    result = json.loads(process.stdout)
    require(
        result["state"] == "RESTORED_VERIFIED",
        "FIXTURE_RESTORE",
        "Standalone native metadata restore did not verify",
    )
    return {
        "command": process.record(),
        "result": result,
        "oracle": verify_fixture(destination, fixture, policy=policy),
    }


def exercise_metadata(mounted, work, row, *, native_supported):
    """Call before the owning image's read-only remount; preserve its evidence."""
    require(
        sys.platform in ("darwin", "win32"),
        "FIXTURE_PLATFORM",
        "Native metadata qualification requires actual macOS or Windows",
    )
    mounted, work = no_links(Path(mounted)), no_links(Path(work))
    area = work / "native-metadata"
    area.mkdir()
    profile = recovery.APPLE_PROFILE if sys.platform == "darwin" else recovery.WINDOWS_PROFILE
    policy = "native" if native_supported else "portable"
    source = mounted / "metadata-source" if native_supported else area / "host-source"
    evidence = {"state": "FAIL", "profile": profile, "destination_policy": policy, "checks": []}
    row["native_metadata"] = evidence
    evidence["destination_inspection"] = storage_capabilities.inspect_path(mounted, "restore")
    if native_supported:
        recovery.native_policy_check(
            "native",
            (profile,),
            output=True,
            filesystem=evidence["destination_inspection"]["filesystem"],
        )
    fixture = _write_fixture(source, profile)
    evidence["source_inspection"] = storage_capabilities.inspect_path(source, "source")
    workspace = area / "workspace"
    app = Application(
        workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
    )
    snapshot = approved_call(
        app,
        "scan",
        {
            "root": str(source),
            "label": "Native metadata",
            "backend": "filesystem",
            "hash_files": True,
        },
    )
    require(
        snapshot["counts"]["eligible_files"] == len(fixture["files"])
        and snapshot["counts"]["errors"] == 0,
        "FIXTURE_SCAN",
        "Native metadata source scan differs",
    )
    plan = approved_call(
        app,
        "plan",
        {
            "snapshots": [snapshot["snapshot_id"]],
            "policy": {"minimum": 0, "target": 2_000_000, "maximum": 4_000_000, "codec": "gzip"},
        },
    )
    bundle = mounted / "metadata-staging"
    args = {"plan_id": plan["id"], "output": str(bundle), "preservation": profile}
    review = app.call("preflight_build", args)
    built = app.call("build", {**args, "approval": review["approval"]})
    require(built["state"] == "COMPLETE", "FIXTURE_BUILD", "Native metadata build is incomplete")
    index = json_read(bundle / "ARCHIVE.json")
    fixture["namespace"] = index["sources"][0]["namespace"]
    evidence["fixture"] = fixture
    passed(
        evidence,
        "native-source-capture",
        source_on_test_image=native_supported,
        packages=len(index["packages"]),
        review_native_bytes=review["extended_metadata_review"]["native_stream_bytes"],
    )
    destination_args = {
        "path": str(mounted / "metadata-replicas"),
        "label": "Native metadata image replica",
    }
    destination_review = app.call("preflight_destination", destination_args)
    destination = app.call(
        "destination", {**destination_args, "approval": destination_review["approval"]}
    )
    replica = copy_with_interruption(app, bundle, destination, evidence)
    evidence["replica_relative"] = replica.relative_to(mounted).as_posix()
    evidence["sealed_helper_sha256"] = hash_file(replica / "RESTORE.py")
    for collection in (False, True):
        output = mounted / ("metadata-collection-output" if collection else "metadata-output")
        args = {
            "bundles" if collection else "bundle": [str(replica)] if collection else str(replica),
            "output": str(output),
            "native_metadata": policy,
        }
        operation = "collection_restore" if collection else "restore"
        reviewed = app.call("preflight_" + operation, args)
        result = app.call(operation, {**args, "approval": reviewed["approval"]})
        require(
            result["state"] == "RESTORED_VERIFIED",
            "FIXTURE_RESTORE",
            "Native metadata output did not verify",
        )
        passed(
            evidence,
            operation,
            oracle=verify_fixture(output, fixture, policy=policy),
            native_metadata_representation=result["native_metadata_representation"],
            storage_check=result["storage_check"],
        )
    shutil.rmtree(source)
    shutil.rmtree(workspace)
    shutil.rmtree(bundle)
    evidence["source_paths_removed"] = not source.exists()
    evidence["workspace_removed"] = not workspace.exists()
    require(
        evidence["source_paths_removed"] and evidence["workspace_removed"],
        "FIXTURE_CLEANROOM",
        "Native metadata original evidence paths remain available",
    )
    independent = _helper_restore(
        replica,
        mounted / "metadata-independent-output",
        fixture,
        policy,
        scratch=area / "recovery-scratch",
    )
    passed(
        evidence,
        "native-metadata-independent-helper",
        **independent,
        isolated_python=True,
        original_sources=False,
        original_workspace=False,
    )
    evidence["state"] = "PASS"
    return evidence


def verify_readonly_metadata(mounted, work, row):
    """Call after read-only remount to prove the on-image native closure survives."""
    evidence = row["native_metadata"]
    evidence["readonly_source_inspection"] = storage_capabilities.inspect_path(
        mounted, "archive_source"
    )
    require(
        evidence["readonly_source_inspection"]["read_only"] is True,
        "FIXTURE_READONLY",
        "Native metadata archive source was not observed as read-only",
    )
    replica = no_links(Path(mounted).joinpath(*evidence["replica_relative"].split("/")))
    require(
        hash_file(replica / "RESTORE.py") == evidence["sealed_helper_sha256"],
        "FIXTURE_HELPER",
        "Sealed native recovery helper changed across remount",
    )
    # The host target deliberately uses the native representation even when the
    # image was FAT/exFAT and required portable output before its remount.
    independent = _helper_restore(
        replica,
        Path(work) / "native-metadata" / "after-remount-native",
        evidence["fixture"],
        "native",
        scratch=Path(work) / "native-metadata" / "recovery-scratch",
    )
    passed(evidence, "read-only-remount-native-helper", **independent, isolated_python=True)
