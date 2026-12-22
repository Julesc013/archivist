"""Run in the extracted kit's root with path to equivalent clean source checkout as argv[1].
Generate only sparse placeholders on a disposable Linux filesystem. No payload reads.
"""

from pathlib import Path
import sys
import subprocess
import sqlite3
import platform
import hashlib
import tempfile
import time
import json
import statistics

if not __debug__:
    raise SystemExit("Run without -O to enable qualification assertions")
if len(sys.argv) < 2:
    raise SystemExit(__doc__)
sys.path.insert(0, str(Path.cwd()))
sys.path.append(sys.argv[1])
from archivist import __version__, application
from archivist.application import Application
from archivist.progress import Progress
from scripts.qualified_operations import approved_call
from scripts.benchmark_v2 import filesystem_facts, rss, workspace_footprint

assert Path(application.__file__).resolve().parent == Path.cwd() / "source"


def written():
    return int(
        dict(k.strip().split(": ") for k in Path("/proc/self/io").read_text().splitlines())[
            "write_bytes"
        ]
    )


def run(base, mode, iteration):
    opt = {"root": str(base / "tree")}
    plan = {
        "group_depth": 4,
        "outer_depth": 4,
        "target": 10**11,
        "target_slack": 10,
        "maximum": 125 * 10**9,
        "minimum": 10**10,
        "cache_mix": False,
        "codec": "none",
    }
    control = base / (mode + str(iteration))
    info = {"mode": mode, "repeat": iteration}
    before = written()
    start = time.perf_counter()
    if mode in ("summary-1", "summary-16"):
        result = Application.survey_source(dict(opt, depth=int(mode[8:]), mix=True), Progress())
        assert result["issues"] == {"SPARSE_EXPANDED": 80000} and result["errors"] == 0, result[
            "issues"
        ]
        info.update(
            issues=result["issues"],
            errors=result["errors"],
            files=result["totals"]["files"],
            logical=result["totals"]["logical_bytes"],
            state=result["state"],
            named=result["named_files"],
            collapsed=result["collapsed_folders"],
        )
    else:
        if mode == "disk":
            app = Application(
                control, workspace_approval=Application.review_workspace(control)["approval"]
            )
            scan = approved_call(
                app,
                "scan",
                dict(
                    opt,
                    backend="filesystem",
                    cache_extensions=False,
                    hash_files=False,
                    cache_fingerprints=False,
                ),
            )
            made = approved_call(app, "plan", dict(snapshots=[scan["snapshot_id"]], policy=plan))
            info.update(database_bytes=(control / "workspace.sqlite").stat().st_size)
        else:
            result = Application.trial_plan(dict(opt, policy=plan), Progress())
            made = result["plan"]
            scan = result["scan"]
            info.update(
                database_bytes=result["database_bytes"],
                planning_bytes=result["planning_bytes"],
                payload_bytes_read=result["payload_bytes_read"],
            )
        assert made["counts"]["exact_once"] and not made["counts"]["blocked_packages"]
        info.update(
            fingerprint=scan["fingerprint"],
            counts=made["counts"],
            state=made["state"],
            files=made["counts"]["files"],
            logical=made["counts"]["logical_bytes"],
        )
    info.update(
        seconds=round(time.perf_counter() - start, 4), linux_write_bytes=written() - before, **rss()
    )
    info.update(control_bytes=workspace_footprint(control)["logical_bytes"])
    if mode == "disk" and iteration == 0:
        rows = []
        while True:
            page = app.call(
                "packages", dict(plan_id=made["id"], kind="data", offset=len(rows), limit=100)
            )
            assert page["packages"]
            rows.extend(page["packages"])
            if len(rows) >= page["total"]:
                break
        assert len(rows) == page["total"] == len({p["id"] for p in rows})
        assert sum(p["file_count"] for p in rows) == info["files"]
        assert sum(p["logical_bytes"] for p in rows) == info["logical"]
        assert all(p["estimated_bytes"] <= 110000000000 for p in rows)
        info["data_packages"] = dict(
            count=len(rows),
            smallest=min(p["logical_bytes"] for p in rows),
            largest=max(p["logical_bytes"] for p in rows),
        )
        info["exports"] = []
        for depth in [0, 1, 4, 16, "all"]:
            dest = base / ("survey-" + str(depth) + ".gz")
            report = approved_call(
                app,
                "export_inventory",
                dict(snapshot_id=scan["snapshot_id"], depth=depth, output=str(dest)),
            )
            assert (
                report["readback"]
                and report["totals"]["files"] == info["files"]
                and report["totals"]["logical_bytes"] == info["logical"]
            )
            info["exports"].append(
                dict(
                    depth=depth,
                    bytes=report["bytes"],
                    named=report["named_files"],
                    collapsed=report["collapsed_folders"],
                )
            )
    print(json.dumps(info))


if len(sys.argv) > 2:
    run(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
    sys.exit()
with tempfile.TemporaryDirectory(prefix="archivist-sparse-", dir=Path(sys.argv[1]).parent) as td:
    root = Path(td)
    assert filesystem_facts(root)["filesystem_type"] == "ext4"
    dirs = []
    for i in range(20):
        branch = root / "tree" / "a" / "b" / "c" / "d" / ("branch-%03d" % i)
        for level in range(50):
            branch = branch / ("level-%02d" % level)
            branch.mkdir(parents=True)
            dirs.append(branch)
    logical = allocated = 0
    for i in range(100000):
        name = (
            hashlib.shake_256(str(i).encode()).hexdigest(90)
            + "."
            + ("txt", "log", "dat", "mp4", "zip")[i % 5]
        )
        length = (0, 400000, 9600000, 90000000, 300000000)[i % 5]
        dest = dirs[i // 100] / name
        with dest.open("xb") as f:
            f.truncate(length)
        st = dest.stat()
        logical += st.st_size
        allocated += st.st_blocks * 512
        if i == 99:
            assert allocated < 1024**2
    assert logical == 8000000000000 and allocated == 0
    data = {
        "version": __version__,
        "platform": platform.platform(),
        "sqlite": sqlite3.sqlite_version,
        "python": platform.python_version(),
        "filesystem": "ext4",
        "files": 100000,
        "logical_bytes": logical,
        "allocated_file_bytes": allocated,
        "history": [],
    }
    baseline = None
    order = ["summary-1", "summary-16", "ram", "disk"]
    for i in range(3):
        for mode in order:
            work = json.loads(
                subprocess.check_output(
                    [
                        sys.executable,
                        "-B",
                        str(Path(__file__).resolve()),
                        sys.argv[1],
                        str(root),
                        mode,
                        str(i),
                    ],
                    text=True,
                    timeout=240,
                )
            )
            print(mode, i, work["seconds"], work["state"], file=sys.stderr, flush=True)
            assert (
                work["files"] == 100000
                and work["logical"] == logical
                and work["state"] == ("REVIEW" if mode.startswith("summary") else "READY")
            ), work
            if "fingerprint" in work:
                current = (work["fingerprint"], work["counts"])
                if baseline is None:
                    baseline = current
                assert baseline == current
            data["history"].append(work)
        order = order[1:] + order[:1]
    data["medians"] = {
        m: statistics.median(i["seconds"] for i in data["history"] if i["mode"] == m) for m in order
    }
data["temporary_tree_removed"] = not root.exists()
print(json.dumps(data, indent=2))
