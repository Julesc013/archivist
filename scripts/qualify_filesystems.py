#!/usr/bin/env python3
"""Qualify real mounted filesystems in bounded, owned regular-file images.

The only format targets are new 512 MiB regular files made by this invocation.
No device path is accepted. Run as an ordinary Linux user with passwordless sudo
for mounting/unmounting these images; all Archivist operations run unprivileged.
Results describe kernel/filesystem/software behavior, never physical hardware.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, recovery, storage_capabilities
from archivist.compat import platform_description
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.progress import Progress
from archivist.store import Store
from archivist.tooling import run_tool
from archivist.util import Problem, hash_file, no_links, now, require


IMAGE_BYTES = 512 * 1024 * 1024
FORMATS = ("fat32", "exfat", "ntfs", "ext4", "xfs", "btrfs")
ADDITIONAL_FORMATS = ("ext2", "ext3", "f2fs", "jfs", "hfs")
SOURCE_ONLY_FORMATS = frozenset(("hfs",))
FORMATTERS = {
    "fat32": ("mkfs.fat", ["-F", "32", "-n", "APFSFAT"]),
    "exfat": ("mkfs.exfat", ["-L", "APFSEX"]),
    "ntfs": ("mkfs.ntfs", ["-F", "-Q", "-L", "APFSNT"]),
    "ext4": ("mkfs.ext4", ["-F", "-q", "-L", "APFSE4"]),
    "xfs": ("mkfs.xfs", ["-f", "-L", "APFSX"]),
    "btrfs": ("mkfs.btrfs", ["-f", "-L", "APFSB"]),
    "ext2": ("mkfs.ext2", ["-F", "-q", "-L", "APFSE2"]),
    "ext3": ("mkfs.ext3", ["-F", "-q", "-L", "APFSE3"]),
    "f2fs": ("mkfs.f2fs", ["-f", "-t", "0", "-l", "APFSF2"]),
    "jfs": ("mkfs.jfs", ["-q", "-L", "APFSJ"]),
    "hfs": ("hformat", ["-l", "ARCHIVIST"]),
}
PACKAGES = {
    "fat32": "dosfstools",
    "exfat": "exfatprogs",
    "ntfs": "ntfs-3g",
    "ext4": "e2fsprogs",
    "xfs": "xfsprogs",
    "btrfs": "btrfs-progs",
    "ext2": "e2fsprogs",
    "ext3": "e2fsprogs",
    "f2fs": "f2fs-tools",
    "jfs": "jfsutils",
    "hfs": "hfsutils",
}


def passed(record, name, **detail):
    record.setdefault("checks", []).append({"name": name, "status": "PASS", **detail})


def command(arguments, *, timeout=60, allow_failure=False):
    result = run_tool(arguments, timeout=timeout, output_limit=65536, env={"LC_ALL": "C"})
    if not allow_failure:
        require(
            result.returncode == 0,
            "FILESYSTEM_FIXTURE_COMMAND",
            "Owned filesystem fixture command failed",
            evidence=result.record(),
        )
    return result


def elevated(arguments, **options):
    return command(["sudo", "-n", "--", *arguments], **options)


def mounted_at(path):
    # Read mount metadata without walking a potentially stuck mounted tree.
    path = str(path)
    consumed = 0
    with open("/proc/self/mountinfo", "r", encoding="utf-8", errors="surrogateescape") as stream:
        for line in stream:
            consumed += len(line)
            require(consumed <= 8 * 1024 * 1024, "FIXTURE_MOUNTS", "Mount list is oversized")
            fields = line.split()
            if len(fields) >= 5 and recovery._mount_escape(fields[4]) == path:
                return True
    return False


def image_identity(path):
    value = path.lstat()
    require(
        stat.S_ISREG(value.st_mode)
        and value.st_nlink == 1
        and value.st_uid == os.getuid()
        and value.st_size == IMAGE_BYTES,
        "FIXTURE_IMAGE",
        "Format/mount target must be this user's owned bounded regular-file image",
    )
    return value.st_dev, value.st_ino


@contextlib.contextmanager
def formatter_state(name, record):
    """The legacy formatter needs one owned state file; never reuse user state.

    hfsutils has no option to choose its state path. Refuse an existing entry,
    create exclusively, and remove only the same owned inode. The process HOME
    is unchanged; only the legacy tool's temporary state is created there.
    """
    if name != "hfs":
        yield
        return
    state = no_links(Path.home()) / ".hcwd"
    descriptor = os.open(str(state), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        observed = os.fstat(stream.fileno())
        identity = observed.st_dev, observed.st_ino
    record["formatter_state"] = {"created_exclusively": True, "cleanup_complete": False}
    primary = None
    try:
        yield
    except BaseException as exc:
        primary = exc
        raise
    finally:
        try:
            observed = state.lstat()
            require(
                stat.S_ISREG(observed.st_mode)
                and observed.st_nlink == 1
                and observed.st_uid == os.getuid()
                and (observed.st_dev, observed.st_ino) == identity,
                "FIXTURE_FORMATTER_STATE",
                "Legacy formatter state changed identity; retaining it instead of deleting",
            )
            state.unlink()
            record["formatter_state"]["cleanup_complete"] = True
        except Exception as cleanup:
            record["formatter_state"]["cleanup_error"] = str(cleanup)
            if primary is None:
                raise
            if isinstance(primary, Problem):
                primary.detail["formatter_state_cleanup_error"] = str(cleanup)


def observe_image_format(image, name, record):
    result = command(["blkid", "-p", "-o", "export", str(image)], timeout=10)
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    expected = {"fat32": "vfat"}.get(name, name)
    require(
        fields.get("TYPE") == expected,
        "FIXTURE_FORMAT",
        "Owned image format differs from the requested on-disk format",
        expected=expected,
        observed=fields.get("TYPE"),
    )
    record["on_disk_format"] = fields["TYPE"]
    record["format_observation"] = result.record()


def make_image(base, name, record):
    image = base / (name + ".image")
    descriptor = os.open(str(image), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w+b") as stream:
        stream.truncate(IMAGE_BYTES)
    identity = image_identity(image)
    tool_name, arguments = FORMATTERS[name]
    tool = shutil.which(tool_name)
    require(tool is not None, "FIXTURE_TOOL", "Missing filesystem formatter", tool=tool_name)
    with formatter_state(name, record):
        result = command([tool, *arguments, str(image)], timeout=120)
    require(
        image_identity(image) == identity, "FIXTURE_IMAGE", "Image identity changed during format"
    )
    observe_image_format(image, name, record)
    record["tool_provenance"] = {
        "path": tool,
        "sha256": hash_file(Path(tool)),
        "format_command": result.record(),
        "package": command(
            ["dpkg-query", "-S", str(Path(tool).resolve())], allow_failure=True
        ).record(),
        "package_version": command(["dpkg-query", "-W", PACKAGES[name]]).record(),
    }
    record["image_bytes"] = IMAGE_BYTES
    return image, identity


def mount_type(name, report):
    if name == "ext3":
        # ext3 is an on-disk format handled by the current ext4 kernel driver.
        return "ext4"
    if name == "ext2":
        with open("/proc/filesystems", "r", encoding="ascii") as stream:
            return "ext2" if "ext2" in stream.read(65536).split() else "ext4"
    if name != "ntfs":
        return "vfat" if name == "fat32" else name
    # Prefer the kernel driver when this runner provides it. A fallback is named
    # explicitly in evidence; fuseblk is not relabelled as observed NTFS3.
    with open("/proc/filesystems", "r", encoding="ascii") as stream:
        available = stream.read(65536)
    if "ntfs3" not in available:
        loaded = elevated(["modprobe", "ntfs3"], allow_failure=True)
        report["ntfs_driver_load"] = loaded.record()
        with open("/proc/filesystems", "r", encoding="ascii") as stream:
            available = stream.read(65536)
    if "ntfs3" in available:
        return "ntfs3"
    require(shutil.which("mount.ntfs-3g") is not None, "FIXTURE_TOOL", "No NTFS mount driver")
    return "ntfs-3g"


def mount_image(image, identity, target, driver, record, *, readonly=False):
    require(image_identity(image) == identity, "FIXTURE_IMAGE", "Owned mount image changed")
    target.mkdir()
    options = ["loop", "ro" if readonly else "rw", "nosuid", "nodev"]
    synthetic_permissions = driver in ("vfat", "exfat", "ntfs3", "ntfs-3g", "hfs")
    if synthetic_permissions:
        options.extend(["uid=" + str(os.getuid()), "gid=" + str(os.getgid()), "umask=0077"])
    if driver == "vfat":
        options.append("utf8=1")
    if driver == "jfs":
        options.append("iocharset=utf8")
    result = elevated(["mount", "-t", driver, "-o", ",".join(options), str(image), str(target)])
    require(mounted_at(target), "FIXTURE_MOUNT", "Owned image did not appear in mount namespace")
    if not readonly and not synthetic_permissions:
        elevated(["chown", str(os.getuid()) + ":" + str(os.getgid()), str(target)])
    record["readonly_mount_command" if readonly else "mount_command"] = result.record()


def write_source(root, name):
    root.mkdir()
    project = "Project" if name == "hfs" else "Project α"
    (root / project).mkdir()
    (root / "Empty").mkdir()
    contents = {
        project + "/notes.txt": (name + "\nCafé 日本語\n").encode("utf-8"),
        "binary.bin": hashlib.sha256(name.encode()).digest() * (1024 * 40),
        "zero": b"",
    }
    for relative, payload in contents.items():
        path = root.joinpath(*relative.split("/"))
        path.write_bytes(payload)
        os.utime(path, (1700000000, 1700000000))
    return {relative: hashlib.sha256(payload).hexdigest() for relative, payload in contents.items()}


def build(app, snapshots, output, codec):
    plan = approved_call(
        app,
        "plan",
        {
            "snapshots": snapshots,
            "label": "Native mixed filesystem " + codec,
            "policy": {"minimum": 0, "target": 2_000_000, "maximum": 4_000_000, "codec": codec},
        },
    )
    args = {"plan_id": plan["id"], "output": str(output)}
    review = app.call("preflight_build", args)
    try:
        result = app.call("build", {**args, "approval": review["approval"]})
    except Problem as exc:
        # Preserve both sets of field digests for native filesystem reports.
        # Never log the approval itself or automatically approve a second try.
        prior = review.get("approval_components")
        current = exc.detail.get("current_approval_components")
        if exc.code == "APPROVAL" and isinstance(prior, dict) and isinstance(current, dict):
            exc.detail["reviewed_approval_components"] = prior
            exc.detail["changed_approval_components"] = sorted(
                key
                for key in prior.keys() | current.keys()
                if key not in prior or key not in current or prior[key] != current[key]
            )
        raise
    require(result["state"] == "COMPLETE", "FIXTURE_BUILD", "Native build is incomplete")
    with recovery.scratch_scope(app.workspace):
        require(
            recovery.run(output)["state"] == "CONTENTS_VERIFIED",
            "FIXTURE_VERIFY",
            "Build failed independent readback",
        )
    return plan, result


class CancelCopy(Progress):
    def advance(self, amount, path=""):
        super().advance(amount, path)
        if self.name == "Copy archive object" and self.done >= 1024 * 1024:
            self.cancelled.set()


def copy_with_interruption(app, bundle, destination, record):
    args = {"bundle": str(bundle), "destination": destination["id"]}
    review = app.call("preflight_copy", args)
    cancelled = CancelCopy()
    try:
        app.call("copy", {**args, "approval": review["approval"]}, progress=cancelled)
    except Problem as exc:
        require(
            exc.code == "CANCELLED",
            "FIXTURE_CANCEL",
            "Copy failed before requested cancellation",
            error=exc.record(),
        )
    else:
        raise RuntimeError("Native copy did not observe cancellation")
    final = Path(review["target"])
    partial = final.with_name("." + final.name + ".partial")
    require(
        not final.exists() and partial.is_dir(),
        "FIXTURE_CANCEL",
        "Interrupted copy published or lost its partial",
    )
    partial_files = [
        str(path.relative_to(partial)) for path in partial.rglob("*") if path.is_file()
    ]
    require(partial_files, "FIXTURE_CANCEL", "Interrupted copy retained no evidence")
    again = app.call("preflight_copy", args)
    require(
        again["approval"] == review["approval"],
        "FIXTURE_CANCEL",
        "Same copy changed identity on retry",
    )
    copied = app.call("copy", {**args, "approval": again["approval"]})
    require(copied["state"] == "COPY_READBACK", "FIXTURE_COPY", "Retried copy did not verify")
    passed(
        record,
        "interrupted-copy-resume",
        retained_files=partial_files,
        resumed_state=copied["state"],
    )
    passed(record, "disk-copy-readback", replica_id=copied["replica_id"], state=copied["state"])
    return Path(copied["path"])


def no_replace_check(mount, record):
    source, target = mount / "publication-source", mount / "publication-existing"
    source.mkdir()
    target.mkdir()
    (source / "payload").write_bytes(b"never replace the existing directory")
    try:
        recovery.publish_new(source, target)
    except FileExistsError:
        pass
    else:
        raise RuntimeError("Native exclusive publication replaced an existing empty directory")
    require(
        source.is_dir() and not list(target.iterdir()),
        "FIXTURE_PUBLICATION",
        "Conflict altered output",
    )
    shutil.rmtree(source)
    target.rmdir()
    passed(record, "existing-output-no-replace")


def restore_command(bundle, destination, *, permissions=False, allow_failure=False, scratch=None):
    scratch = destination.parent / "recovery-scratch" if scratch is None else Path(scratch)
    scratch.mkdir(exist_ok=True)
    arguments = [
        sys.executable,
        "-I",
        "-S",
        str(bundle / "RESTORE.py"),
        str(bundle),
        "--to",
        str(destination),
        "--yes",
        "--scratch",
        str(scratch),
    ]
    if permissions:
        arguments.append("--permissions")
    return command(arguments, timeout=120, allow_failure=allow_failure)


def verify_restored_tree(destination, expected, namespaces):
    expected_files, expected_directories = {}, set()
    for name, members in expected.items():
        root = destination / namespaces[name]
        expected_directories.update((namespaces[name], namespaces[name] + "/Empty"))
        for relative, digest in members.items():
            path = root.joinpath(*relative.split("/"))
            member = path.relative_to(destination).as_posix()
            expected_files[member] = digest
            expected_directories.update(
                ancestor.relative_to(destination).as_posix()
                for ancestor in path.parents
                if destination in ancestor.parents
            )
            require(
                path.is_file() and hash_file(path) == digest,
                "FIXTURE_RESTORE",
                "Restored bytes differ",
                path=str(path),
            )
    actual_files, actual_directories = set(), set()
    for path in destination.rglob("*"):
        require(not path.is_symlink(), "FIXTURE_RESTORE", "Restore unexpectedly contains a link")
        relative = path.relative_to(destination).as_posix()
        if path.is_dir():
            actual_directories.add(relative)
        else:
            require(path.is_file(), "FIXTURE_RESTORE", "Restore contains a special file")
            actual_files.add(relative)
    require(
        actual_files == set(expected_files) and actual_directories == expected_directories,
        "FIXTURE_RESTORE",
        "Restored tree has missing or unexpected files/directories",
        missing_files=sorted(set(expected_files) - actual_files),
        unexpected_files=sorted(actual_files - set(expected_files)),
        missing_directories=sorted(expected_directories - actual_directories),
        unexpected_directories=sorted(actual_directories - expected_directories),
    )
    return {"files": len(actual_files), "directories": len(actual_directories)}


def native_restore_output(bundle, destination, expected, namespaces, report):
    """Exercise actual destination semantics and retain observed metadata losses."""
    result = restore_command(bundle, destination, permissions=True)
    restored = json.loads(result.stdout)
    metadata = restored.get("metadata_application", {})
    require(
        restored.get("state") == "RESTORED_VERIFIED"
        and metadata.get("state") in ("VERIFIED", "DEGRADED")
        and metadata.get("permissions_requested") is True
        and metadata.get("timestamps_checked", 0) > 0
        and metadata.get("modes_checked", 0) > 0
        and type(restored.get("metadata_loss")) is bool,
        "FIXTURE_RESTORE",
        "Native restore must report observed timestamps and explicitly requested permissions",
    )
    require(
        restored["metadata_loss"] == (metadata["state"] == "DEGRADED"),
        "FIXTURE_RESTORE",
        "Baseline restore metadata-loss summary disagrees with actual observations",
    )
    tree = verify_restored_tree(destination, expected, namespaces)
    passed(
        report,
        "native-restore-output",
        isolated_python=True,
        permissions_requested=True,
        restored_state=restored["state"],
        restored_tree=tree,
        destination_filesystem=restored["destination_filesystem"],
        metadata_application=metadata,
        metadata_loss=restored["metadata_loss"],
        command=result.record(),
    )


def readonly_restore_refusal(bundle, mounted, report, *, scratch):
    destination = mounted / "read-only-restore-refused"
    before = sorted(path.name for path in mounted.iterdir())
    require(not destination.exists(), "FIXTURE_RESTORE", "Read-only restore target already exists")
    result = restore_command(
        bundle, destination, permissions=True, allow_failure=True, scratch=scratch
    )
    expected_error = "ERROR: Restore destination volume is read-only"
    require(
        result.returncode == 1 and expected_error in result.stderr,
        "FIXTURE_RESTORE",
        "Read-only restore did not refuse at the destination preflight boundary",
        evidence=result.record(),
    )
    require(
        not destination.exists() and before == sorted(path.name for path in mounted.iterdir()),
        "FIXTURE_RESTORE",
        "Refused read-only restore created or changed destination entries",
    )
    passed(
        report,
        "read-only-restore-refusal",
        isolated_python=True,
        output_created=False,
        directory_entries_unchanged=True,
        error_message=expected_error,
        command=result.record(),
    )


def cleanroom_restore(bundle, destination, expected, namespaces, report, *, workspace, sources):
    require(
        not workspace.exists() and not any(source.exists() for source in sources),
        "FIXTURE_CLEANROOM",
        "Original workspace or recorded source path remains available",
    )
    result = restore_command(bundle, destination)
    tree = verify_restored_tree(destination, expected, namespaces)
    passed(
        report,
        "independent-cleanroom-restore",
        isolated_python=True,
        sources_at_recorded_paths=False,
        workspace_exists=False,
        restored_tree=tree,
        command=result.record(),
    )


def fat_limit_check(app, work, mounted, record):
    """A sparse metadata fixture must fail before reading its inaccessible bytes."""
    source = work / "oversized-source"
    source.mkdir()
    giant = source / "above-fat-limit.bin"
    with giant.open("xb") as stream:
        stream.truncate(2**32)
    giant.chmod(0)
    output = mounted / "oversized-staging-refused"
    try:
        require(
            not os.access(giant, os.R_OK),
            "FIXTURE_FAT",
            "Oversized metadata fixture must actually be unreadable to this ordinary user",
        )
        scan = approved_call(
            app, "scan", {"root": str(source), "backend": "filesystem", "hash_files": False}
        )
        plan = approved_call(
            app,
            "plan",
            {
                "snapshots": [scan["snapshot_id"]],
                "policy": {
                    "minimum": 0,
                    "target": 8_000_000_000,
                    "maximum": 8_000_000_000,
                    "codec": "none",
                },
            },
        )
        try:
            app.call("preflight_build", {"plan_id": plan["id"], "output": str(output)})
        except Problem as exc:
            require(
                exc.code == "STAGING_FILE_LIMIT",
                "FIXTURE_FAT",
                "FAT staging failed at the wrong boundary",
                error=exc.record(),
            )
            require(not output.exists(), "FIXTURE_FAT", "Refused FAT build created output")
            passed(
                record,
                "fat-file-limit-preflight",
                source_logical_bytes=2**32,
                source_payload_readable=False,
                source_hashing=False,
                output_created=False,
                error_code=exc.code,
            )
        else:
            raise RuntimeError("Actual FAT staging accepted an oversized package")
    finally:
        giant.chmod(0o600)
        giant.unlink()
        source.rmdir()


def qualify(parent, formats=FORMATS):
    report = {
        "format": "ArchivistFilesystemQualification/1",
        "created_utc": now(),
        "product_version": __version__,
        "source_commit": os.environ.get("GITHUB_SHA"),
        "python": sys.version,
        "platform": platform_description(),
        "uid": os.getuid() if hasattr(os, "getuid") else None,
        "effective_uid": os.geteuid() if hasattr(os, "geteuid") else None,
        "state": "FAIL",
        "success": False,
        "filesystems": [],
        "checks": [],
        "cleanup_complete": False,
        "cleanup_errors": [],
        "physical_media_qualification": "NOT_PERFORMED",
        "requested_formats": list(formats),
    }
    base, base_identity, mounts, images = None, None, [], {}
    try:
        require(
            sys.platform.startswith("linux") and 0 < os.geteuid() == os.getuid(),
            "FIXTURE_PLATFORM",
            "Run on Linux as an ordinary user; only owned mount operations use sudo",
        )
        require(
            formats
            and len(set(formats)) == len(formats)
            and all(name in FORMATTERS for name in formats),
            "FIXTURE_FORMAT",
            "Qualification requires distinct declared image formats",
        )
        require(
            shutil.which("zstd") is not None,
            "FIXTURE_TOOL",
            "Native codec qualification requires zstd",
        )
        base = Path(
            tempfile.mkdtemp(prefix="archivist-filesystems-", dir=str(no_links(Path(parent))))
        )
        base_stat = base.lstat()
        base_identity = (base_stat.st_dev, base_stat.st_ino)
        work = base / "work"
        work.mkdir()
        workspace = work / "workspace"
        app = Application(
            workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
        )
        snapshots, expected, original_sources, copies = [], {}, [], {}
        for name in formats:
            row = {
                "format": name,
                "state": "FAIL",
                "checks": [],
                "roles": ["source"]
                if name in SOURCE_ONLY_FORMATS
                else ["source", "staging", "destination", "restore", "archive_source"],
            }
            report["filesystems"].append(row)
            image, identity = make_image(base, name, row)
            images[name] = (image, identity)
            driver = mount_type(name, row)
            row["mount_driver"] = driver
            mounted = base / (name + "-mounted")
            mounts.append(mounted)
            mount_image(image, identity, mounted, driver, row)
            source = mounted / "source"
            expected[name] = write_source(source, name)
            if name in SOURCE_ONLY_FORMATS:
                # Writable mounting only seeds our empty image. All application
                # source access occurs after an observed read-only remount.
                elevated(["umount", str(mounted)])
                require(not mounted_at(mounted), "FIXTURE_UNMOUNT", "Seed mount remains active")
                mounted.rmdir()
                mount_image(image, identity, mounted, driver, row, readonly=True)
            row["initial_inspection"] = storage_capabilities.inspect_path(mounted, "source")
            row["driver"] = row["initial_inspection"]["filesystem"]["driver"]
            expected_drivers = {"ntfs-3g": ("fuseblk", "fuse.ntfs-3g"), "vfat": ("vfat",)}.get(
                driver, (driver,)
            )
            require(
                row["driver"] in expected_drivers,
                "FIXTURE_DRIVER",
                "Mounted driver differs from requested fixture",
                actual=row["driver"],
                expected=expected_drivers,
            )
            passed(
                row,
                "native-filesystem-observed",
                observed_driver=row["driver"],
                formatter=FORMATTERS[name][0],
            )
            if name in SOURCE_ONLY_FORMATS:
                require(
                    row["initial_inspection"]["read_only"] is True,
                    "FIXTURE_READONLY",
                    "Source-only legacy image must be read-only before application access",
                )
                passed(
                    row,
                    "read-only-source-observed",
                    baseline="logical-files-v1",
                    native_resource_forks="NOT_QUALIFIED",
                    output_roles="NOT_QUALIFIED",
                )
            original_sources.append(source)
            scan = approved_call(
                app,
                "scan",
                {"root": str(source), "label": name, "backend": "filesystem", "hash_files": True},
            )
            require(
                scan["counts"]["eligible_files"] == 3 and scan["counts"]["errors"] == 0,
                "FIXTURE_SCAN",
                "Native source scan did not include the exact fixture",
            )
            snapshots.append(scan["snapshot_id"])
            row["snapshot_id"] = scan["snapshot_id"]
            passed(row, "mixed-source-scan", eligible_files=3, scan=scan)
            if name not in SOURCE_ONLY_FORMATS:
                no_replace_check(mounted, row)
        # The required core run still contains exactly the six original cells.
        mixed_plan, _ = build(app, snapshots, work / "staging", "none")
        with Store(
            work / "workspace",
            create=False,
            workspace_approval=Application.review_workspace(work / "workspace")["approval"],
        ) as store:
            source_rows = store.rows(
                "SELECT snapshot_id,namespace FROM plan_sources WHERE plan_id=?",
                (mixed_plan["id"],),
            )
        namespace_by_snapshot = {row["snapshot_id"]: row["namespace"] for row in source_rows}
        namespaces = {
            row["format"]: namespace_by_snapshot[row["snapshot_id"]]
            for row in report["filesystems"]
        }
        passed(
            report,
            "six-sources-one-staging-set"
            if tuple(formats) == FORMATS
            else "mounted-sources-one-staging-set",
            plan_id=mixed_plan["id"],
            source_count=len(snapshots),
            namespaces=namespaces,
        )
        source_only_copy = None
        if any(name in SOURCE_ONLY_FORMATS for name in formats):
            destination_args = {
                "path": str(work / "source-only-replicas"),
                "label": "Host disk",
            }
            destination_review = app.call("preflight_destination", destination_args)
            destination = app.call(
                "destination", {**destination_args, "approval": destination_review["approval"]}
            )
            reviewed = app.call(
                "preflight_copy",
                {"bundle": str(work / "staging"), "destination": destination["id"]},
            )
            copied = app.call(
                "copy",
                {
                    "bundle": str(work / "staging"),
                    "destination": destination["id"],
                    "approval": reviewed["approval"],
                },
            )
            source_only_copy = Path(copied["path"])
            for row in report["filesystems"]:
                if row["format"] in SOURCE_ONLY_FORMATS:
                    passed(row, "host-staging-and-copy-readback", state=copied["state"])
        for row in report["filesystems"]:
            name = row["format"]
            if name in SOURCE_ONLY_FORMATS:
                continue
            mounted = base / (name + "-mounted")
            built = []
            row["codecs"] = {}
            for codec in ("none", "gzip", "zstd"):
                output = mounted / ("staging-" + codec)
                _, result = build(app, [row["snapshot_id"]], output, codec)
                built.append({"codec": codec, "state": result["state"]})
                row["codecs"][codec] = "PASS"
            passed(row, "staging-build-readback", codecs=built)
            destination_args = {"path": str(mounted / "replicas"), "label": name}
            destination_review = app.call("preflight_destination", destination_args)
            destination = app.call(
                "destination", {**destination_args, "approval": destination_review["approval"]}
            )
            copied = copy_with_interruption(app, work / "staging", destination, row)
            copies[name] = copied.relative_to(mounted)
            native_restore_output(
                work / "staging", mounted / "restored-output", expected, namespaces, row
            )
            if name == "fat32":
                require(
                    row["initial_inspection"]["max_file_bytes"] == 2**32 - 1,
                    "FIXTURE_FAT",
                    "Actual FAT mount did not expose exact per-file limit",
                )
                passed(row, "fat-file-limit-observed", max_file_bytes=2**32 - 1)
                fat_limit_check(app, work, mounted, row)
        # Record the originals as unavailable before using the sealed independent
        # helper. Remounts use different mount points, not source path aliases.
        shutil.rmtree(work / "workspace")
        shutil.rmtree(work / "staging")
        for row in report["filesystems"]:
            name = row["format"]
            mounted = base / (name + "-mounted")
            elevated(["umount", str(mounted)])
            require(
                not mounted_at(mounted), "FIXTURE_UNMOUNT", "Owned original mount remains active"
            )
        require(
            not any(path.exists() for path in original_sources),
            "FIXTURE_SOURCE",
            "Original source paths remain available",
        )
        for row in report["filesystems"]:
            name = row["format"]
            if name in SOURCE_ONLY_FORMATS:
                cleanroom_restore(
                    source_only_copy,
                    work / ("restore-" + name),
                    expected,
                    namespaces,
                    row,
                    workspace=work / "workspace",
                    sources=original_sources,
                )
                row["state"] = "PASS"
                continue
            mounted = base / (name + "-readonly")
            mounts.append(mounted)
            image, identity = images[name]
            mount_image(image, identity, mounted, row["mount_driver"], row, readonly=True)
            observation = storage_capabilities.inspect_path(mounted, "destination")
            row["readonly_inspection"] = observation
            require(
                observation["read_only"] is True,
                "FIXTURE_READONLY",
                "Actual read-only remount was not recognized",
            )
            try:
                descriptor = os.open(
                    str(mounted / "forbidden-write"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
            except OSError as exc:
                require(
                    exc.errno in (errno.EROFS, errno.EACCES),
                    "FIXTURE_READONLY",
                    "Unexpected read-only write error",
                    errno=exc.errno,
                )
            else:
                os.close(descriptor)
                raise RuntimeError("Read-only fixture accepted a file write")
            passed(
                row, "read-only-remount", original_source_path_absent=True, observed_read_only=True
            )
            readonly_restore_refusal(
                mounted / copies[name], mounted, row, scratch=work / "recovery-scratch"
            )
            cleanroom_restore(
                mounted / copies[name],
                work / ("restore-" + name),
                expected,
                namespaces,
                row,
                workspace=work / "workspace",
                sources=original_sources,
            )
            row["state"] = "PASS"
        report["success"], report["state"] = True, "PASS"
    except Exception as exc:
        report["error"] = (
            exc.record()
            if isinstance(exc, Problem)
            else {"type": type(exc).__name__, "message": str(exc)}
        )
    finally:
        for row in report["filesystems"]:
            state = row.get("formatter_state")
            if state and state["cleanup_complete"] is not True:
                report["cleanup_errors"].append(
                    state.get("cleanup_error", "Legacy formatter state cleanup was not completed")
                )
        for mount in reversed(mounts):
            try:
                if mounted_at(mount):
                    elevated(["umount", str(mount)])
                require(not mounted_at(mount), "FIXTURE_UNMOUNT", "Owned mount remains active")
            except Exception as exc:
                report["cleanup_errors"].append(str(exc))
        if base is not None:
            try:
                require(
                    not any(mounted_at(mount) for mount in mounts),
                    "FIXTURE_CLEANUP",
                    "Refusing recursive cleanup while owned mounts remain active",
                )
                current = no_links(base).lstat()
                require(
                    (current.st_dev, current.st_ino) == base_identity,
                    "FIXTURE_CLEANUP",
                    "Owned fixture root identity changed; refusing recursive cleanup",
                )
                for image, identity in images.values():
                    require(
                        image_identity(image) == identity,
                        "FIXTURE_CLEANUP",
                        "Owned image identity changed; refusing cleanup",
                    )
                    remaining = elevated(
                        ["losetup", "--json", "--list", "--associated", str(image)], timeout=10
                    )
                    require(
                        not json.loads(remaining.stdout).get("loopdevices"),
                        "FIXTURE_CLEANUP",
                        "Owned image still has an active loop association; retaining fixture",
                    )
                shutil.rmtree(base)
                report["cleanup_complete"] = True
            except Exception as exc:
                report["cleanup_errors"].append(str(exc))
                report["retained_fixture"] = str(base)
        if report["cleanup_errors"] or not report["cleanup_complete"]:
            report["cleanup_complete"] = False
            report["state"], report["success"] = "FAIL", False
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--parent",
        default=tempfile.gettempdir(),
        help="Existing directory for owned regular-file images",
    )
    parser.add_argument(
        "--output", required=True, help="Qualification JSON report outside the owned fixture"
    )
    args = parser.parse_args()
    report = qualify(args.parent)
    output = no_links(Path(args.output), missing_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "state": report["state"],
                "filesystems": len(report["filesystems"]),
                "report": str(output),
            }
        )
    )
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
