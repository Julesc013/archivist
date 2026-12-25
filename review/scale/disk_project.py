"""Opt-in AP2 disk reload on Linux with limited address space and synthetic free pages."""

import json
from pathlib import Path
import resource
import shutil
import sys
import tempfile

if not __debug__ or sys.platform != "linux" or sys.argv[1:] != ["--exercise-gib"]:
    raise SystemExit("Use --exercise-gib and point TMPDIR at a disposable Linux filesystem")
limit = 64_000_000
soft, hard = resource.getrlimit(resource.RLIMIT_AS)
if soft >= 0 and soft < limit:
    raise SystemExit("Inherited process limit already lower")
resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
repo = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(repo), str(repo / "tests")]
from archivist import __commit__, evidence
from archivist.store import Store
from approval_helpers import approved_call, reviewed_app


with tempfile.TemporaryDirectory(prefix="archivist-disk-cycle-") as folder:
    base = Path(folder).resolve()
    if shutil.disk_usage(base).free < 6 * 1024**3:
        raise SystemExit("Choose scratch with at least 6 GiB free")
    control = base / "live"
    source = base / "files"
    source.mkdir()
    (source / "test").write_bytes(b"small payload")
    app = reviewed_app(control)
    scan = approved_call(app, "scan", dict(root=str(source), backend="filesystem"))
    plan = approved_call(app, "plan", dict(snapshots=[scan["snapshot_id"]]))
    with Store(control) as store:
        # Model a previously large workspace without inventing observation data.
        with store.db:
            store.db.execute("CREATE TABLE padding(data BLOB)")
            store.db.executemany("INSERT INTO padding VALUES(zeroblob(?))", [(4 << 20,)] * 260)
        with store.db:
            store.db.execute("DROP TABLE padding")
        length = evidence.database_bytes(store.db)
        assert length > 1 << 30
    project = base / "large.ap2"
    receipt = approved_call(app, "export", dict(output=str(project)))
    assert receipt["readback"]
    assert not list(control.rglob(".ap20-export-*"))
    copy = base / "copy"
    loaded = approved_call(app, "import", dict(input=str(project), output=str(copy)))
    assert loaded["state"] == "IMPORTED_UNBOUND"
    reopened = reviewed_app(copy)
    assert len(reopened.call("plans")) == 1
    with Store(copy) as store:
        assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert store.need("plans", plan["id"])["fingerprint"] == plan["fingerprint"]
        assert evidence.database_bytes(store.db) > 1 << 30
    report = dict(
        commit=__commit__,
        process_address_bytes=limit,
        database_bytes=length,
        ap2_bytes=project.stat().st_size,
        peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
assert not base.exists()
print(json.dumps(report))
