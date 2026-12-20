"""Planning evidence only. Each run uses a new private local synthetic fixture.

Run in a clean Archivist checkout. Requires a trusted isolated Linux ext4 test
filesystem with sparse support for the logical-size experiment. Never use a
synchronised folder, production storage or removable media for these fixtures.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import resource
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from archivist.application import Application  # noqa: E402
from scripts.qualified_operations import approved_call  # noqa: E402
from archivist.progress import Progress  # noqa: E402


def sample(work):
    total = 0
    for root, _, names in os.walk(work):
        for name in names:
            try:
                total += (Path(root) / name).stat().st_blocks * 512
            except FileNotFoundError:
                continue  # transient journal closed between enumeration and stat
    return total


class Monitor:
    def __init__(self, work):
        self.work = work
        self.stop = threading.Event()
        self.peak = 0
        self.error = None

    def run(self):
        try:
            while not self.stop.wait(0.05):
                self.peak = max(self.peak, sample(self.work))
        except Exception as exc:
            self.error = exc

    def call(self, app, action, params):
        start = time.perf_counter()
        cpu = time.process_time()
        phases = {}

        def observe(state):
            phases.setdefault(state["phase"], round(time.perf_counter() - start, 6))

        if action in ("scan", "plan", "import_efu"):
            result = approved_call(app, action, params, Progress(observe))
        else:
            result = app.call(action, params, Progress(observe))
        elapsed = round(time.perf_counter() - start, 6)
        return result, dict(
            seconds=elapsed,
            cpu_seconds=round(time.process_time() - cpu, 6),
            phases=phases,
            work_bytes=sample(self.work),
            sqlite_bytes=(self.work / "workspace.sqlite").stat().st_size,
            rss_high_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
        )


def sizes(n, total):
    # Per 100 files, 90 compact, 9 medium and one large. Equalize the remainder.
    small = [0 if i % 10 == 0 else (i + 1) * 43 for i in range(90)]
    medium = [2 ** (i + 15) for i in range(9)]
    fixed = sum(small + medium) * (n // 100)
    base, extra = divmod(total - fixed, n // 100)
    for i in range(n // 100):
        yield from small
        yield from medium
        yield base + int(i < extra)


def create(home, mode, n, total):
    root = home / "files"
    export = home / "test.efu"
    is_efu = mode.startswith("efu")
    long_name = mode.endswith("-long")
    if is_efu:
        stream = export.open("x", encoding="utf-8", newline="")
        writer = csv.writer(stream)
        writer.writerow(["Filename", "Size", "Date Modified", "Attributes"])
    else:
        root.mkdir()
    if mode == "sparse":
        probe = home / "sparse-check"
        with probe.open("xb") as f:
            f.truncate(128 * 1024 * 1024)
        if probe.stat().st_blocks:
            raise RuntimeError("Sparse test unsupported here")
    actual = 0
    for i, size in enumerate(sizes(n, total)):
        parent = "folder-%06d" % (i // 100)
        name = "record-%07d" % i + ("_archive_record_" * 10 if long_name else "") + ".bin"
        if mode.startswith("efu-small"):
            size = (i % 32) * 53
        if i % 100 == 0:
            if is_efu:
                writer.writerow(["D:\\" + parent, "", "133000000000000000", 16])
            else:
                (root / parent).mkdir()
        if is_efu:
            writer.writerow(["D:\\" + parent + "\\" + name, size, "133000000000000000", 32])
        else:
            if mode.startswith("small"):
                size = (i % 32) * 53
            file = root / parent / name
            with file.open("xb") as f:
                if size <= 4096:
                    f.write(b"X" * size)
                else:
                    f.truncate(size)
                    if file.stat().st_blocks:
                        raise RuntimeError("Unexpected allocation in sparse file")
        actual += size
    if is_efu:
        stream.close()
        return (
            "import_efu",
            {"input": str(export), "root": "D:\\", "label": "Test"},
            actual,
            export.stat().st_size,
        )
    return (
        "scan",
        {"backend": "filesystem", "root": str(root), "hash_files": False, "label": "Test"},
        actual,
        0,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "mode",
        choices=["sparse", "small", "small-long", "efu", "efu-long", "efu-small", "efu-small-long"],
    )
    p.add_argument("--files", type=int, choices=[10000, 50000, 100000, 1000000], default=10000)
    p.add_argument("--gb", type=int, choices=[500, 1000, 2000, 5000, 10000], default=10000)
    p.add_argument("--repeat-plan", action="store_true")
    a = p.parse_args()
    if (
        not sys.platform.startswith("linux")
        or (a.files > 100000 and a.mode != "efu")
        or (a.mode == "sparse" and a.files != 10000)
    ):
        p.error("Use Linux. Million mode is EFU only. Sparse study fixes count at 10000.")
    with tempfile.TemporaryDirectory(dir=Path.cwd().parent) as tmp:
        base = Path(tmp)
        if shutil.disk_usage(base).free < 5_000_000_000:
            raise RuntimeError("Less than 5 GB available")
        fs = subprocess.check_output(["stat", "-f", "-c", "%T", str(base)], text=True).strip()
        if a.mode == "sparse" and fs not in ("ext2/ext3", "ext4"):
            raise RuntimeError("Use the designated sparse-capable ext4 laboratory filesystem")
        action, params, total, export_size = create(base, a.mode, a.files, a.gb * 10**9)
        work = base / "work"
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        monitor = Monitor(work)
        thread = threading.Thread(target=monitor.run)
        thread.start()
        try:
            obs, scan = monitor.call(app, action, params)
            counts = obs["counts"]
            if (
                counts["eligible_files"],
                counts["eligible_bytes"],
                counts["directories"],
                counts["errors"],
            ) != (a.files, total, a.files // 100 + 1, 0):
                raise RuntimeError(counts)
            spec = {"snapshots": [obs["snapshot_id"]], "policy": {"codec": "none"}}
            plan, planning = monitor.call(app, "plan", spec)
            c = plan["counts"]
            if (
                not c["exact_once"]
                or c["files"] != a.files
                or c["logical_bytes"] != total
                or c["blocked_packages"]
            ):
                raise RuntimeError(c)
            extra = None
            if a.repeat_plan:
                second, extra = monitor.call(app, "plan", spec)
                if second["fingerprint"] != plan["fingerprint"]:
                    raise RuntimeError("Different fingerprint for repeated plan")
        finally:
            monitor.stop.set()
            thread.join()
            if monitor.error:
                raise monitor.error
        print(
            json.dumps(
                dict(
                    source=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                    platform=platform.platform(),
                    python=platform.python_version(),
                    sqlite=sqlite3.sqlite_version,
                    mode=a.mode,
                    files=a.files,
                    directories=counts["directories"],
                    issues=counts["issues"],
                    errors=counts["errors"],
                    logical=total,
                    efu_bytes=export_size,
                    scan=scan,
                    plan=planning,
                    packages=c["packages"],
                    extra=extra,
                    sampled_peak_bytes=max(monitor.peak, sample(work)),
                ),
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    main()
