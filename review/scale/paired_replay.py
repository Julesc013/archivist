"""Compare two trusted checkouts against one actual offline AP2 save and 64 edits on Linux."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import resource
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


def worker(root, action, files):
    checkout = Path.cwd()
    sys.path[:0] = [str(checkout), str(checkout / "tests"), str(checkout / "review/scale")]
    import replay_edits as fixture
    from archivist import application, ram_recovery

    assert Path(application.__file__).resolve().parent == checkout / "source"
    assert fixture.EDITS == 64
    if action == "create":
        fixture.edit(root, files)  # forced exit after the local job commits
        raise AssertionError("expected the forced exit")
    assert not (root / "Source").exists()
    state = json.loads((root / "expected.json").read_bytes())
    seal = ram_recovery._ReplayFiles.seal
    usage = []

    def record(cache, expected):
        before = min(ram_recovery.FRAME_LIMIT, 256 * 1024**2 // 8)
        seal(cache, expected)
        usage.append(before - cache.remaining if cache.ready else None)

    start = time.perf_counter()
    cpu = time.process_time()
    with patch.object(ram_recovery._ReplayFiles, "seal", record):
        app = fixture.reviewed_app(root / "Control")
        value = app.call("ram_plan", dict(retain=True, recover_job=state["job"]))
    elapsed = time.perf_counter() - start
    used = time.process_time() - cpu
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert value["checkpoint"]["changes"] == fixture.EDITS and value["proposals"] == 65
    assert value["checkpoint"]["limit"] == 256 * 1024**2 and len(usage) == 1
    proof = fixture.check(app, value, state["expected"])
    assert proof == state["result"] and fixture.hash_file(root / "Start.ap2") == state["original"]
    app.trials.close()
    print(
        json.dumps(
            dict(
                reader=fixture.__commit__,
                files=files,
                elapsed_s=elapsed,
                cpu_s=used,
                peak_rss_kib=peak,
                cache_bytes=usage[0],
                original=state["original"],
                **proof,
            )
        ),
        flush=True,
    )


def main():
    if (
        not __debug__
        or not sys.platform.startswith("linux")
        or not hasattr(sqlite3.Connection, "deserialize")
    ):
        raise SystemExit("Requires Linux, assertions and SQLite deserialize")
    if sys.argv[1:2] == ["worker"]:
        return worker(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "baseline", type=Path, help="Trusted source checkout with the earlier writer"
    )
    parser.add_argument("--files", type=int, default=16384)
    parser.add_argument("--pairs", type=int, default=3)
    args = parser.parse_args()
    if not 128 <= args.files <= 262144 or args.files % 128 or not 1 <= args.pairs <= 20:
        parser.error("Use 128–262144 files in multiples of 128 and 1–20 pairs")
    baseline = args.baseline.resolve()
    candidate = Path(__file__).resolve().parents[2]
    print(
        json.dumps(
            dict(
                host=platform.platform(),
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                files=args.files,
                pairs=args.pairs,
            )
        ),
        flush=True,
    )
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "worker", tmp]
        env = dict(os.environ, ARCHIVIST_CONFIG_HOME=str(Path(tmp) / "config"))
        created = subprocess.run(cmd + ["create", str(args.files)], cwd=baseline, env=env)
        if created.returncode != 71:
            raise SystemExit("The reference checkout did not finish the fixture")
        for pair in range(args.pairs):
            for path in (candidate, baseline) if pair % 2 else (baseline, candidate):
                subprocess.run(cmd + ["read", str(args.files)], check=True, cwd=path, env=env)


if __name__ == "__main__":
    main()
