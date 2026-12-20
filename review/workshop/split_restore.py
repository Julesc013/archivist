"""Restore the five-unit regression at one hundredth scale from a disposable replica."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

if not __debug__ or not sys.platform.startswith("linux"):
    raise SystemExit("Use Linux with assertions enabled.")
root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "review/field"), str(root / "tests")]
from field_probe import fingerprints, scan  # noqa: E402
from approval_helpers import approved_call, reviewed_app  # noqa: E402

spec = [20, 30, 40, 345, 350]
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    source = base / "source"
    for i, amount in enumerate(spec):
        p = source / str(i) / "sample.bin"
        p.parent.mkdir(parents=True)
        p.write_bytes(bytes([i + 2]) * (amount * 10000))
    expected = fingerprints(source)
    app = reviewed_app(base / "work")
    sid = scan(app, source)["snapshot_id"]
    plan = approved_call(
        app,
        "plan",
        {"snapshots": [sid], "policy": {"minimum": 1000000, "target": 2000000, "maximum": 4000000}},
    )
    pkgs = app.call("packages", {"plan_id": plan["id"]})["packages"]
    assert sorted((p["file_count"], p["logical_bytes"]) for p in pkgs) == [
        (0, 0),
        (2, 3900000),
        (3, 3950000),
    ]
    assert all(p["estimated_bytes"] <= 4000000 for p in pkgs)
    stage = Path(
        approved_call(app, "build", {"plan_id": plan["id"], "output": str(base / "stage")})["path"]
    )
    source.rename(base / "orig-offline")
    medium = base / "medium"
    medium.mkdir()
    dest = approved_call(app, "destination", {"path": str(medium), "kind": "disk", "label": "Demo"})
    copy = approved_call(app, "copy", {"bundle": str(stage), "destination": dest["id"]})
    assert copy["state"] == "COPY_READBACK"
    replica = Path(copy["path"])
    name = json.loads((replica / "ARCHIVE.json").read_text())["sources"][0]["namespace"]
    (base / "work").rename(base / "work-offline")
    (base / "stage").rename(base / "stage-offline")
    scratch = base / "scratch"
    scratch.mkdir()
    out = base / "restored"
    p = subprocess.run(
        [
            sys.executable,
            "-I",
            str(replica / "RESTORE.py"),
            "--scratch",
            str(scratch),
            "--yes",
            str(replica),
            "--to",
            str(out),
        ],
        capture_output=True,
        cwd=replica,
        timeout=240,
    )
    assert p.returncode == 0, p.returncode
    assert fingerprints(out / name) == expected == fingerprints(base / "orig-offline")
    print(
        "PASS",
        sum(len(a) for a in expected),
        "files+dirs",
        [(p["logical_bytes"], p["estimated_bytes"]) for p in pkgs],
        copy["state"],
    )
