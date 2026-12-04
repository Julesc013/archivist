"""Auditable Linux Btrfs deletion bound to inherited filesystem descriptors.

The CLI's delete-by-id implementation resolves and reopens a pathname. This
small boundary uses the documented kernel API so a pathname replacement cannot
redirect deletion to another filesystem. Native qualification compiles a C
oracle against linux/btrfs.h and checks every number, size and offset below.

References:
https://btrfs.readthedocs.io/en/stable/btrfs-ioctl.html
https://github.com/torvalds/linux/blob/master/include/uapi/linux/btrfs.h

The initial qualified ABI is Linux x86-64, little endian, kernel 5.7 or newer.
Unsupported platforms are refused before snapshot creation; no path fallback.
"""

from __future__ import annotations

import json
import os
import re
import struct
import sys
import uuid
from pathlib import Path

from .tooling import run_tool
from .util import canonical, no_links, require


ABI = {
    "destroy": 0x5000943F,
    "sync": 0x9408,
    "fs_info": 0x8400941F,
    "subvolume_info": 0x81F8943C,
    "subvolume_flags": 0x80089419,
    "vol_args_size": 4096,
    "fs_info_size": 1024,
    "subvolume_info_size": 504,
    "subvolume_flags_size": 8,
    "flags_offset": 16,
    "subvolume_id_offset": 56,
    "fsid_offset": 16,
    "snapshot_id_offset": 0,
    "snapshot_generation_offset": 280,
    "snapshot_uuid_offset": 296,
    "snapshot_parent_uuid_offset": 312,
    "spec_by_id": 16,
    "read_only": 2,
}

# This isolated child owns only the explicitly inherited descriptors. No path
# lookup occurs between the identity checks and the deletion/sync ioctls.
WORKER = r"""
import fcntl, json, os, struct, sys, uuid
configuration = json.loads(sys.argv[1])
abi = configuration['abi']
expected = configuration['expected']
directory = int(sys.argv[2])
snapshot = int(sys.argv[3])
mode = sys.argv[4]

def check(condition, message):
    if not condition:
        raise RuntimeError(message)

def filesystem(descriptor):
    data = bytearray(abi['fs_info_size'])
    fcntl.ioctl(descriptor, abi['fs_info'], data, True)
    offset = abi['fsid_offset']
    return str(uuid.UUID(bytes=bytes(data[offset:offset + 16])))

check(mode in ('delete', 'sync'), 'Invalid snapshot operation')
check(str(os.fstat(directory).st_ino) == expected['container_inode'], 'Container identity changed')
check(filesystem(directory) == expected['filesystem_uuid'], 'Filesystem identity changed')
if mode == 'delete':
    check(snapshot >= 0, 'Snapshot descriptor is missing')
    check(filesystem(snapshot) == expected['filesystem_uuid'], 'Snapshot filesystem changed')
    data = bytearray(abi['subvolume_info_size'])
    fcntl.ioctl(snapshot, abi['subvolume_info'], data, True)
    integer = lambda key: struct.unpack_from('=Q', data, abi[key])[0]
    identity = lambda key: str(uuid.UUID(bytes=bytes(data[abi[key]:abi[key] + 16])))
    identifier = integer('snapshot_id_offset')
    check(identifier == expected['subvolume_id'] and identifier != expected['source_id'], 'Snapshot id changed')
    check(identity('snapshot_uuid_offset') == expected['snapshot_uuid'], 'Snapshot UUID changed')
    check(identity('snapshot_parent_uuid_offset') == expected['source_uuid'], 'Snapshot parent changed')
    check(integer('snapshot_generation_offset') == expected['generation'], 'Snapshot generation changed')
    # GET_SUBVOL_INFO exposes root-item flags, not BTRFS_SUBVOL_* ioctl flags.
    # Read the public flags on the same pinned FD; the readonly bit differs.
    flags = bytearray(abi['subvolume_flags_size'])
    fcntl.ioctl(snapshot, abi['subvolume_flags'], flags, True)
    check(struct.unpack_from('=Q', flags)[0] & abi['read_only'], 'Snapshot is writable')
    arguments = bytearray(abi['vol_args_size'])
    struct.pack_into('=Q', arguments, abi['flags_offset'], abi['spec_by_id'])
    struct.pack_into('=Q', arguments, abi['subvolume_id_offset'], identifier)
    fcntl.ioctl(directory, abi['destroy'], arguments, True)
fcntl.ioctl(directory, abi['sync'])
print(json.dumps({'state': 'REMOVED_AND_SYNCED' if mode == 'delete' else 'SYNCED',
                  'filesystem_uuid': expected['filesystem_uuid'],
                  'subvolume_id': expected.get('subvolume_id')}))
"""


