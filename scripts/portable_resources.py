"""Observe the generated portable trial from outside its process tree.

Development only. Sampling misses short-lived peaks and RSS can double-count
shared pages. Neither quantity is an application limit or an OS minimum.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

from scripts.installed_recovery import check, clean_environment


def tree_bytes(directory):
    """Logical file bytes. A disappearing journal can race the directory walk."""
    total = 0
    for root, _, files in os.walk(directory):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except FileNotFoundError:
                continue
    return total


def resident(pid):
    """Read only the launcher and its own descendants. A finished process contributes zero."""
    import psutil

    try:
        parent = psutil.Process(pid)
        processes = [parent, *parent.children(recursive=True)]
    except psutil.NoSuchProcess:
        return 0, 0
    sizes = []
    for process in processes:
        try:
            sizes.append(process.memory_info().rss)
        except psutil.NoSuchProcess:
            continue
    return sum(sizes), max(sizes, default=0)


def measure(kit, expected_commit):
    """Run the unmodified, verified ZIP's two-copy exercise with isolated scratch."""
    import psutil

    trial = kit / "scripts" / "installed_recovery.py"
    report = dict(
        python=platform.python_version(),
        architecture=platform.machine(),
        logical_cpus=os.cpu_count(),
        available_before_bytes=psutil.virtual_memory().available,
        extracted_file_bytes=tree_bytes(kit),
        sampling_interval_ms=20,
        samples=0,
        max_process_rss_bytes=0,
        max_tree_rss_bytes=0,
        max_trial_file_bytes=0,
    )
    with tempfile.TemporaryDirectory(prefix="archivist-meter-") as temp:
        base = Path(temp).resolve()
        scratch = base / "scratch"
        scratch.mkdir()
        env = clean_environment()
        env.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch))
        started = time.monotonic()
        with tempfile.TemporaryFile() as output, subprocess.Popen(
            [sys.executable, "-ISB", str(trial)],
            cwd=base,
            env=env,
            stdout=output,
            stdin=subprocess.DEVNULL,
        ) as child:
            while child.poll() is None:
                total, largest = resident(child.pid)
                report["samples"] += 1
                for key, amount in (
                    ("max_process_rss_bytes", largest),
                    ("max_tree_rss_bytes", total),
                    ("max_trial_file_bytes", tree_bytes(scratch)),
                ):
                    report[key] = max(report[key], amount)
                time.sleep(report["sampling_interval_ms"] / 1000)
            check(child.returncode == 0, "Portable recovery exercise failed")
            output.seek(0)
            result = json.load(output)
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        check(not any(scratch.iterdir()), "Portable trial left scratch files")
    check(
        result["source_commit"] == expected_commit
        and result["state"] == "RESTORED_VERIFIED"
        and result["copy_readbacks"] == 2
        and result["temporary_directory_removed"] is True
        and result["scratch_empty"] is True,
        "Incomplete or unrelated resource trial",
    )
    report["recovery"] = result
    return report
