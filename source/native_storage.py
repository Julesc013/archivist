"""Bounded read-only allocation-pool observations for one mounted filesystem.

Native volume facts remain the authorization identity. Pool facts only constrain
capacity accounting; neither a pool UUID nor a volume UUID proves independent
physical storage. Missing tools/fields remain unknown; aggregate consumers must
not treat unknown pool identity as independent of an observed sibling.
"""

from __future__ import annotations

import plistlib
import re
import shutil
import sys

from .tooling import run_tool
from .util import Problem


def _integer(value):
    if type(value) is int and 0 <= value < 2**63:
        return value
    if isinstance(value, str) and value.isdecimal():
        number = int(value)
        if number < 2**63:
            return number
    return None


def _query(argv):
    result = run_tool(argv, timeout=3, output_limit=1024 * 1024)
    if result.returncode != 0 or result.truncated:
        raise ValueError("Native allocation-pool query failed or exceeded its output bound")
    return result.stdout


def _apfs(path):
    executable = shutil.which("diskutil")
    if executable is None:
        raise ValueError("diskutil is unavailable for APFS container inspection")
    info = plistlib.loads(_query([executable, "info", "-plist", str(path)]).encode("utf-8"))
    if not isinstance(info, dict):
        raise ValueError("APFS volume information is not a dictionary")
    reference = info.get("APFSContainerReference")
    if not isinstance(reference, str) or re.fullmatch(r"(?:/dev/)?disk[0-9]+", reference) is None:
        raise ValueError("APFS container reference was not observed")
    reference = reference[5:] if reference.startswith("/dev/") else reference
    device = info.get("DeviceIdentifier")
    if not isinstance(device, str) or re.fullmatch(r"disk[0-9]+s[0-9]+", device) is None:
        raise ValueError("APFS volume device identifier was not observed")
    data = plistlib.loads(_query([executable, "apfs", "list", "-plist", reference]).encode("utf-8"))
    containers = data.get("Containers") if isinstance(data, dict) else None
    if not isinstance(containers, list) or len(containers) > 256:
        raise ValueError("APFS container list is unavailable or unbounded")
    matching = [
        item
        for item in containers
        if isinstance(item, dict) and item.get("ContainerReference") == reference
    ]
    if len(matching) != 1:
        raise ValueError("APFS volume/container observations disagree")
    container = matching[0]
    ident = container.get("APFSContainerUUID")
    if (
        not isinstance(ident, str)
        or re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", ident) is None
    ):
        raise ValueError("APFS container UUID was not observed")
    volumes = container.get("Volumes", [])
    if not isinstance(volumes, list) or len(volumes) > 65536:
        raise ValueError("APFS volume list is unavailable or unbounded")
    selected = [
        item
        for item in volumes
        if isinstance(item, dict) and item.get("DeviceIdentifier") == device
    ]
    if len(selected) != 1:
        raise ValueError("The requested APFS volume was not identified inside its container")
    volume = selected[0]
    quota, used = _integer(volume.get("CapacityQuota")), _integer(volume.get("CapacityInUse"))
    available = _integer(container.get("CapacityFree"))
    if quota and used is not None:
        available = (
            min(available, max(0, quota - used)) if available is not None else max(0, quota - used)
        )
    return {
        "id": "apfs:" + ident.lower(),
        "state": "OBSERVED",
        "basis": "diskutil-explicit-volume-and-container-plists",
        "shared": True,
        "available_bytes": available,
        "constraints": {
            "volume_quota_bytes": quota,
            "volume_reserve_bytes": _integer(volume.get("CapacityReserve")),
            "container_free_bytes": _integer(container.get("CapacityFree")),
        },
        "issues": [],
    }


def _zfs(facts):
    dataset = facts.get("source")
    if (
        not isinstance(dataset, str)
        or len(dataset) > 4096
        or re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_.:-]*(?:/[A-Za-z0-9_.:-]+)*(?:@[A-Za-z0-9_.:-]+)?", dataset
        )
        is None
    ):
        raise ValueError("A bounded native ZFS dataset name was not observed")
    pool = dataset.split("/", 1)[0].split("@", 1)[0]
    result = {
        "id": "zfs-name:" + pool,
        # A tool failure may remove GUID enrichment on just one sibling.
        # Native pool names are unique in this host namespace and therefore
        # remain the stable accounting key across optional query outcomes.
        "accounting_id": "zfs-name:" + pool,
        "state": "OBSERVED",
        "basis": "native-mounted-dataset-pool-name",
        "shared": True,
        "available_bytes": None,
        "constraints": {},
        "issues": [],
    }
    zfs, zpool = shutil.which("zfs"), shutil.which("zpool")
    if zpool:
        try:
            guid = _query([zpool, "get", "-H", "-p", "-o", "value", "guid", pool]).strip()
            if not guid.isdecimal() or len(guid) > 20:
                raise ValueError("ZFS pool GUID was not observed")
            result.update(id="zfs-guid:" + guid, basis="zpool-guid-for-native-mounted-dataset")
        except (OSError, ValueError, Problem) as exc:
            result["issues"].append(str(exc))
    if zfs:
        try:
            properties = _query(
                [
                    zfs,
                    "get",
                    "-H",
                    "-p",
                    "-o",
                    "property,value",
                    "available,quota,refquota,reservation,refreservation",
                    dataset,
                ]
            )
            for line in properties.splitlines():
                pair = line.split("\t")
                if len(pair) == 2 and pair[0] in (
                    "available",
                    "quota",
                    "refquota",
                    "reservation",
                    "refreservation",
                ):
                    result["constraints"][pair[0] + "_bytes"] = _integer(pair[1])
            result["available_bytes"] = result["constraints"].get("available_bytes")
        except (OSError, ValueError, Problem) as exc:
            result["issues"].append(str(exc))
    return result


def allocation_pool(path, facts, *, platform_name=None):
    driver = str(facts.get("driver") or "").lower()
    shared = driver in ("apfs", "zfs")
    result = {
        "id": None,
        "state": "UNKNOWN",
        "basis": "not-observed",
        "shared": True if shared else None,
        "available_bytes": None,
        "constraints": {},
        "issues": [],
    }
    try:
        if driver == "apfs":
            if (platform_name or sys.platform) != "darwin":
                raise ValueError("No native APFS container observer on this host")
            return _apfs(path)
        if driver == "zfs":
            return _zfs(facts)
    except (OSError, ValueError, TypeError, plistlib.InvalidFileException, Problem) as exc:
        result["issues"].append(str(exc))
    return result
