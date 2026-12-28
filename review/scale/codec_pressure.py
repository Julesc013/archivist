"""Run one disposable Linux trial through the selected kit and its own reader.

Use a fresh interpreter for each row. The driver and each child process run
under the supplied address-space and CPU ceilings. Total machine RAM and
aggregate concurrent consumption are outside this test.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time

if not __debug__:
    raise SystemExit("Run with assertions enabled")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("kit", type=Path)
parser.add_argument("cores", type=int)
parser.add_argument("address_bytes", type=int)
parser.add_argument("--codec", choices=["auto", "gzip", "zstd"], default="auto")
parser.add_argument(
    "--sample", action="store_true", help="Review and run the planned codec measurement"
)
parser.add_argument(
    "--peer-bytes",
    type=int,
    default=0,
    help="Keep a separate process's reservation live in an isolated Linux capacity ledger",
)
config = parser.parse_args()
kit = config.kit.resolve(strict=True)
cpus, ram, requested = config.cores, config.address_bytes, config.codec
soft, hard = resource.getrlimit(resource.RLIMIT_AS)
if cpus < 1 or ram < 1 or config.peer_bytes < 0 or (soft != resource.RLIM_INFINITY and ram > soft):
    parser.error("Choose positive limits within this process's existing allowance")
active = sorted(os.sched_getaffinity(0))[:cpus]
os.sched_setaffinity(0, active)
resource.setrlimit(resource.RLIMIT_AS, (ram, hard))
sys.path[:0] = [str(kit), str(kit / "tests")]
from approval_helpers import approved_call, reviewed_app  # noqa: E402
from archivist import __commit__, resources, recovery  # noqa: E402
from archivist.operations import approval_action  # noqa: E402

assert Path(resources.__file__).resolve().parent == kit / "source"
if config.peer_bytes:
    from archivist import claim_ledger

    if claim_ledger.host is None:
        parser.error("The peer case requires Linux POSIX shared memory")
    # Keep the promise separate from real jobs on this host. The parent
    # reserves bytes without allocating them. The forked trial must observe
    # that claim through the ledger after the process-local reset.
    claim_ledger.host = claim_ledger.Ledger("/archivist-trial-" + os.urandom(16).hex())
    with resources.image_claims.claim("ram") as peer:
        assert peer.resize(config.peer_bytes, None)
        pid = os.fork()
        if pid:
            _, status = os.waitpid(pid, 0)
            raise SystemExit(os.WEXITSTATUS(status) if os.WIFEXITED(status) else 1)
    assert resources.image_claims.pending("ram") == config.peer_bytes

report = {
    "source_commit": __commit__,
    "cpu": len(active),
    "requested_cores": cpus,
    "peer_bytes": config.peer_bytes,
    "as_bytes": ram,
    "requested": requested,
    "measurement_requested": config.sample,
    "python": sys.version.split()[0],
}


def digest(f):
    h = hashlib.sha256()
    with f.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


with tempfile.TemporaryDirectory(prefix="archivist-auto-measure-") as d:
    base = Path(d)
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    source = base / "input"
    source.mkdir()
    f = source / "records.bin"
    with f.open("xb") as stream:
        for n in range(192):
            data = hashlib.shake_256(str(n).encode()).digest(65536)
            stream.write(data if 12 <= n < 80 or 128 <= n < 154 else bytes(65536))
    report["bytes"] = f.stat().st_size
    report["sha256"] = digest(f)
    work = base / "control"
    app = reviewed_app(work)
    scan = approved_call(app, "scan", {"root": str(source)})
    source.rename(base / "offline")
    options = dict(snapshots=[scan["snapshot_id"]])
    if requested != "auto":
        options["policy"] = {"codec": requested}
    plan = approved_call(app, "plan", options)
    args = dict(plan_id=plan["id"])
    (package,) = app.call("packages", dict(args, kind="data"))["packages"]
    assert plan["counts"]["exact_once"]
    report["policy"] = plan["policy"]
    report["codec"] = package["codec"]
    report["level"] = package["level"]
    request = dict(args, package_id=package["id"])

    def estimate():
        (r,) = app.call("estimates", request)["rows"]
        return r["forecast_encoded_bytes"], r["estimated_artifact_bytes"]

    cold, budget = estimate()
    (base / "offline").rename(source)
    time.sleep(0.27)
    report.update(cold=cold, budget=budget, headroom=resources.headroom())
    if config.sample:
        measure = dict(request, planned=True)
        review = app.call(approval_action("sample"), measure)
        report["allowance"] = review["read_allowance_bytes"]
        report["working_bytes"] = review["estimated_working_bytes"]
        trial = app.call("sample", dict(measure, approval=review["approval"]))
        assert 0 < trial["sample_bytes"] == review["read_bytes"] <= report["allowance"]
        assert len(trial["results"]) == 1
        sampled, same = estimate()
        assert same == budget
        report.update(read=trial["sample_bytes"], whole=trial["whole"], sampled=sampled)
    out = base / "stage"
    built = approved_call(app, "build", dict(args, output=str(out)))
    assert built["state"] == "COMPLETE"
    stage, _, refs = recovery.inspect(built["path"])
    receipt, path, _ = recovery.validate_receipt(
        stage, next(r for r in refs if r["package_id"] == package["id"])
    )
    actual = path.stat().st_size
    assert actual == receipt["artifact_bytes"] == estimate()[0] <= budget
    assert digest(f) == report["sha256"]
    target = approved_call(app, "destination", dict(label="copy", path=str(base / "copy")))
    copy = approved_call(app, "copy", dict(bundle=built["path"], destination=target["id"]))
    assert copy["state"] == "COPY_READBACK"
    bundle = Path(copy["path"])
    ns = json.loads((bundle / "ARCHIVE.json").read_text())["sources"][0]["namespace"]
    scratch, dest = base / "scratch", base / "new"
    scratch.mkdir()
    for folder in (source, out, work):
        folder.rename(folder.with_name(folder.name + "-offline"))
    run = subprocess.run(
        [
            sys.executable,
            "-ISB",
            "RESTORE.py",
            ".",
            "--scratch",
            str(scratch),
            "--to",
            str(dest),
            "--yes",
        ],
        cwd=bundle,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert json.loads(run.stdout)["state"] == "RESTORED_VERIFIED"
    assert not list(scratch.iterdir())
    assert digest(dest / ns / f.name) == report["sha256"]
    report.update(
        actual=actual,
        copy=copy["state"],
        independent_restore="RESTORED_VERIFIED",
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        child_peak_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
    )
report["cleaned"] = not base.exists()
print(json.dumps(report))
