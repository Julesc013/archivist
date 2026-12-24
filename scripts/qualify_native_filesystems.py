#!/usr/bin/env python3
"""Exercise native Apple/Windows filesystems using only newly owned image files.

No physical-device argument is accepted. Apple mutation targets must belong to
this invocation's hdiutil image; Windows targets come only from Get-DiskImage
for its new VHD. These observations qualify software/filesystem behavior, not
hardware durability. Failure retains evidence and never broadens cleanup scope.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import plistlib
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, storage_capabilities
from archivist.compat import platform_description
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.store import Store
from archivist.util import Problem, no_links, now, require
from scripts.qualify_filesystems import (
    build,
    cleanroom_restore,
    command,
    copy_with_interruption,
    elevated,
    native_restore_output,
    no_replace_check,
    passed,
    readonly_restore_refusal,
    write_source,
)
from scripts.qualify_native_metadata import exercise_metadata, verify_readonly_metadata

APPLE_CELLS = {
    "apfs": ("APFS", False, False),
    "apfs-case": ("APFSX", True, False),
    "apfs-encrypted": ("APFS", False, True),
    "apfs-case-encrypted": ("APFSX", True, True),
    "hfsplus": ("HFS+", False, False),
    "hfsplus-journaled": ("JHFS+", False, False),
    "hfsx": ("HFSX", True, False),
    "hfsx-journaled": ("JHFS+X", True, False),
}
WINDOWS_CELLS = ("ntfs", "exfat", "fat32")
# Public fixture credential protects no private data; never a user password.
FIXTURE_PASSPHRASE = "Archivist-owned-native-fixture-24"
# APFS encryption/background mount services can keep an owned image busy after
# all application handles close. The encrypted case has outlasted 30 s and
# ejected during cleanup. Allow 60 s total backoff for this case only. Always
# recheck ownership, and never force an unmount or terminate another process.
DETACH_ATTEMPTS = 9
ENCRYPTED_DETACH_ATTEMPTS = 15
CREATE_BUSY_DELAYS = (1, 2, 4)


def error_record(exc):
    return (
        exc.record()
        if isinstance(exc, Problem)
        else {"type": type(exc).__name__, "message": str(exc)}
    )


class AppleImage:
    def __init__(self, base, name, row):
        self.base, self.name, self.row = base, name, row
        self.image = base / (name + ".dmg")
        self.mount = base / "mounted"
        self.mount.mkdir()
        self.device = self.volume_uuid = None
        self.image_identity = None
        self.format, self.case_sensitive, self.encrypted = APPLE_CELLS[name]

    def plist(self, arguments):
        return plistlib.loads(command(arguments, timeout=120).stdout.encode("utf-8"))

    def _matching_images(self):
        if self.image_identity is not None:
            observed = self.image.lstat()
            require(
                (observed.st_dev, observed.st_ino) == self.image_identity
                and observed.st_nlink == 1,
                "FIXTURE_IMAGE",
                "Owned image identity changed",
            )
        entries = self.plist(["hdiutil", "info", "-plist"]).get("images", [])
        require(
            isinstance(entries, list) and len(entries) < 4096,
            "FIXTURE_IMAGE",
            "Unbounded hdiutil image list",
        )
        matches = [
            row
            for row in entries
            if isinstance(row, dict)
            and isinstance(row.get("image-path"), str)
            and Path(row["image-path"]).resolve() == self.image
        ]
        require(len(matches) <= 1, "FIXTURE_IMAGE", "Ambiguous owned image association")
        return matches

    def associated(self):
        matches = self._matching_images()
        return matches[0].get("system-entities", []) if matches else []

    def _create_unattached(self, arguments):
        """Retry only a busy hdiutil create that left no image or association."""
        for attempt in range(len(CREATE_BUSY_DELAYS) + 1):
            if attempt:
                require(
                    not self._matching_images(),
                    "FIXTURE_IMAGE",
                    "Refusing to retry creation while the image is associated",
                )
            try:
                self.image.lstat()
            except FileNotFoundError:
                pass
            else:
                raise Problem("FIXTURE_IMAGE", "Refusing an existing image")
            try:
                result = command(arguments, timeout=120)
            except Problem as exc:
                evidence = exc.detail.get("evidence", {})
                self.row.setdefault("create_attempts", []).append(exc.record())
                if (
                    exc.code != "FILESYSTEM_FIXTURE_COMMAND"
                    or evidence.get("returncode") != 1
                    or evidence.get("truncated") is not False
                    or evidence.get("stderr", "").strip()
                    != "hdiutil: create failed - Resource busy"
                    or attempt == len(CREATE_BUSY_DELAYS)
                    or os.path.lexists(self.image)
                    or self._matching_images()
                ):
                    raise
                time.sleep(CREATE_BUSY_DELAYS[attempt])
            else:
                self.row.setdefault("create_attempts", []).append(result.record())
                return result
        raise AssertionError("Unreachable image creation state")

    def guard(self, device):
        require(
            isinstance(device, str)
            and re.fullmatch(r"/dev/disk[0-9]+(?:s[0-9]+)*", device) is not None,
            "FIXTURE_DEVICE",
            "Invalid image device",
        )
        require(
            device in [row.get("dev-entry") for row in self.associated()],
            "FIXTURE_DEVICE",
            "Device no longer belongs to this owned image",
        )

    def volume_info(self):
        self.guard(self.device)
        return self.plist(["diskutil", "info", "-plist", self.device])

    def create(self):
        require(not self.image.exists(), "FIXTURE_IMAGE", "Refusing an existing image")
        # APFS nx_max_file_systems is ceil(container bytes / 512 MiB).
        # A 512 MiB image cannot host the extra quota volume. Keep the single-
        # volume cells small, but give this two-volume fixture a bounded 1 GiB.
        # https://developer.apple.com/support/downloads/Apple-File-System-Reference.pdf
        image_mib = 1024 if self.name == "apfs" else 512
        self.row["image_bytes"] = image_mib * 1024 * 1024
        created = self._create_unattached(
            [
                "hdiutil",
                "create",
                "-size",
                str(image_mib) + "m",
                "-fs",
                "APFS" if self.format == "APFSX" else self.format,
                "-volname",
                "Archivist24",
                str(self.image),
            ]
        )
        stat = self.image.lstat()
        require(
            self.image.is_file() and not self.image.is_symlink() and stat.st_nlink == 1,
            "FIXTURE_IMAGE",
            "Created image is not an owned ordinary file",
        )
        self.image_identity = (stat.st_dev, stat.st_ino)
        self.row["format_command"] = created.record()
        self.attach()
        if self.format == "APFSX":
            # hdiutil does not accept diskutil's APFSX nickname. Reformat only
            # this newly created, empty, association-checked image volume.
            self.guard(self.device)
            self.row["case_format_command"] = command(
                ["diskutil", "eraseVolume", "APFSX", "Archivist24", self.device], timeout=120
            ).record()
            self.guard(self.device)
            command(["diskutil", "unmount", self.device], timeout=120)
            self.guard(self.device)
            command(["diskutil", "mount", "-mountPoint", str(self.mount), self.device], timeout=120)
        info = self.volume_info()
        self.volume_uuid = info.get("VolumeUUID") or info.get("APFSVolumeUUID")
        require(
            isinstance(self.volume_uuid, str),
            "FIXTURE_VOLUME",
            "Native volume UUID was not observed",
        )
        if self.encrypted:
            self.guard(self.device)
            result = command(
                [
                    "diskutil",
                    "apfs",
                    "encryptVolume",
                    self.device,
                    "-user",
                    "disk",
                    "-passphrase",
                    FIXTURE_PASSPHRASE,
                ],
                timeout=120,
            )
            self.row["encryption_command"] = result.record()
            container = self.volume_info().get("APFSContainerReference")
            require(
                isinstance(container, str) and re.fullmatch(r"disk[0-9]+", container),
                "FIXTURE_ENCRYPTION",
                "Owned APFS container was not observed",
            )
            details = self.plist(["diskutil", "apfs", "list", "-plist", container])
            volumes = [
                v
                for c in details.get("Containers", [])
                for v in c.get("Volumes", [])
                if v.get("DeviceIdentifier") == self.device[5:]
            ]
            require(
                len(volumes) == 1 and volumes[0].get("FileVault") is True,
                "FIXTURE_ENCRYPTION",
                "Actual APFS volume encryption was not confirmed",
                evidence=details,
            )
            self.row["native_encryption"] = volumes[0]
        self.row["volume_info"] = self.volume_info()

    def attach(self, readonly=False):
        args = ["hdiutil", "attach", "-nobrowse", "-owners", "on", "-plist"]
        if readonly:
            args.extend(["-readonly", "-nomount"])
        else:
            args.extend(["-mountpoint", str(self.mount)])
        result = self.plist([*args, str(self.image)])
        entities = result.get("system-entities", [])
        if not readonly:
            matches = [
                row["dev-entry"]
                for row in entities
                if row.get("mount-point") and Path(row["mount-point"]).resolve() == self.mount
            ]
            require(
                len(matches) == 1,
                "FIXTURE_MOUNT",
                "Owned volume did not mount at the requested path",
                evidence=result,
            )
            self.device = matches[0]
        else:
            candidates = []
            for item in self.associated():
                device = item.get("dev-entry", "")
                if not re.fullmatch(r"/dev/disk[0-9]+s[0-9]+", device):
                    continue
                info = self.plist(["diskutil", "info", "-plist", device])
                if (info.get("VolumeUUID") or info.get("APFSVolumeUUID")) == self.volume_uuid:
                    candidates.append(device)
            require(
                len(candidates) == 1,
                "FIXTURE_VOLUME",
                "Remounted image did not expose its recorded volume UUID",
                evidence=result,
            )
            self.device = candidates[0]
            self.guard(self.device)
            if self.encrypted:
                command(
                    [
                        "diskutil",
                        "apfs",
                        "unlockVolume",
                        self.device,
                        "-passphrase",
                        FIXTURE_PASSPHRASE,
                        "-nomount",
                    ],
                    timeout=120,
                )
            command(
                ["diskutil", "mount", "readOnly", "-mountPoint", str(self.mount), self.device],
                timeout=120,
            )
        self.row["readonly_attach" if readonly else "attach"] = result

    def detach(self):
        entities = self.associated()
        roots = [
            item.get("dev-entry", "")
            for item in entities
            if re.fullmatch(r"/dev/disk[0-9]+", item.get("dev-entry", ""))
        ]
        if entities:
            require(bool(roots), "FIXTURE_DEVICE", "Cannot identify the owned image's whole device")
            attempts = ENCRYPTED_DETACH_ATTEMPTS if self.encrypted else DETACH_ATTEMPTS
            for attempt in range(attempts):
                self.guard(roots[0])
                result = command(["hdiutil", "detach", roots[0]], timeout=30, allow_failure=True)
                self.row.setdefault("detach_attempts", []).append(result.record())
                if result.returncode == 0:
                    break
                require(
                    result.returncode == 16 and attempt + 1 < attempts,
                    "FIXTURE_UNMOUNT",
                    "Owned image could not complete a clean detach",
                    evidence=result.record(),
                )
                time.sleep(min(5, attempt + 1))
        require(not self.associated(), "FIXTURE_UNMOUNT", "Owned image remains attached")

    def shared_pool_check(self):
        """Two owned APFS volumes share one domain while quota/reserve constrain one."""
        require(
            self.name == "apfs", "FIXTURE_POOL", "Shared-pool fixture needs the base APFS image"
        )
        container = self.volume_info().get("APFSContainerReference")
        require(
            isinstance(container, str) and re.fullmatch(r"disk[0-9]+", container),
            "FIXTURE_POOL",
            "Owned APFS container was not observed",
        )
        self.guard("/dev/" + container)
        sibling = self.base / "quota-volume"
        sibling.mkdir()
        quota, reserve = 128 * 1024 * 1024, 64 * 1024 * 1024
        # diskutil requires root for a custom mountpoint on addVolume. Only
        # this fixture provisioner elevates; the association-checked disposable
        # image is the sole target and application operations stay unprivileged.
        self.guard("/dev/" + container)
        created = elevated(
            [
                "diskutil",
                "apfs",
                "addVolume",
                container,
                "APFS",
                "ArchivistQuota",
                "-mountpoint",
                str(sibling),
                "-quota",
                str(quota),
                "-reserve",
                str(reserve),
            ],
            timeout=120,
        )
        info = self.plist(["diskutil", "info", "-plist", str(sibling)])
        device = info.get("DeviceIdentifier")
        require(isinstance(device, str), "FIXTURE_POOL", "Owned sibling device was not observed")
        self.guard("/dev/" + device)
        first = storage_capabilities.inspect_path(self.mount, "staging")
        second = storage_capabilities.inspect_path(sibling, "staging")
        constraints = second["allocation_pool"]["constraints"]
        require(
            first["filesystem"]["volume_id"] != second["filesystem"]["volume_id"]
            and storage_capabilities.capacity_domain(first)
            == storage_capabilities.capacity_domain(second)
            and constraints.get("volume_quota_bytes") == quota
            and constraints.get("volume_reserve_bytes") == reserve
            and 0 < second["free_bytes"] <= quota
            and second["free_bytes"] <= constraints["container_free_bytes"],
            "FIXTURE_POOL",
            "Shared APFS container, quota or reserve accounting was not observed",
            evidence={"first": first, "second": second},
        )
        self.row["shared_pool"] = {
            "state": "PASS",
            "create_command": created.record(),
            "first": first,
            "second": second,
            "distinct_volumes": True,
            "shared_capacity_domain": True,
            "quota_bytes": quota,
            "reserve_bytes": reserve,
        }
        self.guard("/dev/" + device)
        elevated(["diskutil", "apfs", "deleteVolume", "/dev/" + device], timeout=120)
        require(
            os.stat(sibling).st_dev == os.stat(self.base).st_dev,
            "FIXTURE_POOL",
            "Removed owned sibling remains mounted",
        )
        sibling.rmdir()


class WindowsImage:
    def __init__(self, base, name, row):
        self.base, self.name, self.row = base, name, row
        self.image, self.mount = base / (name + ".vhdx"), None
        self.image_identity = None

    def powershell(self, body):
        if self.image_identity is not None:
            value = no_links(self.image).stat()
            require(
                (value.st_dev, value.st_ino) == self.image_identity and value.st_nlink == 1,
                "FIXTURE_IMAGE",
                "Owned VHD identity changed before a native operation",
            )
        path = str(self.image).replace("'", "''")
        script = (
            "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new(); $p='"
            + path
            + "'; "
            + body
        )
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        result = command(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
                encoded,
            ],
            timeout=120,
        )
        return json.loads(result.stdout) if result.stdout.strip() else {}

    @staticmethod
    def disk_guard():
        return "$image=Get-DiskImage -ImagePath $p; if(!$image.Attached){throw 'Owned image is not attached'}; $disks=@($image | Get-Disk); if($disks.Count -ne 1){throw 'Ambiguous owned image disk'}; $d=$disks[0]; "

    def create(self):
        require(not self.image.exists(), "FIXTURE_IMAGE", "Refusing an existing VHD")
        require(
            not any(char in str(self.image) for char in ('"', "\n", "\r")),
            "FIXTURE_IMAGE",
            "Invalid owned VHD pathname",
        )
        script = self.base / "create-image.txt"
        script.write_text(
            'create vdisk file="' + str(self.image) + '" maximum=1024 type=expandable\nexit\n',
            encoding="ascii",
        )
        self.row["format_command"] = command(
            ["diskpart.exe", "/s", str(script)], timeout=120
        ).record()
        require(
            self.image.is_file() and not self.image.is_symlink(),
            "FIXTURE_IMAGE",
            "VHD creation failed",
        )
        value = self.image.stat()
        require(value.st_nlink == 1, "FIXTURE_IMAGE", "Owned VHD has unexpected links")
        self.image_identity = (value.st_dev, value.st_ino)
        self.powershell("Mount-DiskImage -ImagePath $p -Access ReadWrite | Out-Null")
        result = self.powershell(
            self.disk_guard()
            + "$d | Initialize-Disk -PartitionStyle GPT -PassThru | Out-Null; $part=New-Partition -DiskNumber $d.Number -UseMaximumSize -AssignDriveLetter; $part | Format-Volume -FileSystem '"
            + self.name.upper()
            + "' -NewFileSystemLabel 'Archivist24' -Confirm:$false -Force | Out-Null; @{Root=($part.DriveLetter.ToString()+':\\'); DiskNumber=$d.Number; ImagePath=$p} | ConvertTo-Json -Compress"
        )
        self.mount = Path(result["Root"])
        self.row["native_volume"] = result

    def attach(self, readonly=False):
        access = "ReadOnly" if readonly else "ReadWrite"
        result = self.powershell(
            "Mount-DiskImage -ImagePath $p -Access "
            + access
            + " | Out-Null; "
            + self.disk_guard()
            + "$parts=@(Get-Partition -DiskNumber $d.Number | Where-Object {$_.Type -eq 'Basic'}); if($parts.Count -ne 1){throw 'Ambiguous owned data partition'}; $part=$parts[0]; if(!$part.DriveLetter){$part | Add-PartitionAccessPath -AssignDriveLetter; $part=Get-Partition -DiskNumber $d.Number -PartitionNumber $part.PartitionNumber}; @{Root=($part.DriveLetter.ToString()+':\\'); ReadOnly=$d.IsReadOnly; ImagePath=$p} | ConvertTo-Json -Compress"
        )
        self.mount = Path(result["Root"])
        self.row["readonly_attach" if readonly else "attach"] = result

    def detach(self):
        self.powershell(
            "$image=Get-DiskImage -ImagePath $p; if($image.Attached){Dismount-DiskImage -ImagePath $p | Out-Null}; if((Get-DiskImage -ImagePath $p).Attached){throw 'Owned VHD remains attached'}"
        )


def exercise(image, base, row):
    row["stage"] = "create-owned-image"
    image.create()
    mounted = image.mount
    observed = storage_capabilities.inspect_path(mounted, "source")
    row["initial_inspection"] = observed
    expected = (
        "apfs"
        if image.name.startswith("apfs")
        else "hfs"
        if isinstance(image, AppleImage)
        else image.name
    )
    require(
        observed["filesystem"]["driver"].lower() == expected,
        "FIXTURE_DRIVER",
        "Native driver differs from the requested fixture",
        evidence=observed,
    )
    if isinstance(image, AppleImage):
        probe = mounted / "caseprobe"
        probe.write_bytes(b"owned case fixture")
        actual_case = not (mounted / "CASEPROBE").exists()
        probe.unlink()
        require(
            actual_case == image.case_sensitive and observed["case_sensitive"] == actual_case,
            "FIXTURE_CASE",
            "Native case behavior differs from requested format or reported capability",
        )
        if expected == "apfs":
            require(
                observed["allocation_pool"]["state"] == "OBSERVED",
                "FIXTURE_POOL",
                "Native APFS pool observation failed",
                evidence=observed["allocation_pool"],
            )
    passed(row, "native-filesystem-observed", driver=expected)
    if isinstance(image, AppleImage) and image.name == "apfs":
        row["stage"] = "shared-allocation-pool"
        image.shared_pool_check()
    row["stage"] = "no-replace-publication"
    no_replace_check(mounted, row)
    work = base / "work"
    work.mkdir()
    workspace = work / "workspace"
    app = Application(
        workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
    )
    sources = [mounted / "source", work / "host-source"]
    contents, snapshots = {}, []
    row["stage"] = "mixed-source-scan-and-build"
    for name, source in zip(("native", "host"), sources):
        contents[name] = write_source(source, name)
        scanned = approved_call(
            app,
            "scan",
            {"root": str(source), "label": name, "backend": "filesystem", "hash_files": True},
        )
        require(
            scanned["counts"]["eligible_files"] == 3 and scanned["counts"]["errors"] == 0,
            "FIXTURE_SCAN",
            "Native scan lost fixture members",
        )
        snapshots.append(scanned["snapshot_id"])
    passed(row, "mixed-source-scan", sources=2, files=6)
    plan, _ = build(app, snapshots, work / "staging", "none")
    with Store(
        workspace,
        create=False,
        workspace_approval=Application.review_workspace(workspace)["approval"],
    ) as store:
        mapping = {
            item["snapshot_id"]: item["namespace"]
            for item in store.rows(
                "SELECT snapshot_id,namespace FROM plan_sources WHERE plan_id=?", (plan["id"],)
            )
        }
    namespaces = {name: mapping[snapshot] for name, snapshot in zip(("native", "host"), snapshots)}
    row["codecs"] = {}
    for codec in ("none", "gzip", "zstd"):
        if codec == "zstd" and shutil.which("zstd") is None:
            row["codecs"][codec] = "NOT_AVAILABLE"
            continue
        build(app, [snapshots[0]], mounted / ("staging-" + codec), codec)
        row["codecs"][codec] = "PASS"
    passed(row, "staging-build-readback", codecs=row["codecs"])
    destination_args = {"path": str(mounted / "replicas"), "label": image.name}
    destination_review = app.call("preflight_destination", destination_args)
    destination = app.call(
        "destination", {**destination_args, "approval": destination_review["approval"]}
    )
    row["stage"] = "copy-interruption-and-resume"
    copied = copy_with_interruption(app, work / "staging", destination, row)
    relative = copied.relative_to(mounted)
    row["stage"] = "ordinary-native-restore"
    native_restore_output(work / "staging", mounted / "restored", contents, namespaces, row)
    for source in sources:
        shutil.rmtree(source)
    shutil.rmtree(workspace)
    shutil.rmtree(work / "staging")
    row["stage"] = "native-metadata-workflows"
    exercise_metadata(
        mounted, work, row, native_supported=isinstance(image, AppleImage) or image.name == "ntfs"
    )
    row["stage"] = "clean-detach-before-readonly"
    image.detach()
    row["stage"] = "readonly-reattach"
    image.attach(readonly=True)
    row["readonly_inspection"] = storage_capabilities.inspect_path(image.mount, "archive_source")
    require(
        row["readonly_inspection"]["read_only"] is True,
        "FIXTURE_READONLY",
        "Native read-only remount was not observed",
    )
    passed(row, "read-only-remount")
    row["stage"] = "readonly-cleanroom-recovery"
    verify_readonly_metadata(image.mount, work, row)
    readonly_restore_refusal(
        image.mount / relative, image.mount, row, scratch=work / "recovery-scratch"
    )
    cleanroom_restore(
        image.mount / relative,
        work / "clean-restore",
        contents,
        namespaces,
        row,
        workspace=workspace,
        sources=sources,
    )
    row["state"] = "PASS"
    row["stage"] = "complete"


def qualify(parent, selected=None):
    report = {
        "format": "ArchivistNativeFilesystemQualification/1",
        "source_commit": os.environ.get("GITHUB_SHA"),
        "product_version": __version__,
        "created_utc": now(),
        "platform": platform_description(),
        "python": sys.version,
        "filesystems": [],
        "state": "FAIL",
        "success": False,
        "physical_media_qualification": "NOT_PERFORMED",
    }
    cells = (
        tuple(APPLE_CELLS)
        if sys.platform == "darwin"
        else WINDOWS_CELLS
        if sys.platform == "win32"
        else ()
    )
    require(bool(cells), "FIXTURE_PLATFORM", "Native image qualification requires macOS or Windows")
    if selected:
        require(
            all(name in cells for name in selected),
            "FIXTURE_FORMAT",
            "Requested format is not a native fixture on this host",
        )
        cells = tuple(selected)
    for name in cells:
        base = Path(
            tempfile.mkdtemp(prefix="archivist-native-", dir=str(no_links(Path(parent))))
        ).resolve()
        identity = (base.stat().st_dev, base.stat().st_ino)
        row = {"format": name, "state": "FAIL", "checks": [], "cleanup_complete": False}
        report["filesystems"].append(row)
        image = (AppleImage if sys.platform == "darwin" else WindowsImage)(base, name, row)
        try:
            exercise(image, base, row)
        except Exception as exc:
            row["error"] = error_record(exc)
            row["failure_stage"] = row.get("stage", "unknown")
        finally:
            try:
                if image.image.exists():
                    image.detach()
                current = no_links(base).stat()
                require(
                    (current.st_dev, current.st_ino) == identity,
                    "FIXTURE_CLEANUP",
                    "Owned fixture root identity changed",
                )
                if isinstance(image, AppleImage):
                    require(
                        no_links(image.mount).stat().st_dev == current.st_dev,
                        "FIXTURE_CLEANUP",
                        "Refusing recursive cleanup over a remaining or foreign mount",
                    )
                shutil.rmtree(base)
                row["cleanup_complete"] = True
            except Exception as exc:
                row.update(
                    state="FAIL", cleanup_error=error_record(exc), retained_fixture=str(base)
                )
    report["success"] = all(
        row["state"] == "PASS" and row["cleanup_complete"] for row in report["filesystems"]
    )
    report["state"] = "PASS" if report["success"] else "FAIL"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", default=tempfile.gettempdir())
    parser.add_argument("--format", action="append", dest="formats")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = qualify(args.parent, args.formats)
    output = no_links(Path(args.output), missing_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "state": report["state"],
                "cells": [
                    {
                        "format": row["format"],
                        "state": row["state"],
                        "failure_stage": row.get("failure_stage"),
                        "error": row.get("error"),
                        "cleanup_error": row.get("cleanup_error"),
                        "native_metadata_checks": [
                            check["name"]
                            for check in row.get("native_metadata", {}).get("checks", [])
                        ],
                    }
                    for row in report["filesystems"]
                ],
                "report": str(output),
            }
        )
    )
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
