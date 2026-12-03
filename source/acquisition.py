"""Explicit, bounded Everything readiness observations without coverage claims."""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from .tooling import run_tool
from .util import Problem, now, require


def everything(es="", instance="1.5a", root=None, timeout=5, progress=None):
    """Probe only after an explicit check or indexed scan was requested.

    ES version/IPC replies do not expose a complete per-root index coverage or
    freshness certificate. In particular, a successful query cannot reveal an
    omitted file. Unknown evidence remains unknown in the returned record.
    """
    require(
        isinstance(es, str) and isinstance(instance, str),
        "EVERYTHING_ARGUMENT",
        "Executable and instance must be strings",
    )
    require(
        type(timeout) in (int, float) and 0 < timeout <= 30,
        "TIMEOUT",
        "A readiness check must finish within 30 seconds per query",
    )
    record = {
        "format": "ArchivistAcquisitionReadiness/1",
        "observed_at": now(),
        "provider": "everything",
        "enabled_by_check": False,
        "instance": instance,
        "root": str(root) if root is not None else None,
        "queries": [],
        "root_online": None,
        "ipc": "unknown",
        "database_loaded": "unknown",
        "indexed_fields": "unknown",
        "coverage": "unknown",
        "freshness": "unknown",
        "exclusions": "unknown",
        "complete": False,
        "limitations": [
            "ES does not certify root coverage, exclusion policy or freshness.",
            "A database-loaded state would not prove a complete current inventory.",
        ],
    }
    if sys.platform != "win32":
        return {**record, "status": "UNSUPPORTED", "reason": "Live Everything requires Windows"}
    executable = es or shutil.which("es.exe")
    record["executable"] = executable
    if not executable or not Path(executable).is_file():
        return {**record, "status": "UNAVAILABLE", "reason": "Configured es.exe was not found"}
    prefix = [str(executable)] + (["-instance", instance] if instance else [])
    try:
        for name, argv in (
            ("es", [str(executable), "-version"]),
            ("everything", prefix + ["-get-everything-version"]),
        ):
            result = run_tool(argv, timeout=timeout, output_limit=16384, progress=progress)
            record["queries"].append(result.record())
            text = result.stdout + "\n" + result.stderr
            match = re.search(r"\b(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?\b", text)
            if result.returncode != 0 or match is None:
                return {**record, "status": "ERROR", "reason": name + " version query failed"}
            version = tuple(int(part or 0) for part in match.groups())
            record[name + "_version"] = list(version)
            if name == "everything":
                record["ipc"] = "available"
                if version[:2] < (1, 5):
                    return {
                        **record,
                        "status": "UNSUPPORTED",
                        "reason": "Everything 1.5 or newer is required",
                    }
        if root is not None:
            record["root_online"] = Path(root).is_dir()
            if not record["root_online"]:
                return {
                    **record,
                    "status": "UNAVAILABLE",
                    "reason": "Selected source directory is offline or inaccessible",
                }
            # A bounded successful search is useful IPC evidence, not a coverage test.
            result = run_tool(
                prefix
                + [
                    "-timeout",
                    str(int(timeout * 1000)),
                    "-n",
                    "1",
                    "-no-pause",
                    "-no-highlight",
                    "-path",
                    str(root),
                ],
                timeout=timeout + 1,
                output_limit=16384,
                progress=progress,
            )
            record["queries"].append(result.record())
            if result.returncode != 0:
                return {**record, "status": "ERROR", "reason": "Selected-root IPC query failed"}
            record["root_query"] = "answered"
        return {**record, "status": "AVAILABLE_WITH_UNPROVEN_COVERAGE"}
    except Problem as exc:
        if exc.code == "CANCELLED":
            raise
        return {**record, "status": "ERROR", "error": exc.record(), "reason": str(exc)}
    except OSError as exc:
        return {**record, "status": "ERROR", "reason": str(exc)}
