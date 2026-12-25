"""Linux and zstd rehearsal. Each process is limited separately. No browser is started."""

import hashlib
import json
from pathlib import Path
import platform
import resource
import sqlite3
import subprocess
import sys
import tempfile

if not __debug__ or sys.platform != "linux":
    raise SystemExit("Use an isolated Linux Python process with assertions enabled")
limit = 64_000_000
soft, hard = resource.getrlimit(resource.RLIMIT_AS)
if soft >= 0 and soft < limit:
    raise SystemExit("The inherited process limit is already lower")
resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from archivist import __commit__
from archivist.application import Application
from archivist.progress import Progress

with tempfile.TemporaryDirectory(prefix="archivist-small-") as folder:
    root = Path(folder)
    for i in range(128):
        (root / str(i)).write_bytes(bytes(1024))
    peaks = []
    sizes = []
    for run in range(8):
        result = Application.trial_plan({"root": folder}, Progress())
        assert result["scan"]["counts"]["eligible_files"] == 128
        assert result["plan"]["counts"]["exact_once"]
        assert result["database_bytes"] <= result["limit_per_database"] < limit
        assert len(list(root.iterdir())) == 128
        sizes.append(result["database_bytes"])
        peaks.append(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        del result
# Each child inherits the same per-process limit. These processes can overlap.
sys.path.append(str(Path(__file__).resolve().parents[2] / "tests"))
from approval_helpers import approved_call, reviewed_app
from archivist import recovery


def listing(root):
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


with tempfile.TemporaryDirectory(prefix="archivist-low-roundtrip-") as folder:
    base = Path(folder).resolve()
    source = base / "source"
    source.mkdir()
    for i in range(128):
        path = source / str(i // 16) / f"item-{i}.bin"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(bytes([i]) * 65536)
    truth = listing(source)
    app = reviewed_app(base / "control")
    project = base / "edit.ap2"
    with recovery.scratch_scope(base / "control"):
        original = app.call("ram_plan", dict(root=str(source), retain=True))
        source.rename(base / "offline")
        proposal = app.call(
            "ram_plan", dict(project=original["project"], policy=dict(group_depth=1))
        )
        saved = approved_call(app, "export", dict(project=proposal["project"], output=str(project)))
        assert saved["readback"] and saved["proposals"] == 2
        app.call("ram_discard", dict(project=proposal["project"]))
        imported = approved_call(app, "import", dict(input=str(project), output=str(base / "copy")))
        assert imported["state"] == "IMPORTED_UNBOUND"
    (base / "offline").rename(source)
    other = reviewed_app(base / "copy")
    with recovery.scratch_scope(base / "copy"):
        assert len(other.call("plans")) == 2
        approved_call(
            other, "bind", dict(source_id=original["scan"]["source_id"], root=str(source))
        )
        built = approved_call(
            other, "build", dict(plan_id=proposal["project"], output=str(base / "stage"))
        )
    bundle = Path(built["path"])
    namespace = json.loads((bundle / "ARCHIVE.json").read_text())["sources"][0]["namespace"]
    for path in (source, base / "copy", base / "control", project):
        path.rename(base / ("offline-" + path.name))
    (base / "scratch").mkdir()
    restored = base / "restored"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "RESTORE.py",
            ".",
            "--scratch",
            str(base / "scratch"),
            "--to",
            str(restored),
            "--yes",
        ],
        cwd=bundle,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-1000:]
    assert json.loads(result.stdout)["state"] == "RESTORED_VERIFIED"
    assert listing(restored / namespace) == listing(base / "offline-source") == truth
    report = dict(
        commit=__commit__,
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        process_address_bytes=limit,
        files=len(truth),
        database_bytes=sizes,
        peak_kib=peaks,
        roundtrip_bytes=128 * 65536,
        proposals=saved["proposals"],
        ap2_bytes=(base / "offline-edit.ap2").stat().st_size,
        application_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        largest_child_peak_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        restored_verified=True,
    )
assert not base.exists()
print(json.dumps(report))
