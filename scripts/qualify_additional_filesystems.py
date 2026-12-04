#!/usr/bin/env python3
"""Probe and exercise additional Linux formats without weakening the core gate.

Available ext2/ext3/F2FS/Linux JFS cells run the ordinary-user owned-image
workflow. Original HFS is a read-only logical-file source cell. An unavailable
formatter or kernel driver is explicitly UNAVAILABLE, never a passing test.
No existing device, volume or directory may be supplied as a format target.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from archivist import __version__
from archivist.compat import platform_description
from archivist.util import Problem, no_links, now, require
from scripts import qualify_filesystems as fixture


DRIVERS = {
    "ext2": ("ext2", "ext4"),
    "ext3": ("ext4",),
    "f2fs": ("f2fs",),
    "jfs": ("jfs",),
    "hfs": ("hfs",),
}


def source_identity():
    """Measure the tracked checkout; a supplied CI identity is not an observation."""
    head = fixture.command(["git", "-C", str(ROOT), "rev-parse", "HEAD"], timeout=10).stdout.strip()
    tree = fixture.command(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD^{tree}"], timeout=10
    ).stdout.strip()
    status = fixture.command(
        ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"], timeout=10
    ).stdout
    require(
        re.fullmatch(r"[0-9a-f]{40}", head) and re.fullmatch(r"[0-9a-f]{40}", tree),
        "FIXTURE_SOURCE",
        "Source commit and tree must be exact measured Git identities",
    )
    return {"source_head_sha": head, "source_tree_sha": tree, "source_dirty": bool(status.strip())}


def kernel_filesystems():
    with open("/proc/filesystems", "r", encoding="ascii") as stream:
        data = stream.read(65537)
    require(len(data) <= 65536, "FIXTURE_KERNEL", "Kernel filesystem list is oversized")
    return {line.split()[-1] for line in data.splitlines() if line.split()}


def availability(name):
    require(name in DRIVERS, "FIXTURE_FORMAT", "Unknown additional filesystem cell")
    row = {"state": "UNAVAILABLE", "tools": {}, "kernel_loads": []}
    if not sys.platform.startswith("linux") or not (0 < os.geteuid() == os.getuid()):
        row["reason"] = "Requires Linux with an ordinary user and bounded sudo mount access"
        return row
    for tool in (fixture.FORMATTERS[name][0], "zstd", "blkid", "modprobe", "sudo"):
        row["tools"][tool] = shutil.which(tool)
    missing = [tool for tool, path in row["tools"].items() if not path]
    if missing:
        row["reason"] = "Missing tools: " + ", ".join(missing)
        return row
    if name == "hfs":
        state = no_links(Path.home()) / ".hcwd"
        if state.exists() or state.is_symlink():
            row["reason"] = "Existing hfsutils state is preserved; this fixture needs a fresh .hcwd"
            return row
    observed = kernel_filesystems()
    row["kernel_filesystems_before"] = sorted(observed)
    for driver in DRIVERS[name]:
        if driver not in observed:
            result = fixture.elevated(["modprobe", driver], timeout=10, allow_failure=True)
            row["kernel_loads"].append(result.record())
            observed = kernel_filesystems()
        if driver in observed:
            row["state"], row["driver"] = "AVAILABLE", driver
            return row
    row["reason"] = "No available kernel driver for " + name
    return row


def qualify(parent):
    report = {
        "format": "ArchivistAdditionalFilesystems/1",
        "created_utc": now(),
        "product_version": __version__,
        "source_commit": os.environ.get("GITHUB_SHA"),
        "platform": platform_description(),
        "python": sys.version,
        "required_core_formats_unchanged": list(fixture.FORMATS),
        "physical_media_qualification": "NOT_PERFORMED",
        "native_aix_solaris_qualification": "NOT_PERFORMED",
        "cells": [],
        "qualified_formats": [],
        "unavailable_formats": [],
        "failed_formats": [],
        "state": "NOT_QUALIFIED",
        "success": False,
        "source_unchanged_during_run": False,
    }
    try:
        before = source_identity()
        report.update(before)
        report["source_commit"] = report["source_commit"] or before["source_head_sha"]
        require(
            before["source_dirty"] is False
            and before["source_head_sha"] == report["source_commit"],
            "FIXTURE_SOURCE",
            "Qualification requires the exact clean source commit declared by CI",
        )
    except Exception as exc:
        report["state"] = "FAIL"
        report["source_error"] = (
            exc.record()
            if isinstance(exc, Problem)
            else {"type": type(exc).__name__, "message": str(exc)}
        )
        return report
    for name in fixture.ADDITIONAL_FORMATS:
        row = {"format": name, "state": "FAIL"}
        report["cells"].append(row)
        try:
            probe = availability(name)
            row["availability"] = probe
            if probe["state"] != "AVAILABLE":
                row["state"] = "UNAVAILABLE"
                report["unavailable_formats"].append(name)
                continue
            result = fixture.qualify(parent, formats=(name,))
            row["qualification"] = result
            if (
                result["state"] == "PASS"
                and result["success"] is True
                and result["cleanup_complete"] is True
                and result.get("cleanup_errors", []) == []
            ):
                row["state"] = "PASS"
                report["qualified_formats"].append(name)
            else:
                row["state"] = "FAIL"
                report["failed_formats"].append(name)
        except Exception as exc:
            row["error"] = (
                exc.record()
                if isinstance(exc, Problem)
                else {"type": type(exc).__name__, "message": str(exc)}
            )
            report["failed_formats"].append(name)
    if report["failed_formats"]:
        report["state"] = "FAIL"
    elif report["unavailable_formats"]:
        report["state"] = "PARTIAL" if report["qualified_formats"] else "NOT_QUALIFIED"
    else:
        report["state"], report["success"] = "PASS", True
    try:
        after = source_identity()
        report["source_unchanged_during_run"] = after == before
        require(
            report["source_unchanged_during_run"],
            "FIXTURE_SOURCE",
            "Source checkout changed during filesystem qualification",
        )
    except Exception as exc:
        report["state"], report["success"] = "FAIL", False
        report["source_error"] = (
            exc.record()
            if isinstance(exc, Problem)
            else {"type": type(exc).__name__, "message": str(exc)}
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", default=tempfile.gettempdir())
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = qualify(args.parent)
    output = no_links(Path(args.output), missing_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "state": report["state"],
                "qualified_formats": report["qualified_formats"],
                "unavailable_formats": report["unavailable_formats"],
                "failed_formats": report["failed_formats"],
                "cells": [
                    {
                        "format": row["format"],
                        "state": row["state"],
                        "reason": row.get("availability", {}).get("reason"),
                        "error": row.get("error", row.get("qualification", {}).get("error")),
                        "cleanup_errors": row.get("qualification", {}).get("cleanup_errors", []),
                    }
                    for row in report["cells"]
                ],
                "report": str(output),
            },
            ensure_ascii=True,
        )
    )
    # Missing host support is an explicit coverage gap. An attempted native
    # failure must fail CI; availability must never convert that failure to skip.
    return 1 if report["state"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
