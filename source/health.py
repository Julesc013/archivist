"""Optional, explicit media observations with a narrow non-mutating command set.

TapeAlert reads can clear alerts. They are deliberately absent from this adapter;
smartctl before 7.3 is refused because even a single --health read cleared them.
No self-test, mode change, cache flush, formatting or automatic device discovery
is performed. A successful observation is not a prediction of media reliability.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from typing import Optional

from .tooling import run_tool
from . import native_command_recipes
from .util import Problem, digest, now, require


def _capability(tool: str, progress=None) -> dict:
    require(tool in ("smartctl", "sg_logs"), "HEALTH_TOOL", "Choose smartctl or sg_logs")
    if progress:
        progress.check()
    path = shutil.which(tool)
    base = {"tool": tool, "path": path, "tape_alert_read": False}
    if not path:
        return {**base, "status": "UNAVAILABLE", "reason": "Optional executable is not installed"}
    try:
        result = run_tool(
            native_command_recipes.version(path), timeout=5, progress=progress, output_limit=16384
        )
    except Problem as exc:
        if exc.code in ("CANCELLED", "PAUSED"):
            raise
        return {**base, "status": "ERROR", "error": exc.record()}
    text = result.stdout + "\n" + result.stderr
    match = re.search(r"smartctl\s+(\d+)\.(\d+)", text) if tool == "smartctl" else None
    version = [int(match[1]), int(match[2])] if match else None
    base.update(version=version, version_evidence=result.record())
    if result.returncode != 0:
        return {**base, "status": "ERROR", "reason": "Version query failed"}
    if tool == "smartctl" and (version is None or tuple(version) < (7, 3)):
        return {
            **base,
            "status": "UNSUPPORTED",
            "reason": "smartctl 7.3+ is required to avoid implicit clearing of TapeAlert",
        }
    return {**base, "status": "AVAILABLE"}


def capabilities(progress=None) -> dict:
    """Check tools only; never query a device as a side effect of diagnostics."""
    return {name: _capability(name, progress) for name in ("smartctl", "sg_logs")}


def _device_node(device):
    # Tool-specific addresses and Windows device names are not POSIX files.
    if os.name != "posix" or not device.startswith("/dev/"):
        return None
    try:
        node = os.stat(device)
    except OSError as exc:
        # Keep unavailable-tool diagnostics usable. A newly present node
        # must not silently inherit a request for a missing path.
        return digest({"device": device, "unobserved": exc.errno})
    return digest([device, node.st_dev, node.st_ino, node.st_rdev, node.st_ctime_ns])


def bind_device(device, expected=None):
    """Observe only the selected path. This cannot identify media inside the drive."""
    require(
        isinstance(device, str)
        and 0 < len(device) <= 4096
        and not device.startswith("-")
        and not any(ord(char) < 32 for char in device),
        "HEALTH_DEVICE",
        "Specify one device path without control characters or options",
    )
    current = _device_node(device)
    require(
        expected is None or expected == current,
        "HEALTH_CHANGED",
        "The device path changed. Check the intended drive and submit a new health query.",
    )
    return current


def inspect(
    device: str,
    tool: str = "smartctl",
    tape: bool = False,
    timeout: float = 15,
    progress=None,
    device_type: Optional[str] = None,
    expected_node: Optional[str] = None,
) -> dict:
    """Observe one explicitly named device and return bounded raw evidence.

    Smartctl status is a bitmask, not a conventional success/failure integer.
    Tape statistics and sg_logs text are retained without inventing a generic
    health verdict. Commands can wake devices; they do not write user data or
    request configuration changes. The caller retains this returned observation.
    """
    if progress:
        progress.check()
    expected_node = bind_device(device, expected_node)
    require(type(tape) is bool, "HEALTH_ARGUMENT", "tape must be a boolean")
    require(
        type(timeout) in (int, float) and 0 < timeout <= 120,
        "HEALTH_TIMEOUT",
        "Health-query timeout must be positive and at most 120 seconds",
    )
    require(
        device_type is None
        or (
            tool == "smartctl"
            and isinstance(device_type, str)
            and bool(re.fullmatch(r"[A-Za-z0-9_,/+.-]{1,80}", device_type))
        ),
        "HEALTH_DEVICE_TYPE",
        "Device type is a single smartctl type, not additional command options",
    )
    capability = _capability(tool, progress)
    record = {
        "format": "ArchivistHealthObservation/1",
        "observed_at": now(),
        "device": device,
        "tool": tool,
        "tape": tape,
        "capability": capability,
        "tape_alert_read": False,
        "data_write_requested": False,
        "health_passed": None,
        "warnings": [],
    }
    if capability["status"] != "AVAILABLE":
        return {**record, "status": capability["status"]}
    executable = capability["path"]
    argv = native_command_recipes.device_observation(executable, tool, device, tape, device_type)
    if expected_node is not None:
        bind_device(device, expected_node)
    try:
        result = run_tool(argv, timeout=timeout, progress=progress, output_limit=262144)
    except Problem as exc:
        if exc.code in ("CANCELLED", "PAUSED"):
            raise
        return {**record, "status": "ERROR", "error": exc.record()}
    if expected_node is not None:
        bind_device(device, expected_node)
    record["evidence"] = result.record()
    if tool == "sg_logs":
        return {
            **record,
            "status": "OBSERVED" if result.returncode == 0 else "ERROR",
            "interpretation": "Raw log observation; no overall health verdict inferred",
        }
    try:
        data = json.loads(result.stdout)
        require(isinstance(data, dict), "HEALTH_JSON", "Expected a smartctl JSON object")
        reported = data.get("smartctl", {}).get("exit_status", result.returncode)
        require(
            type(reported) is int and reported == result.returncode and 0 <= reported <= 255,
            "HEALTH_STATUS",
            "smartctl JSON and process status disagree",
        )
        status = data.get("smart_status", {}).get("passed")
        require(status is None or type(status) is bool, "HEALTH_JSON", "Invalid SMART health field")
    except (ValueError, AttributeError, Problem) as exc:
        return {
            **record,
            "status": "ERROR",
            "reason": "Invalid smartctl response",
            "error": str(exc),
        }
    record["identity"] = {
        key: data.get(key)
        for key in ("model_name", "model_family", "serial_number", "firmware_version", "device")
        if key in data
    }
    record["health_passed"] = status
    record["status_bits"] = [i for i in range(8) if reported & (1 << i)]
    if reported & 7:
        record["warnings"].append("One or more commands failed; observation may be incomplete")
        record["status"] = "ERROR"
    elif reported & 248 or status is False:
        record["warnings"].append(
            "Device reports a health condition or recorded error; inspect raw evidence"
        )
        record["status"] = "WARNING"
    else:
        record["status"] = "OBSERVED"
    if tape:
        record["warnings"].append(
            "TapeAlert was not read because fetching it can clear pending alerts"
        )
    return record
