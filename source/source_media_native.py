"""Read-only observations of the selected volume's OS-visible backing domains.

These are host storage identities, not proof about a controller's hidden disks,
an enclosure, a power-loss domain or hardware write protection. Unknown topology
is never represented by a unique fabricated disk ID.
"""

from __future__ import annotations

import os
import hashlib
import itertools
from pathlib import Path
import plistlib
import re
import shutil
import stat
import struct
import sys
import uuid

from . import native_storage, recovery, snapshot_ioctl
from .util import Problem, no_links, require, root_identity

MAX_DOMAINS = 64
BTRFS_IOC_FS_INFO = snapshot_ioctl.ABI["fs_info"]
BTRFS_FS_INFO_SIZE = snapshot_ioctl.ABI["fs_info_size"]


def _bounded_text(path, maximum=4096):
    with open(path, "r", encoding="utf-8", errors="strict") as stream:
        value = stream.read(maximum + 1)
    require(len(value) <= maximum, "SOURCE_MEDIA_UNKNOWN", "Storage identity exceeds its bound")
    return value.strip()


def _linux_backing(device, *, sys_root=Path("/sys"), seen=None, depth=0):
    # sysfs dev/block links and partition/slaves describe the selected device,
    # not its controller peers. Never open a raw device or enumerate all disks.
    require(
        isinstance(device, str) and re.fullmatch(r"[0-9]+:[0-9]+", device) is not None,
        "SOURCE_MEDIA_UNKNOWN",
        "The selected filesystem has no observed Linux block-device identity",
    )
    seen = set() if seen is None else seen
    require(
        depth <= 16 and len(seen) < MAX_DOMAINS,
        "SOURCE_MEDIA_UNKNOWN",
        "Storage topology exceeds its bound",
    )
    require(device not in seen, "SOURCE_MEDIA_UNKNOWN", "Storage topology contains a cycle")
    seen.add(device)
    node = (sys_root / "dev" / "block" / device).resolve(strict=True)
    require(
        sys_root.resolve() in node.parents, "SOURCE_MEDIA_UNKNOWN", "Block identity leaves sysfs"
    )
    require(_bounded_text(node / "dev") == device, "SOURCE_MEDIA_CHANGED", "Block identity changed")
    if (node / "partition").exists():
        return _linux_backing(
            _bounded_text(node.parent / "dev"), sys_root=sys_root, seen=seen, depth=depth + 1
        )
    if (node / "loop" / "backing_file").exists():
        # A loop device is another pathname for its backing file's storage.
        backing = _bounded_text(node / "loop" / "backing_file")
        require(
            backing.startswith("/") and not backing.endswith(" (deleted)"),
            "SOURCE_MEDIA_UNKNOWN",
            "Loop backing file is unavailable",
        )
        backing_path = no_links(Path(backing))
        facts = recovery.filesystem_facts(backing_path.parent)
        return _linux_backing(facts.get("volume_id"), sys_root=sys_root, seen=seen, depth=depth + 1)
    slaves = node / "slaves"
    children = list(itertools.islice(slaves.iterdir(), MAX_DOMAINS + 1)) if slaves.is_dir() else []
    require(
        len(children) <= MAX_DOMAINS, "SOURCE_MEDIA_UNKNOWN", "Storage topology exceeds its bound"
    )
    if children:
        result = set()
        for child in children:
            # Each branch has its own visited chain: a common backing disk is
            # legitimate, while a cycle in one dependency chain is not.
            result.update(
                _linux_backing(
                    _bounded_text(child / "dev"), sys_root=sys_root, seen=set(seen), depth=depth + 1
                )
            )
        require(len(result) <= MAX_DOMAINS, "SOURCE_MEDIA_UNKNOWN", "Too many backing domains")
        return sorted(result)
    require(
        (node / "device").exists(),
        "SOURCE_MEDIA_UNKNOWN",
        "The selected virtual block device has no observed backing media",
    )
    identities = {"linux-block:" + device}
    # FC/SAS multipath can expose one LUN through different block numbers.
    # Compare reported media identifiers as well as the local OS namespace;
    # controller/HBA ancestry is deliberately not a media identifier.
    for name in ("wwid", "device/wwid", "device/serial"):
        observed = node / name
        if observed.is_file():
            value = _bounded_text(observed)
            if value:
                category = "serial" if name.endswith("serial") else "wwid"
                identities.add(
                    "linux-" + category + ":" + hashlib.sha256(value.encode("utf-8")).hexdigest()
                )
    return sorted(identities)


