"""Linux rehearsal of a catalogue beyond the real inline boundary.

Build real packages first. Expand only optional reference metadata, then
republish the detached kit through the normal verified control transaction.
Run the copied reader under its own address-space limit without site packages.
With --receipts, generate separate synthetic kit controls and receipts only.
This second exercise does not build or verify any payloads.
"""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
import sys
import subprocess
import time

from test_core import Fixture
from archivist import __commit__, catalogue_format, kit_publication, recovery

LIMIT = 64_000_000
CHILD = """
import json, resource, runpy, sys
from pathlib import Path
limit = int(sys.argv.pop(1))
soft, hard = resource.getrlimit(resource.RLIMIT_AS)
assert soft == -1 or soft >= limit
resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
sys.argv[0] = "RESTORE.py"
try:
    if sys.argv[1] == "--receipts":
        reader = runpy.run_path("RESTORE.py")
        result = reader["validate_kit"](Path.cwd())
        refs = result["index"]["packages"]
        assert len(result["files"]) == len(refs) + 3
        assert result["files"][refs[-1]["receipt"]] == refs[-1]["receipt_sha256"]
        print(json.dumps(dict(packages=len(refs), pages=len(refs.pages))))
    else:
        runpy.run_path("RESTORE.py", run_name="__main__")
finally:
    status = Path("/proc/self/status").read_text().splitlines()
    print(json.dumps({x.split(":")[0]:int(x.split()[1]) for x in status
                      if x.startswith(("VmHWM:", "VmPeak:"))}), file=sys.stderr)
"""


def isolated(root, *options):
    start = time.perf_counter()
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            CHILD,
            str(LIMIT),
            *options,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert child.returncode == 0, child.stderr
    report = json.loads(child.stdout)
    report["peak_kib"] = json.loads(child.stderr.splitlines()[-1])
    report["seconds"] = round(time.perf_counter() - start, 3)
    return report


def reader(root, scratch, target, *options):
    report = isolated(root, ".", "--scratch", str(scratch), "--to", str(target), "--yes", *options)
    assert report["state"] == "RESTORED_VERIFIED"
    assert not list(scratch.iterdir())
    return {key: report[key] for key in ("packages", "seconds", "peak_kib")}


def controls(root, count):
    (root / "RESTORE.py").write_bytes(Path(recovery.__file__).read_bytes())
    (root / "README.txt").write_bytes(b"Generated validation fixture. No payloads.\n")
    refs = []
    for n in range(1, count + 1):
        ident = f"P{n:06d}"
        name = f"packages/source/{ident}/receipt.json"
        path = root / name
        path.parent.mkdir(parents=True)
        data = recovery.canonical(dict(format="AP20Package/1", package_id=ident))
        path.write_bytes(data)
        refs.append(
            dict(
                package_id=ident,
                receipt=name,
                receipt_sha256=hashlib.sha256(data).hexdigest(),
                artifact_sha256="0" * 64,
                actual_bytes=0,
                logical_bytes=0,
            )
        )
    index = catalogue_format.for_publication(
        dict(
            format="AP20Archive/1",
            packages=refs,
            planned_packages=count,
            scope="COMPLETE_PLAN",
            helper_capabilities=list(recovery.HELPER_CAPABILITIES),
        )
    )
    catalogue_format.write(root / "ARCHIVE.json", index)
    size = (root / "ARCHIVE.json").stat().st_size
    assert size > recovery.MAX_JSON, "Choose enough receipts to exceed the inline budget"

    def seals():
        for name in ("RESTORE.py", "README.txt", "ARCHIVE.json"):
            yield name, recovery.file_hash(root / name)
        for ref in refs:
            yield ref["receipt"], ref["receipt_sha256"]

    kit_publication.write_seals(root / "SHA256SUMS", seals(), index=index)
    report = isolated(root, "--receipts")
    assert report["packages"] == count and report["pages"] > 1
    return dict(
        commit=__commit__,
        python=sys.version.split()[0],
        child_address_space=LIMIT,
        catalogue_bytes=size,
        payload_verified=False,
        **report,
    )


def exercise(fixture):
    files = {f"item-{i:02d}.bin": bytes([i]) * 18000 for i in range(17)}
    for name, data in files.items():
        fixture.file(name, data)
    root = Path(fixture.build(fixture.plan(target=32768, maximum=32768))["path"])
    index = recovery.validate_kit(root)["index"]
    for ref in index["packages"]:
        ref["fixture_padding"] = "x" * (1024 * 1024)
    index = catalogue_format.for_publication(index)
    assert index["catalogue_layout"] == recovery.PAGED_CATALOGUE
    kit_publication.publish(root, index, (root / "README.txt").read_bytes())
    size = (root / "ARCHIVE.json").stat().st_size
    assert size > recovery.MAX_JSON
    fixture.source.rename(fixture.base / "offline-source")
    fixture.workspace.rename(fixture.base / "offline-workspace")
    scratch = fixture.standalone_scratch()
    full = fixture.base / "full"
    subset = fixture.base / "subset"
    namespace = index["sources"][0]["namespace"]
    full_stats = reader(root, scratch, full)
    assert {p.name: p.read_bytes() for p in (full / namespace).iterdir()} == files
    ref = next(ref for ref in reversed(index["packages"]) if ref["logical_bytes"])
    selected = reader(root, scratch, subset, "--package", ref["package_id"])
    (match,) = (subset / namespace).iterdir()
    assert files[match.name] == match.read_bytes()
    assert selected["packages"] == 1
    assert full_stats["packages"] == len(index["packages"])
    return dict(
        commit=__commit__,
        python=sys.version.split()[0],
        child_address_space=LIMIT,
        catalogue_bytes=size,
        files=len(files),
        logical_bytes=sum(map(len, files.values())),
        full=full_stats,
        selected=selected,
    )


if __name__ == "__main__":
    if not __debug__ or sys.platform != "linux":
        raise SystemExit("Use Linux Python with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts", type=int, help="Synthetic kit validation only, e.g. 65536")
    args = parser.parse_args()
    if args.receipts is not None:
        with tempfile.TemporaryDirectory() as temp:
            print(json.dumps(controls(Path(temp).resolve(), args.receipts)))
    else:
        case = Fixture()
        case.setUp()
        try:
            print(json.dumps(exercise(case)))
        finally:
            case.tearDown()
