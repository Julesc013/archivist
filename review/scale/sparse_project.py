"""Linux metadata-only rehearsal. Use a disposable tmpfs with sparse-file support."""

import json
from pathlib import Path
import sys
import tempfile

from approval_helpers import approved_call, reviewed_app
from archivist import __commit__

if not __debug__ or sys.platform != "linux" or sys.argv[1:] != ["--sparse"]:
    raise SystemExit("Use --sparse only with a Linux tmpfs temporary directory")

with tempfile.TemporaryDirectory(prefix="archivist-logical-") as folder:
    base = Path(folder).resolve()
    mountinfo = Path("/proc/self/mountinfo").read_text().splitlines()
    mount = max(
        (line for line in mountinfo if Path(line.split()[4]) in base.parents),
        key=lambda line: len(line.split()[4]),
    )
    assert mount.split(" - ")[1].split()[0] == "tmpfs"
    source = base / "source"
    source.mkdir()
    amount = 100 * 10**12
    count = 12
    for index in range(count):
        path = source / str(index)
        with path.open("xb") as stream:
            stream.truncate(amount)
        assert path.stat().st_blocks == 0 and path.stat().st_size == amount
    app = reviewed_app(base / "workspace")
    project = base / "logical.ap2"
    try:
        live = app.call("ram_plan", dict(root=str(source), retain=True))
        assert live["plan"]["counts"]["exact_once"]
        assert live["scan"]["counts"]["eligible_bytes"] == count * amount
        source.rename(base / "offline")
        saved = approved_call(app, "export", dict(project=live["project"], output=str(project)))
        assert saved["readback"]
        copy = base / "copy"
        approved_call(app, "import", dict(input=str(project), output=str(copy)))
        other = reviewed_app(copy)
        plan_id = live["plan"]["id"]
        report = other.call(
            "plan_review",
            dict(
                plan_id=plan_id,
                media=[
                    dict(id=f"disk-{i}", capacity=250 * 10**12, reserve=0, occupied=0)
                    for i in range(300)
                ],
            ),
        )
        assert len(report["media"]) == 300
        assert report["allocation"]["unallocated_count"] == 0
        print(
            json.dumps(
                dict(
                    commit=__commit__,
                    files=count,
                    logical_bytes=amount * count,
                    source_payload_blocks=0,
                    project_bytes=project.stat().st_size,
                    database_bytes=live["database_bytes"],
                    packages=live["plan"]["counts"]["packages"],
                    media=len(report["media"]),
                    readback=saved["readback"],
                )
            )
        )
    finally:
        app.trials.close()