def _windows_backing(facts):
    import ctypes
    from ctypes import wintypes

    # https://learn.microsoft.com/windows/win32/api/winioctl/ni-winioctl-ioctl_volume_get_volume_disk_extents
    # https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-createfilew
    # DesiredAccess=0: query attributes only, no payload read/write permission.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    volume_name = kernel.GetVolumeNameForVolumeMountPointW
    volume_name.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    volume_name.restype = wintypes.BOOL
    mount = facts.get("mount_path")
    require(
        isinstance(mount, str) and bool(mount),
        "SOURCE_MEDIA_UNKNOWN",
        "No Windows volume mountpoint was observed",
    )
    buffer = ctypes.create_unicode_buffer(1024)
    if not volume_name(mount, buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())
    volume = buffer.value
    require(
        volume.startswith("\\\\?\\Volume{") and volume.endswith("}\\"),
        "SOURCE_MEDIA_UNKNOWN",
        "No native Windows volume GUID was observed",
    )
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    control = kernel.DeviceIoControl
    control.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    )
    control.restype = wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = (wintypes.HANDLE,), wintypes.BOOL

    class DiskExtent(ctypes.Structure):
        _fields_ = [
            ("disk", wintypes.DWORD),
            ("offset", ctypes.c_int64),
            ("length", ctypes.c_int64),
        ]

    class VolumeExtents(ctypes.Structure):
        _fields_ = [("count", wintypes.DWORD), ("extents", DiskExtent * MAX_DOMAINS)]

    handle = create(volume.rstrip("\\"), 0, 1 | 2, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        extents, returned = VolumeExtents(), wintypes.DWORD()
        if not control(
            handle,
            0x00560000,
            None,
            0,
            ctypes.byref(extents),
            ctypes.sizeof(extents),
            ctypes.byref(returned),
            None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        require(
            1 <= extents.count <= MAX_DOMAINS,
            "SOURCE_MEDIA_UNKNOWN",
            "Windows volume extents exceed their bound",
        )
        expected = VolumeExtents.extents.offset + extents.count * ctypes.sizeof(DiskExtent)
        require(
            returned.value >= expected,
            "SOURCE_MEDIA_UNKNOWN",
            "Windows returned truncated volume extents",
        )
        require(
            all(
                extents.extents[i].offset >= 0 and extents.extents[i].length > 0
                for i in range(extents.count)
            ),
            "SOURCE_MEDIA_UNKNOWN",
            "Invalid Windows volume extent",
        )
        identities = set()
        for number in sorted({extents.extents[i].disk for i in range(extents.count)}):
            identities.add("windows-disk:" + str(number))
            disk = create("\\\\.\\PhysicalDrive" + str(number), 0, 1 | 2, None, 3, 0, None)
            if disk == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                # STORAGE_PROPERTY_QUERY(StorageDeviceProperty,
                # PropertyStandardQuery), query-only access. Never request a
                # device write handle or send a mutating control code.
                query = ctypes.create_string_buffer(struct.pack("=IIB3x", 0, 0, 0))
                description, length = ctypes.create_string_buffer(65536), wintypes.DWORD()
                if not control(
                    disk,
                    0x002D1400,
                    query,
                    12,
                    description,
                    len(description),
                    ctypes.byref(length),
                    None,
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
                parsed = _windows_disk_descriptor(description.raw[: length.value])
                if parsed["serial"]:
                    identity = (parsed["vendor"] + "\0" + parsed["serial"]).encode("ascii")
                    identities.add("windows-serial:" + hashlib.sha256(identity).hexdigest())
            finally:
                close(disk)
        return volume.lower(), sorted(identities)
    finally:
        close(handle)


def _windows_disk_descriptor(data):
    # https://learn.microsoft.com/windows/win32/api/winioctl/ns-winioctl-storage_device_descriptor
    # Extents on a known virtual disk or Storage Spaces virtual device do not
    # establish independence from the source's underlying file/pool.
    require(
        isinstance(data, bytes) and 36 <= len(data) <= 65536,
        "SOURCE_MEDIA_UNKNOWN",
        "Truncated Windows storage descriptor",
    )
    version, size = struct.unpack_from("=II", data)
    bus = struct.unpack_from("=I", data, 28)[0]
    require(
        version >= 36 and 36 <= size <= len(data),
        "SOURCE_MEDIA_UNKNOWN",
        "Invalid Windows storage descriptor size",
    )
    require(
        bus not in (0, 14, 15, 16) and bus < 21,
        "SOURCE_MEDIA_UNKNOWN",
        "Unknown, virtual or Storage Spaces backing requires a qualified membership observer",
    )
    result = {"bus": bus}
    for key, position in (("vendor", 12), ("serial", 24)):
        offset = struct.unpack_from("=I", data, position)[0]
        if offset == 0:
            result[key] = ""
            continue
        require(36 <= offset < size, "SOURCE_MEDIA_UNKNOWN", "Invalid storage identity offset")
        end = data.find(b"\0", offset, min(size, offset + 4097))
        require(end >= offset, "SOURCE_MEDIA_UNKNOWN", "Unbounded storage identity string")
        try:
            result[key] = data[offset:end].decode("ascii").strip()
        except UnicodeError as exc:
            raise Problem("SOURCE_MEDIA_UNKNOWN", "Non-ASCII native storage identity") from exc
    return result


def _btrfs_backing(path, *, sys_root=Path("/sys")):
    import fcntl

    # UAPI linux/btrfs.h: struct btrfs_ioctl_fs_info_args is 1024 bytes;
    # max_id/num_devices precede the 16-byte filesystem UUID. This ioctl reads
    # metadata through an O_RDONLY directory descriptor and changes no flags.
    require(
        snapshot_ioctl.capabilities()["available"],
        "SOURCE_MEDIA_UNKNOWN",
        "Btrfs strict inspection needs a qualified ioctl ABI",
    )
    descriptor = os.open(
        path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        result = bytearray(BTRFS_FS_INFO_SIZE)
        fcntl.ioctl(descriptor, BTRFS_IOC_FS_INFO, result, True)
        _maximum, count = struct.unpack_from("=QQ", result)
        require(
            1 <= count <= MAX_DOMAINS,
            "SOURCE_MEDIA_UNKNOWN",
            "Btrfs device membership exceeds its bound",
        )
        ident = str(uuid.UUID(bytes=bytes(result[16:32])))
        members = list(
            itertools.islice(
                (sys_root / "fs" / "btrfs" / ident / "devices").iterdir(), MAX_DOMAINS + 1
            )
        )
        require(
            len(members) == count,
            "SOURCE_MEDIA_UNKNOWN",
            "Btrfs native membership and sysfs disagree; missing or replacing devices cannot establish separation",
        )
        backing = set()
        for member in members:
            backing.update(_linux_backing(_bounded_text(member / "dev"), sys_root=sys_root))
        require(
            1 <= len(backing) <= MAX_DOMAINS,
            "SOURCE_MEDIA_UNKNOWN",
            "Btrfs backing domains exceed their bound",
        )
        again = bytearray(BTRFS_FS_INFO_SIZE)
        fcntl.ioctl(descriptor, BTRFS_IOC_FS_INFO, again, True)
        require(
            bytes(again[:32]) == bytes(result[:32]),
            "SOURCE_MEDIA_CHANGED",
            "Btrfs membership changed during inspection",
        )
        return "btrfs:" + ident, sorted(backing)
    finally:
        os.close(descriptor)


def _darwin_info(target):
    executable = shutil.which("diskutil")
    require(
        executable is not None,
        "SOURCE_MEDIA_UNKNOWN",
        "diskutil is unavailable for native backing inspection",
    )
    value = plistlib.loads(
        native_storage._query([executable, "info", "-plist", target]).encode("utf-8")
    )
    require(
        isinstance(value, dict), "SOURCE_MEDIA_UNKNOWN", "Native disk information is not an object"
    )
    return value


def _darwin_backing(facts, pool):
    device = facts.get("source")
    require(
        isinstance(device, str)
        and re.fullmatch(r"/dev/disk[0-9]+(?:s[0-9]+)*", device) is not None,
        "SOURCE_MEDIA_UNKNOWN",
        "A native mounted disk was not observed",
    )
    info = _darwin_info(device)
    require(
        "/dev/" + str(info.get("DeviceIdentifier")) == device,
        "SOURCE_MEDIA_CHANGED",
        "Native mounted disk identity changed",
    )
    selected = (
        pool.get("physical_stores")
        if str(facts.get("driver", "")).lower() == "apfs"
        else [info.get("DeviceIdentifier")]
    )
    require(
        isinstance(selected, list) and 1 <= len(selected) <= MAX_DOMAINS,
        "SOURCE_MEDIA_UNKNOWN",
        "Native physical-store identity is unavailable",
    )
    result = set()
    for name in selected:
        require(
            isinstance(name, str) and re.fullmatch(r"disk[0-9]+(?:s[0-9]+)*", name) is not None,
            "SOURCE_MEDIA_UNKNOWN",
            "Invalid native physical-store identity",
        )
        item = info if name == info.get("DeviceIdentifier") else _darwin_info("/dev/" + name)
        require(
            item.get("DeviceIdentifier") == name,
            "SOURCE_MEDIA_CHANGED",
            "Native physical-store identity changed",
        )
        # diskutil's machine-readable key is WholeDisk; its human-readable
        # label is Whole. Missing topology stays unknown, never independent.
        require(
            type(item.get("WholeDisk")) is bool,
            "SOURCE_MEDIA_UNKNOWN",
            "Native whole-disk status was not observed",
        )
        whole = (
            item.get("DeviceIdentifier")
            if item.get("WholeDisk") is True
            else item.get("ParentWholeDisk")
        )
        require(
            isinstance(whole, str) and re.fullmatch(r"disk[0-9]+", whole) is not None,
            "SOURCE_MEDIA_UNKNOWN",
            "Native containing disk was not observed",
        )
        parent = item if item.get("WholeDisk") is True else _darwin_info("/dev/" + whole)
        require(
            type(parent.get("WholeDisk")) is bool,
            "SOURCE_MEDIA_UNKNOWN",
            "Containing whole-disk status was not observed",
        )
        require(
            parent.get("DeviceIdentifier") == whole and parent.get("WholeDisk") is True,
            "SOURCE_MEDIA_CHANGED",
            "Containing disk observations disagree",
        )
        require(
            parent.get("VirtualOrPhysical") == "Physical",
            "SOURCE_MEDIA_UNKNOWN",
            "Virtual disk backing is not established by this observer",
        )
        result.add("darwin-disk:" + whole)
    return sorted(result)


def observe(path, *, device=False):
    """Return material identity or refuse; no writes, probing or device discovery."""
    requested = no_links(Path(path), missing_ok=not device)
    if device:
        value = requested.lstat()
        require(
            sys.platform.startswith("linux") and stat.S_ISCHR(value.st_mode),
            "SOURCE_MEDIA_UNKNOWN",
            "Strict device separation is available only for an identified Linux tape device",
        )
        number = "%s:%s" % (os.major(value.st_rdev), os.minor(value.st_rdev))
        try:
            node = (Path("/sys/dev/char") / number).resolve(strict=True)
        except OSError as exc:
            raise Problem(
                "SOURCE_MEDIA_UNKNOWN",
                "The selected tape device has no observable native identity",
                path=str(requested),
            ) from exc
        require(
            "scsi_tape" in node.parts and re.fullmatch(r"n?st[0-9]+[lma]?", node.name) is not None,
            "SOURCE_MEDIA_UNKNOWN",
            "The selected character device is not an observed Linux tape device",
        )
        return {
            "platform": sys.platform,
            "volume": "linux-tape:" + number,
            "backing": ["linux-tape:" + number],
            "pool": None,
            "driver": "st",
            "kind": "tape",
            "node": root_identity(requested),
        }
    ancestor = requested
    while not ancestor.exists():
        require(ancestor != ancestor.parent, "SOURCE_MEDIA_UNKNOWN", "No existing storage ancestor")
        ancestor = ancestor.parent
    if not ancestor.is_dir():
        ancestor = ancestor.parent
    before = root_identity(ancestor)
    try:
        facts = recovery.filesystem_facts(ancestor)
        driver = str(facts.get("driver") or "").lower()
        require(
            not facts.get("network"),
            "SOURCE_MEDIA_UNKNOWN",
            "Network backing separation is not established by this observer",
        )
        volume = facts.get("volume_id")
        pool = native_storage.allocation_pool(ancestor, facts)
        pool_id = pool.get("accounting_id") or pool.get("id")
        require(
            driver not in ("apfs", "zfs") or pool.get("state") == "OBSERVED" and pool_id,
            "SOURCE_MEDIA_UNKNOWN",
            "Required shared-pool identity is unavailable",
        )
        if sys.platform.startswith("linux"):
            require(
                driver != "zfs",
                "SOURCE_MEDIA_UNKNOWN",
                "Strict backing separation for ZFS needs a qualified device-membership observer",
            )
            if driver == "btrfs":
                volume, backing = _btrfs_backing(ancestor)
            else:
                backing = _linux_backing(volume)
        elif os.name == "nt":
            volume, backing = _windows_backing(facts)
        elif sys.platform == "darwin":
            backing = _darwin_backing(facts, pool)
        else:
            raise Problem(
                "SOURCE_MEDIA_UNKNOWN", "No qualified native backing observer on this host"
            )
        require(
            isinstance(volume, str) and bool(volume) and backing,
            "SOURCE_MEDIA_UNKNOWN",
            "Required volume or backing identity is unavailable",
        )
        require(
            root_identity(no_links(ancestor)) == before,
            "SOURCE_MEDIA_CHANGED",
            "Storage identity changed during inspection",
        )
        return {
            "platform": sys.platform,
            "volume": volume,
            "backing": backing,
            "pool": pool_id,
            "driver": driver,
            "kind": "filesystem",
            "node": before,
        }
    except Problem as exc:
        if exc.code in ("SOURCE_MEDIA_UNKNOWN", "SOURCE_MEDIA_CHANGED"):
            raise
        raise Problem(
            "SOURCE_MEDIA_UNKNOWN",
            "Native source-media observation did not complete",
            path=str(requested),
            reason=exc.record(),
        ) from exc
    except (OSError, ValueError, TypeError) as exc:
        raise Problem(
            "SOURCE_MEDIA_UNKNOWN",
            "Cannot establish native source-media separation",
            path=str(requested),
            reason=str(exc),
        ) from exc
