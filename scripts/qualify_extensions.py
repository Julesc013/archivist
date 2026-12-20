#!/usr/bin/env python3
"""Qualify real Btrfs snapshots inside an already mounted disposable filesystem.

The runner prepares its own loopback image. This script never formats or mounts
a device and refuses non-Btrfs roots. Its only deletion targets are subvolumes
and directories created by this invocation. JSON records actual outcomes.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import (
    __version__,
    snapshot_ioctl,
    snapshots,
    source_media,
    source_media_native,
    workspace_access,
)
from archivist.compat import platform_description
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.store import Store
from archivist.tooling import run_tool
from archivist.util import Problem, no_links, now, require


def qualify_ioctl_abi(work):
    """Compile independent kernel-header facts before exercising deletion."""
    compiler = shutil.which("cc") or shutil.which("gcc")
    require(
        compiler is not None,
        "QUALIFICATION_ABI",
        "A C compiler is required for the native Btrfs ABI oracle",
    )
    source = work / "btrfs-abi.c"
    binary = work / "btrfs-abi"
    source.write_text(
        r"""
#include <stdio.h>
#include <stddef.h>
#include <sys/ioctl.h>
#include <linux/btrfs.h>
#define FIELD(key, expression) printf("\"" key "\":%llu,", (unsigned long long)(expression))
int main(void) {
    printf("{");
    FIELD("destroy", BTRFS_IOC_SNAP_DESTROY_V2);
    FIELD("sync", BTRFS_IOC_SYNC);
    FIELD("fs_info", BTRFS_IOC_FS_INFO);
    FIELD("subvolume_info", BTRFS_IOC_GET_SUBVOL_INFO);
    FIELD("subvolume_flags", BTRFS_IOC_SUBVOL_GETFLAGS);
    FIELD("vol_args_size", sizeof(struct btrfs_ioctl_vol_args_v2));
    FIELD("fs_info_size", sizeof(struct btrfs_ioctl_fs_info_args));
    FIELD("subvolume_info_size", sizeof(struct btrfs_ioctl_get_subvol_info_args));
    FIELD("subvolume_flags_size", sizeof(__u64));
    FIELD("flags_offset", offsetof(struct btrfs_ioctl_vol_args_v2, flags));
    FIELD("subvolume_id_offset", offsetof(struct btrfs_ioctl_vol_args_v2, subvolid));
    FIELD("fsid_offset", offsetof(struct btrfs_ioctl_fs_info_args, fsid));
    FIELD("snapshot_id_offset", offsetof(struct btrfs_ioctl_get_subvol_info_args, treeid));
    FIELD("snapshot_generation_offset", offsetof(struct btrfs_ioctl_get_subvol_info_args, generation));
    FIELD("snapshot_uuid_offset", offsetof(struct btrfs_ioctl_get_subvol_info_args, uuid));
    FIELD("snapshot_parent_uuid_offset", offsetof(struct btrfs_ioctl_get_subvol_info_args, parent_uuid));
    FIELD("spec_by_id", BTRFS_SUBVOL_SPEC_BY_ID);
    printf("\"read_only\":%llu}\n", (unsigned long long)BTRFS_SUBVOL_RDONLY);
    return 0;
}
""",
        encoding="ascii",
    )
    compiled = run_tool(
        [compiler, "-std=c11", "-Wall", "-Werror", str(source), "-o", str(binary)], timeout=30
    )
    require(
        compiled.returncode == 0,
        "QUALIFICATION_ABI",
        "Native ABI oracle did not compile",
        evidence=compiled.record(),
    )
    result = run_tool([str(binary)], timeout=10)
    require(
        result.returncode == 0,
        "QUALIFICATION_ABI",
        "Native ABI oracle failed",
        evidence=result.record(),
    )
    actual = json.loads(result.stdout)
    require(
        actual == snapshot_ioctl.ABI,
        "QUALIFICATION_ABI",
        "Python Btrfs ABI differs from native kernel headers",
        actual=actual,
        expected=snapshot_ioctl.ABI,
    )
    require(
        source_media_native.BTRFS_IOC_FS_INFO == actual["fs_info"]
        and source_media_native.BTRFS_FS_INFO_SIZE == actual["fs_info_size"],
        "QUALIFICATION_ABI",
        "Source-media observation differs from the independent native header oracle",
    )
    return {
        "actual": actual,
        "expected": snapshot_ioctl.ABI,
        "compiler": run_tool([compiler, "--version"], timeout=10, output_limit=16384).record(),
        "compile_evidence": compiled.record(),
        "oracle_evidence": result.record(),
    }


def qualify_source_media(source, workspace, filesystem):
    """Observe the owned fixture, then require refusal without creating output."""
    original = (source / "project" / "data.txt").read_bytes()
    proposed_control = source.parent / "must-not-create-control"
    result = {
        "format": "ArchivistSourceMediaNativeCheck/1",
        "state": "PASS",
        "observation": None,
        "same_volume_control_refusal": None,
        "snapshot_write_refusal": None,
        "source_payload_unchanged": False,
        "output_not_created": False,
        "physical_hardware_qualified": False,
    }
    try:
        observed = source_media_native.observe(source)
    except Problem as exc:
        require(
            exc.code == "SOURCE_MEDIA_UNKNOWN",
            "QUALIFICATION_SOURCE_MEDIA",
            "Unexpected native source-media inspection failure",
            error=exc.record(),
        )
        result.update(state="SKIP", reason=exc.record())
    else:
        require(
            observed["volume"] == "btrfs:" + filesystem["uuid"],
            "QUALIFICATION_SOURCE_MEDIA",
            "Source-media UUID disagrees with independent findmnt observation",
        )
        result["observation"] = observed
        policy = {
            **source_media.empty(),
            "revision": 1,
            "assignments": [{"root": str(source), "identity": observed}],
        }
        try:
            source_media.require_targets(
                [{"path": str(source.parent / "would-be-snapshot"), "role": "snapshot"}], policy
            )
        except Problem as exc:
            require(
                exc.code == "SOURCE_MEDIA_PROTECTED",
                "QUALIFICATION_SOURCE_MEDIA",
                "Protected snapshot metadata mutation did not refuse with the observed media identity",
                error=exc.record(),
            )
            result["snapshot_write_refusal"] = exc.code
        else:
            raise Problem(
                "QUALIFICATION_SOURCE_MEDIA", "Protected snapshot volume acquired write authority"
            )
    try:
        workspace_access.review(proposed_control, protected_sources=[str(source)])
    except Problem as exc:
        require(
            exc.code
            == ("SOURCE_MEDIA_PROTECTED" if result["state"] == "PASS" else "SOURCE_MEDIA_UNKNOWN"),
            "QUALIFICATION_SOURCE_MEDIA",
            "Unexpected same-volume control refusal",
            error=exc.record(),
        )
        result["same_volume_control_refusal"] = exc.code
    else:
        raise Problem(
            "QUALIFICATION_SOURCE_MEDIA", "Protected source accepted a writable control role"
        )
    result["source_payload_unchanged"] = (source / "project" / "data.txt").read_bytes() == original
    result["output_not_created"] = (
        not proposed_control.exists() and not (source.parent / "would-be-snapshot").exists()
    )
    require(
        result["source_payload_unchanged"] and result["output_not_created"],
        "QUALIFICATION_SOURCE_MEDIA",
        "Source-media review changed an owned fixture",
    )
    return result


def qualify(mount):
    mount = no_links(Path(mount))
    tools = snapshots._tools()
    filesystem = snapshots._filesystem(mount, tools)
    require(
        not filesystem["read_only"],
        "QUALIFICATION_ROOT",
        "Disposable Btrfs fixture must be writable",
    )
    run_root = Path(tempfile.mkdtemp(prefix="archivist-btrfs-", dir=str(mount)))
    source = run_root / "source"
    frozen = run_root / "frozen"
    report = {
        "format": "ArchivistBtrfsQualification/1",
        "created_utc": now(),
        "product_version": __version__,
        "source_commit": os.environ.get("GITHUB_SHA"),
        "python": sys.version,
        "platform": platform_description(),
        "filesystem": filesystem,
        "btrfs_version": run_tool([tools["btrfs"], "--version"]).record(),
        "physical_tape_qualified": False,
        "checks": [],
        "success": False,
        "state": "FAIL",
    }

    def passed(name, **details):
        report["checks"].append({"name": name, "status": "PASS", **details})

    def command(args):
        result = run_tool([tools["btrfs"], *args], timeout=60, env={"LC_ALL": "C"})
        require(
            result.returncode == 0,
            "QUALIFICATION_COMMAND",
            "Native fixture operation failed",
            evidence=result.record(),
        )
        return result

    try:
        with tempfile.TemporaryDirectory(prefix="archivist-btrfs-evidence-") as temporary:
            work = Path(temporary)
            passed("btrfs-ioctl-abi-matches-native-headers", **qualify_ioctl_abi(work))
            workspace = work / "workspace"
            app = Application(
                workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
            )
            command(["subvolume", "create", "--", str(source)])
            original = b"the frozen version\n" * 128
            (source / "project").mkdir()
            (source / "empty").mkdir()
            (source / "project" / "data.txt").write_bytes(original)
            report["source_media_protection"] = qualify_source_media(source, workspace, filesystem)
            passed(
                "source-media-same-volume-control-refused-before-write",
                **report["source_media_protection"],
            )
            args = {"source": str(source), "output": str(frozen)}
            review = app.call("preflight_snapshot_create", args)
            record = app.call("snapshot_create", {**args, "approval": review["approval"]})
            passed("native-readonly-snapshot-created", snapshot=record)
            snapshot_root = Path(record["path"])
            try:
                (snapshot_root / "must-not-exist").write_bytes(b"refuse")
            except OSError as exc:
                require(
                    exc.errno in (errno.EROFS, errno.EACCES),
                    "QUALIFICATION_READONLY",
                    "Unexpected write rejection",
                    errno=exc.errno,
                )
            else:
                raise Problem(
                    "QUALIFICATION_READONLY", "Native snapshot unexpectedly accepted a write"
                )
            passed("kernel-refuses-snapshot-write")
            (source / "project" / "data.txt").write_bytes(b"live source changed")
            (source / "later.txt").write_bytes(b"absent from frozen view")
            require(
                (snapshot_root / "project" / "data.txt").read_bytes() == original
                and not (snapshot_root / "later.txt").exists(),
                "QUALIFICATION_CONSISTENCY",
                "Snapshot did not retain the frozen bytes",
            )
            passed("source-mutation-does-not-change-snapshot")
            repeat = app.call("preflight_snapshot_create", args)
            reused = app.call("snapshot_create", {**args, "approval": repeat["approval"]})
            require(
                reused["id"] == record["id"] and reused["reused"],
                "QUALIFICATION_REUSE",
                "Reuse changed snapshot identity",
            )
            passed("owned-snapshot-reuse-keeps-original-time")
            scan = approved_call(
                app,
                "scan",
                {
                    "filesystem_snapshot_id": record["id"],
                    "backend": "filesystem",
                    "hash_files": True,
                },
            )
            plan = approved_call(
                app,
                "plan",
                {
                    "snapshots": [scan["snapshot_id"]],
                    "policy": {
                        "minimum": 0,
                        "target": 1048576,
                        "maximum": 2097152,
                        "codec": "gzip",
                    },
                },
            )
            build_args = {"plan_id": plan["id"], "output": str(work / "archive")}
            build_review = app.call("preflight_build", build_args)
            built = app.call("build", {**build_args, "approval": build_review["approval"]})
            with Store(
                work / "workspace",
                workspace_approval=Application.review_workspace(work / "workspace")["approval"],
            ) as store:
                provenance = json.loads(store.need("snapshots", scan["snapshot_id"])["provenance"])
            require(
                provenance.get("filesystem_snapshot", {}).get("snapshot_identity")
                == record["snapshot_identity"],
                "QUALIFICATION_PROVENANCE",
                "Scan did not bind native snapshot identity",
            )
            passed(
                "scan-plan-build-binds-snapshot-provenance",
                scan_id=scan["snapshot_id"],
                plan_id=plan["id"],
            )
            command(["property", "set", "-ts", str(snapshot_root), "ro", "false"])
            try:
                with Store(
                    work / "workspace",
                    workspace_approval=Application.review_workspace(work / "workspace")["approval"],
                ) as store:
                    try:
                        snapshots.inspect(store, record["id"])
                    except Problem as exc:
                        require(
                            exc.code == "SNAPSHOT_CHANGED",
                            "QUALIFICATION_GUARD",
                            "Wrong reason for changed snapshot refusal",
                        )
                    else:
                        raise Problem("QUALIFICATION_GUARD", "Writable snapshot was accepted")
                passed("changed-readonly-property-refused")
            finally:
                command(["property", "set", "-ts", str(snapshot_root), "ro", "true"])
            # A second disposable fixture proves that UUID and a restored ro
            # flag alone cannot authorize a modified snapshot as unchanged.
            changed_container = run_root / "changed-snapshot"
            changed_args = {"source": str(source), "output": str(changed_container)}
            changed_review = app.call("preflight_snapshot_create", changed_args)
            changed = app.call(
                "snapshot_create", {**changed_args, "approval": changed_review["approval"]}
            )
            changed_root = Path(changed["path"])
            try:
                command(["property", "set", "-ts", str(changed_root), "ro", "false"])
                with (changed_root / "injected-change").open("wb") as stream:
                    stream.write(b"changed after the recorded frozen observation")
                    stream.flush()
                    os.fsync(stream.fileno())
                command(["property", "set", "-ts", str(changed_root), "ro", "true"])
                current = snapshots._subvolume(changed_root, tools)
                require(
                    current["uuid"] == changed["snapshot_identity"]["uuid"]
                    and current["read_only"]
                    and current["generation"] != changed["snapshot_identity"]["generation"],
                    "QUALIFICATION_GENERATION",
                    "Native changed snapshot did not expose a changed generation",
                )
                with Store(
                    work / "workspace",
                    workspace_approval=Application.review_workspace(work / "workspace")["approval"],
                ) as store:
                    try:
                        snapshots.inspect(store, changed["id"])
                    except Problem as exc:
                        require(
                            exc.code == "SNAPSHOT_CHANGED",
                            "QUALIFICATION_GUARD",
                            "Wrong reason for changed generation refusal",
                        )
                    else:
                        raise Problem("QUALIFICATION_GUARD", "Modified snapshot was re-adopted")
                passed(
                    "changed-then-refrozen-generation-refused",
                    original_generation=changed["snapshot_identity"]["generation"],
                    changed_generation=current["generation"],
                )
            finally:
                # Production cleanup intentionally refuses changed identity.
                # Teardown here targets only this script's disposable fixture,
                # after a fresh UUID check, and never repairs its stored evidence.
                current = snapshots._subvolume(changed_root, tools)
                require(
                    current["uuid"] == changed["snapshot_identity"]["uuid"],
                    "QUALIFICATION_CLEANUP",
                    "Changed fixture identity no longer belongs to this run",
                )
                snapshot_ioctl.remove({**changed, "snapshot_identity": current})
                (changed_container / snapshots.MARKER).unlink()
                changed_container.rmdir()
            command(["subvolume", "create", "--", str(source / "nested")])
            try:
                try:
                    app.call(
                        "preflight_snapshot_create",
                        {"source": str(source), "output": str(run_root / "nested-refused")},
                    )
                except Problem as exc:
                    require(
                        exc.code == "SNAPSHOT_NESTED",
                        "QUALIFICATION_GUARD",
                        "Wrong reason for nested snapshot refusal",
                    )
                else:
                    raise Problem("QUALIFICATION_GUARD", "Nested subvolume was silently omitted")
                passed("nested-subvolume-refused-before-creation")
            finally:
                command(["subvolume", "delete", "--", str(source / "nested")])
            unowned = frozen / "foreign-file"
            unowned.write_bytes(b"must remain")
            try:
                try:
                    app.call("preflight_snapshot_remove", {"snapshot_id": record["id"]})
                except Problem as exc:
                    require(
                        exc.code == "SNAPSHOT_CONTAINER_CHANGED",
                        "QUALIFICATION_GUARD",
                        "Wrong reason for foreign-file refusal",
                    )
                else:
                    raise Problem("QUALIFICATION_GUARD", "Cleanup accepted foreign files")
                require(
                    unowned.read_bytes() == b"must remain",
                    "QUALIFICATION_GUARD",
                    "Foreign file changed",
                )
                passed("cleanup-refuses-foreign-container-files")
            finally:
                unowned.unlink()
            remove_args = {"snapshot_id": record["id"]}
            remove_review = app.call("preflight_snapshot_remove", remove_args)
            app.call("snapshot_remove", {**remove_args, "approval": remove_review["approval"]})
            require(
                not frozen.exists()
                and (source / "project" / "data.txt").read_bytes() == b"live source changed",
                "QUALIFICATION_CLEANUP",
                "Snapshot cleanup changed its source",
            )
            passed("owned-snapshot-removed-source-preserved")
            command(["subvolume", "delete", "--", str(source)])
            shutil.rmtree(work / "workspace")
            archive = Path(built["path"])
            restored = work / "restored"
            scratch = work / "recovery-scratch"
            scratch.mkdir()
            native = run_tool(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(archive / "RESTORE.py"),
                    str(archive),
                    "--to",
                    str(restored),
                    "--yes",
                    "--scratch",
                    str(scratch),
                ],
                timeout=120,
            )
            require(
                native.returncode == 0,
                "QUALIFICATION_RESTORE",
                "Independent reader failed",
                evidence=native.record(),
            )
            matches = list(restored.glob("*/project/data.txt"))
            require(
                len(matches) == 1 and matches[0].read_bytes() == original,
                "QUALIFICATION_RESTORE",
                "Independent restore did not recover frozen bytes",
            )
            passed(
                "cleanroom-restore-after-source-snapshot-workspace-removal",
                sha256=hashlib.sha256(original).hexdigest(),
                evidence=native.record(),
            )
        run_root.rmdir()
        report["success"] = True
        report["state"] = "PASS"
        report["cleanup_complete"] = True
    except BaseException as exc:
        report["error"] = (
            exc.record()
            if isinstance(exc, Problem)
            else {"type": type(exc).__name__, "message": str(exc)}
        )
        report["retained_fixture"] = str(run_root)
        report["cleanup_complete"] = False
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--btrfs-root", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        report = qualify(args.btrfs_root)
    except BaseException as exc:
        report = {
            "format": "ArchivistBtrfsQualification/1",
            "created_utc": now(),
            "product_version": __version__,
            "source_commit": os.environ.get("GITHUB_SHA"),
            "success": False,
            "state": "FAIL",
            "cleanup_complete": False,
            "error": exc.record()
            if isinstance(exc, Problem)
            else {"type": type(exc).__name__, "message": str(exc)},
        }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "success": report["success"],
                "checks": len(report.get("checks", [])),
                "report": str(output),
            }
        )
    )
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