def capabilities():
    try:
        observed = os.uname()
        release, machine = observed.release, observed.machine.lower()
    except (AttributeError, OSError):
        release, machine = "unknown", "unknown"
    match = re.match(r"(\d+)\.(\d+)", release)
    kernel = tuple(map(int, match.groups())) if match else None
    available = (
        sys.platform.startswith("linux")
        and machine in ("x86_64", "amd64")
        and sys.byteorder == "little"
        and struct.calcsize("P") == 8
        and kernel is not None
        and kernel >= (5, 7)
        and bool(getattr(os, "O_NOFOLLOW", 0))
        and bool(getattr(os, "O_DIRECTORY", 0))
    )
    return {
        "available": available,
        "method": "pinned-fd-subvolume-id-and-filesystem-sync",
        "kernel_release": release,
        "machine": machine,
        "reason": None
        if available
        else "Safe snapshot deletion requires the qualified Linux x86-64 ABI and kernel 5.7+",
    }


def require_available():
    result = capabilities()
    require(
        result["available"],
        "SNAPSHOT_CLEANUP_UNSUPPORTED",
        result["reason"] or "Unsupported snapshot cleanup",
    )
    return result


def remove(record, progress=None, *, sync_only=False):
    """Delete only the checked snapshot id, then wait for filesystem sync.

    sync_only finishes durability after interruption where the owned snapshot
    name is already absent. It does not request another deletion.
    """
    require_available()
    container = no_links(Path(record["container"]))
    snapshot = record.get("snapshot_identity")
    expected = {
        "container_inode": record["container_identity"]["inode"],
        "filesystem_uuid": str(uuid.UUID(record["filesystem_uuid"])),
    }
    if not sync_only:
        require(
            isinstance(snapshot, dict),
            "SNAPSHOT_IDENTITY",
            "Snapshot deletion requires captured identity",
        )
        source = record["source_identity"]
        for item in (
            snapshot.get("subvolume_id"),
            source.get("subvolume_id"),
            snapshot.get("generation"),
        ):
            require(
                type(item) is int and 0 <= item < 2**64,
                "SNAPSHOT_IDENTITY",
                "Invalid native snapshot identifier",
            )
        require(
            snapshot["subvolume_id"] >= 256 and snapshot["subvolume_id"] != source["subvolume_id"],
            "SNAPSHOT_IDENTITY",
            "Snapshot deletion cannot target its source or a reserved id",
        )
        expected.update(
            subvolume_id=snapshot["subvolume_id"],
            source_id=source["subvolume_id"],
            generation=snapshot["generation"],
            snapshot_uuid=str(uuid.UUID(snapshot["uuid"])),
            source_uuid=str(uuid.UUID(source["uuid"])),
        )
        require(
            expected["snapshot_uuid"] != expected["source_uuid"],
            "SNAPSHOT_IDENTITY",
            "Snapshot deletion cannot target its source UUID",
        )
    directory = os.open(container, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    snapshot_descriptor = None
    try:
        require(
            str(os.fstat(directory).st_ino) == expected["container_inode"],
            "SNAPSHOT_CHANGED",
            "Snapshot container identity changed before deletion",
        )
        if not sync_only:
            snapshot_descriptor = os.open(
                "root", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
        inherited = (
            (directory,) if snapshot_descriptor is None else (directory, snapshot_descriptor)
        )
        result = run_tool(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                WORKER,
                canonical({"abi": ABI, "expected": expected}).decode("ascii"),
                str(directory),
                str(snapshot_descriptor if snapshot_descriptor is not None else -1),
                "sync" if sync_only else "delete",
            ],
            pass_fds=inherited,
            timeout=300,
            progress=progress,
            output_limit=65536,
            write_targets=(directory,),
        )
        require(
            result.returncode == 0,
            "SNAPSHOT_REMOVE",
            "Identity-bound snapshot deletion or durability sync failed; ownership evidence was retained",
            tool_result=result.record(),
        )
        evidence = json.loads(result.stdout)
        require(
            evidence.get("state") == ("SYNCED" if sync_only else "REMOVED_AND_SYNCED"),
            "SNAPSHOT_REMOVE",
            "Native cleanup returned incomplete evidence",
        )
        return result
    finally:
        if snapshot_descriptor is not None:
            os.close(snapshot_descriptor)
        os.close(directory)
