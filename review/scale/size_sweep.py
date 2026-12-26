"""Run with Python -I -B from the root of the extracted portable kit on Linux ext4.
Use an ordinary, disposable, uncompressed sparse-capable test volume. No payload reads.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

# ruff: noqa: E402
sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
from approval_helpers import approved_call, reviewed_app
from archivist.application import Application
from archivist.progress import Progress

from archivist import __commit__, __version__, application, planning
from scripts.benchmark_v2 import filesystem_facts

if not __debug__:
    raise SystemExit("Run without -O to enable qualification assertions")
assert Path(application.__file__).resolve().parent == Path.cwd() / "source"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--merge", action="store_true", help="Compare four merge thresholds on each offline scan"
)
parser.add_argument("scratch", type=Path, help="Existing disposable parent on ext4")
args = parser.parse_args()
sizes = (10000, 8000, 500, 2000, 5000) if args.merge else (500, 1000, 2000, 5000, 10000)
GB = 10**9
print(
    json.dumps(
        dict(
            version=__version__,
            commit=__commit__,
            host=platform.platform(),
            python=platform.python_version(),
            sqlite=sqlite3.sqlite_version,
            files=100000,
        )
    ),
    flush=True,
)
with tempfile.TemporaryDirectory(
    prefix="archivist-sweep-", dir=args.scratch.resolve(strict=True)
) as d:
    base = Path(d).resolve()
    assert (
        filesystem_facts(base)["filesystem_type"] == "ext4"
        and os.statvfs(base).f_favail > 120000
        and shutil.disk_usage(base).free > 2 * 1024**3
    )
    for size in sizes:
        with tempfile.TemporaryDirectory(dir=base) as folder:
            start = time.monotonic()
            root = Path(folder)
            tree = root / "input"
            dirs = []
            for branch in range(20):
                stem = tree / "a" / "b" / "c" / "d" / ("branch%02d" % branch)
                for level in range(50):
                    stem = stem / ("level-%02d" % level)
                    stem.mkdir(parents=True)
                    dirs.append(stem)
            logical = 0
            for i in range(100000):
                path = dirs[i // 100] / (
                    hashlib.shake_256(str(i).encode()).hexdigest(90)
                    + "."
                    + ("txt", "log", "dat", "mp4", "zip")[i % 5]
                )
                with path.open("xb") as out:
                    out.truncate((0, 400000, 9600000, 90000000, 300000000)[i % 5] * size // 8000)
                st = path.stat()
                assert st.st_blocks == 0
                logical += st.st_size
            assert logical == size * GB
            report = Application.survey_source(dict(root=str(tree), depth=1, mix=True), Progress())
            assert report["issues"] == {"SPARSE_EXPANDED": 80000} and report["errors"] == 0
            assert (
                report["totals"]["logical_bytes"] == logical and report["totals"]["files"] == 100000
            )
            app = reviewed_app(root / "project")
            scan = approved_call(
                app,
                "scan",
                dict(
                    root=str(tree),
                    backend="filesystem",
                    cache_extensions=False,
                    cache_fingerprints=False,
                    hash_files=False,
                ),
            )

            def rule(depth, slack, hard):
                return dict(
                    group_depth=depth,
                    outer_depth=4,
                    codec="none",
                    minimum=10 * GB,
                    target=100 * GB,
                    target_slack=slack,
                    maximum=hard * GB,
                    cache_mix=False,
                )

            ram = Application.trial_plan(dict(root=str(tree), policy=rule(0, 10, 125)), Progress())
            assert (
                ram["scan"]["fingerprint"] == scan["fingerprint"] and ram["payload_bytes_read"] == 0
            )
            default_ram = Application.trial_plan(dict(root=str(tree)), Progress())
            assert default_ram["scan"]["fingerprint"] == scan["fingerprint"]
            assert default_ram["payload_bytes_read"] == 0
            tree.rename(root / "offline")
            rows = []
            profiles = (
                [(0, 10, 125, m) for m in (0, 11, 50, 100)]
                if args.merge
                else [
                    (0, 10, 125, 0),
                    (4, 10, 125, 0),
                    (4, 0, 125, 0),
                    (4, 20, 125, 0),
                    (4, 20, 100, 0),
                    (16, 10, 125, 0),
                ]
            )
            # The explicit 10 GB minimum is a boundary control. Also measure
            # the actual product defaults against the very same detached scan.
            profiles.append((0, None, None, None))
            for depth, slack, hard, merge in profiles:
                automatic = hard is None
                policy = {} if automatic else rule(depth, slack, hard)
                if args.merge and not automatic:
                    policy["merge_below"] = merge * GB
                s = time.monotonic()
                made = approved_call(
                    app, "plan", dict(snapshots=[scan["snapshot_id"]], policy=policy)
                )
                elapsed = time.monotonic() - s
                counts = made["counts"]
                assert (
                    counts["exact_once"]
                    and not counts["blocked_packages"]
                    and not counts["source_errors"]
                    and not counts["excluded_observations"]
                )
                assert counts["files"] == 100000 and counts["logical_bytes"] == logical
                if automatic:
                    assert counts == default_ram["plan"]["counts"]
                    assert made["policy"] == default_ram["plan"]["policy"]
                elif not depth and not merge:
                    assert counts == ram["plan"]["counts"]
                packages = []
                while True:
                    page = app.call(
                        "packages",
                        dict(plan_id=made["id"], kind="data", offset=len(packages), limit=100),
                    )
                    assert page["packages"]
                    packages.extend(page["packages"])
                    if len(packages) >= page["total"]:
                        break
                assert page["total"] == len(packages) == len({p["id"] for p in packages})
                assert (
                    sum(p["file_count"] for p in packages) == 100000
                    and sum(p["logical_bytes"] for p in packages) == logical
                )
                effective = planning.Policy(**made["policy"]).validate()
                if not automatic:
                    assert effective.preferred_limit() == min(100 + slack, hard) * GB
                assert all(p["estimated_bytes"] <= effective.preferred_limit() for p in packages)
                lengths = [p["logical_bytes"] for p in packages]
                rows.append(
                    dict(
                        **({"merge_gb": merge} if args.merge else {}),
                        automatic=automatic,
                        target_bytes=effective.target,
                        merge_below_bytes=effective.merge_threshold(),
                        depth=depth or "auto",
                        slack=slack,
                        hard_gb=hard,
                        plan_seconds=round(elapsed, 4),
                        counts=counts,
                        data_packages=len(lengths),
                        smallest=min(lengths),
                        largest=max(lengths),
                        highest_budget=max(p["estimated_bytes"] for p in packages),
                    )
                )
            print(
                json.dumps(
                    dict(
                        logical_gb=size,
                        allocated_payload_bytes=0,
                        survey=report["totals"],
                        ram_counts=ram["plan"]["counts"],
                        scan_fingerprint=scan["fingerprint"],
                        plans=rows,
                    )
                ),
                flush=True,
            )
            print(
                size,
                "GB",
                [r["data_packages"] for r in rows],
                round(time.monotonic() - start, 3),
                "seconds",
                file=sys.stderr,
                flush=True,
            )
assert not base.exists()
print(json.dumps(dict(cleanup=True)), flush=True)
