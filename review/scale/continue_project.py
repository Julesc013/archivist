"""Compare continuing in the same process with an intermediate editable ZIP.
Run from the extracted Archivist kit with PYTHONPATH set to the kit and its tests.
Uses only a generated, disposable tree. Times are warm, interleaved wall times.
"""

from pathlib import Path
import json
import os
import tempfile
import time
import resource
import sqlite3
import statistics
from archivist import __version__
from approval_helpers import approved_call, reviewed_app


def size(folder):
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def timed(action):
    start = time.perf_counter()
    value = action()
    return value, round(time.perf_counter() - start, 4)


def main():
    results = dict(
        version=__version__, count=100000, proposals=2, runs=[], sqlite=sqlite3.sqlite_version
    )
    with tempfile.TemporaryDirectory(prefix="continuation-") as temp:
        base = Path(temp).resolve()
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "settings")
        folder = base / "Source"
        for i in range(100):
            leaf = folder / f"Album-{i:03}"
            leaf.mkdir(parents=True)
            for f in range(1000):
                # Empty entries exercise fixed metadata costs. No media throughput inference.
                ext = ("txt", "csv", "jpg", "zip", "bin")[f % 5]
                (leaf / f"{i:03}-{f:04}.{ext}").touch()
        application = reviewed_app(base / "Control")
        first, results["scan_plan_s"] = timed(
            lambda: application.call(
                "ram_plan",
                dict(root=str(folder), retain=True, policy={"codec": "none", "group_depth": 1}),
            )
        )
        assert first["scan"]["counts"]["eligible_files"] == results["count"]
        folder.rename(base / "Offline")
        latest, results["replan_s"] = timed(
            lambda: application.call(
                "ram_plan", dict(project=first["project"], policy={"group_depth": 2})
            )
        )
        assert latest["proposals"] == 2
        results["database_bytes"] = latest["database_bytes"]
        project = dict(project=latest["project"])
        forecast = application.call("forecast", project)
        summary = application.call("survey", dict(project, depth=1))["totals"]
        assert summary["files"] == results["count"]
        expected = {
            first["project"]: first["plan"]["fingerprint"],
            latest["project"]: latest["plan"]["fingerprint"],
        }
        for r, k in enumerate(
            ["direct", "portable", "portable", "direct", "direct", "portable"], 1
        ):
            output = base / f"workspace-{r}"
            portable = base / f"snapshot-{r}.ap20"

            def run():
                if k == "portable":
                    approved_call(application, "export", dict(project, output=str(portable)))
                    source = dict(input=str(portable))
                else:
                    source = project
                return approved_call(application, "import", dict(source, output=str(output)))

            receipt, elapsed = timed(run)
            assert receipt["state"] == "IMPORTED_UNBOUND"
            assert application.call("ram_current")["project"] == latest["project"]
            assert portable.exists() == (k == "portable")
            entry = dict(
                route=k,
                round=r,
                elapsed_s=elapsed,
                published_bytes=size(output),
                extra_bytes=portable.stat().st_size if portable.exists() else 0,
            )
            reopened = reviewed_app(output)
            assert {p["id"]: p["fingerprint"] for p in reopened.call("plans")} == expected
            assert reopened.call("forecast", dict(plan_id=latest["project"])) == forecast
            assert (
                reopened.call("survey", dict(snapshot_id=first["scan"]["snapshot_id"], depth=1))[
                    "totals"
                ]
                == summary
            )
            results["runs"].append(entry)
        results["peak_process_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        results["median_seconds"] = {
            k: statistics.median(e["elapsed_s"] for e in results["runs"] if e["route"] == k)
            for k in ("direct", "portable")
        }
        results["assertions"] = (
            "six published workspaces checked against original plan fingerprints, folder totals and complete forecast while source offline"
        )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
