"""Exercise real AP2 storage and plan membership with synthetic EFU sizes."""

import csv
import json
import platform
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from approval_helpers import approved_call, reviewed_app
from archivist import __commit__, recovery
from archivist.planning import validate_plan
from archivist.progress import Progress
from archivist.store import Store


def exercise(base):
    size = recovery.MAX_BYTES - 2**20
    files = 2**63 // size + 1
    expected = files * size
    source = base / "inventory.efu"
    with source.open("w", encoding="utf-8-sig", newline="") as stream:
        rows = csv.writer(stream)
        rows.writerow(["Filename", "Size", "Date Modified", "Attributes"])
        for i in range(files):
            rows.writerow([rf"D:\catalogue\item-{i:08d}.txt", size, 132537600000000000, 32])
    start = time.monotonic()
    app = reviewed_app(base / "control")
    scan = approved_call(app, "import_efu", dict(input=str(source), root="D:\\", label="Test"))
    assert scan["counts"]["eligible_bytes"] == expected and not scan["counts"]["errors"]
    policy = dict(codec="none", minimum=0, target=recovery.MAX_BYTES, maximum=recovery.MAX_BYTES)
    plan = approved_call(app, "plan", dict(snapshots=[scan["snapshot_id"]], policy=policy))
    counts = plan["counts"]
    assert plan["state"] == "READY" and counts["exact_once"]
    assert counts["files"] == files and counts["logical_bytes"] == expected
    source.unlink()
    path = base / "large.ap2"
    save = approved_call(app, "export", dict(output=str(path)))
    copy = base / "copy"
    approved_call(app, "import", dict(input=str(path), output=str(copy)))
    reviewed_app(copy)
    with Store(copy) as store:
        _, _, actual = validate_plan(store, plan["id"], Progress())
        assert actual == counts
        # Compare the index against the independently generated EFU sequence.
        seen = 0
        for node in store.db.execute(
            "SELECT n.name,n.size FROM plan_members m JOIN nodes n ON n.id=m.node_id "
            "WHERE m.plan_id=? AND n.kind='file' ORDER BY n.name",
            (plan["id"],),
        ):
            assert tuple(node) == (f"item-{seen:08d}.txt", size)
            seen += 1
        assert seen == files
    return dict(
        commit=__commit__,
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        synthetic=True,
        payload_read=False,
        format=save["format"],
        files=seen,
        logical_bytes=expected,
        packages=counts["packages"],
        database_bytes=save["database_bytes"],
        saved_bytes=path.stat().st_size,
        seconds=round(time.monotonic() - start, 3),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    with tempfile.TemporaryDirectory(prefix="archivist-wide-") as folder:
        root = Path(folder).resolve()
        result = exercise(root)
    assert not root.exists()
    print(json.dumps(result))
