"""Measure bytes in saved measurement records. File system allocation and Jobs are separate."""

from pathlib import Path
import hashlib
import json
import os
import tempfile
from archivist import __commit__, __version__
from archivist.store import Store
from archivist.util import canonical
from approval_helpers import approved_call, reviewed_app

assert __debug__
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(root / "cfg")
    source = root / "originals"
    source.mkdir()
    for i in range(220):
        path = source / (f"d-{i:03d}-" + "a" * 105 + [".txt", ".json", ".dat", ".zip"][i % 4])
        path.write_bytes(hashlib.shake_256(f"payload {i}".encode()).digest(5000 + i))
        os.utime(path, ns=(1700000000123456789,) * 2)
    app = reviewed_app(root / "project")
    sid = approved_call(app, "scan", dict(root=str(source)))["snapshot_id"]
    plan = approved_call(
        app,
        "plan",
        dict(
            snapshots=[sid],
            policy=dict(codec="gzip", level=7, minimum=0, target=8000000, maximum=10000000),
        ),
    )
    args = dict(plan_id=plan["id"], package_id="P000001")
    series = []
    for iteration in range(12):
        options = (
            dict(whole=True, trial=dict(codec="gzip", level=8))
            if iteration == 0
            else dict(
                max_bytes=64 * 1024 * (1 if iteration > 1 else 2), trial=dict(codec="gzip", level=9)
            )
        )
        report = approved_call(app, "sample", dict(args, **options))
        if not iteration:
            best = report["id"]
        with Store(root / "project") as store:
            size = store.one(
                "SELECT length(cast(report as blob))+length(cast(id as blob)) n FROM measurements WHERE id=?",
                (report["id"],),
            )["n"]
        estimate = next(
            row
            for row in app.call("estimates", dict(plan_id=plan["id"]))["rows"]
            if row["package_id"] == args["package_id"]
        )
        series.append(
            dict(
                saved_bytes=size,
                files=report["sampled_files"],
                sample_digest=report["sample_sha256"],
                trial_bytes=report["sample_bytes"],
                full_report_bytes=len(canonical(report)),
                using_best=estimate["sample_id"] == best,
            )
        )
    print(
        json.dumps(
            dict(
                commit=__commit__,
                version=__version__,
                records=series,
                total_bytes=sum(r["saved_bytes"] for r in series),
            ),
            indent=2,
        )
    )
