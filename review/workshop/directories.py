"""Hold the million-row experiment's directory count and sizes fixed.

Use one EFU entry per directory instead of 100. This checks the grouping
decision cheaply. Per-member overhead, import time and memory are different.
"""

from __future__ import annotations

from collections import Counter
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from scripts.qualified_operations import approved_call  # noqa: E402
from archivist.application import Application  # noqa: E402
from archivist.store import Store  # noqa: E402


def run(home):
    efu = home / "generated.efu"
    with efu.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Filename", "Size", "Date Modified", "Attributes"])
        for i in range(10000):
            folder = "D:\\folder-%06d" % i
            writer.writerow([folder, "", "133000000000000000", 16])
            writer.writerow([folder + "\\record.bin", 10**9, "133000000000000000", 32])
    work = home / "workspace"
    app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
    scan = approved_call(app, "import_efu", {"input": str(efu), "root": "D:\\", "label": "Test"})
    assert not scan["counts"]["errors"] and scan["counts"]["directories"] == 10001
    options = {"snapshots": [scan["snapshot_id"]], "policy": {"codec": "none"}}
    first = approved_call(app, "plan", options)
    assert first["state"] == "READY" and first["counts"]["logical_bytes"] == 10**13
    assert approved_call(app, "plan", options)["fingerprint"] == first["fingerprint"]
    counts = Counter()
    with Store(work) as store:
        groups = store.rows("SELECT * FROM packages WHERE plan_id=?", (first["id"],))
        seen = set()
        for group in groups:
            assert group["estimated_bytes"] <= 200 * 10**9
            if group["kind"] == "data":
                counts[group["file_count"]] += 1
                assert group["file_count"] * 10**9 == group["logical_bytes"]
        for row in store.db.execute(
            "SELECT parent.name, n.name FROM owned_members m JOIN nodes n ON m.node_id=n.id "
            "JOIN nodes parent ON parent.id=n.parent WHERE m.plan_id=? AND n.kind='file'",
            (first["id"],),
        ):
            assert row[1] == "record.bin" and row[0] not in seen
            seen.add(row[0])
        assert seen == {"folder-%06d" % i for i in range(10000)}
    print(
        json.dumps(
            dict(
                source_tree=subprocess.check_output(
                    ["git", "rev-parse", "HEAD:source"], text=True
                ).strip(),
                directories=10000,
                files=len(seen),
                logical_bytes=first["counts"]["logical_bytes"],
                data_packages=sum(counts.values()),
                total_packages=len(groups),
                groups_by_files=dict(counts),
                repeated_fingerprint=True,
            ),
            sort_keys=True,
        ),
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or not (ROOT / "source/packing.py").is_file():
        raise SystemExit("Run from a workshop checkout with assertions enabled.")
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
        run(Path(tmp))
