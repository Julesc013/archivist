"""Linux bubblewrap trial. Run in the checkout with its tests on PYTHONPATH.

Restore twice to the same isolated 8 MiB tmpfs. Keep the kit, workspace,
and approved scratch on a different mount. Never use a host path as fallback.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys

from control_exhaustion import isolated, volume
from test_core import Fixture
from archivist import __commit__


LIMIT = 8 * 1024**2


def listing(root):
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob("*")
    }


def trial(fixture, target):
    for i in range(640):
        fixture.file(f"batch-{i % 10}/{i}.txt", bytes([i % 256]))
    fixture.file("boundary", b"x" * 4097)
    fixture.file("empty-file", b"")
    (fixture.source / "empty-directory").mkdir()
    expected = listing(fixture.source)
    kit = Path(fixture.build()["path"])
    namespace = json.loads((kit / "ARCHIVE.json").read_text())["sources"][0]["namespace"]
    fixture.source.rename(fixture.base / "offline")
    scratch = fixture.base / "scratch"
    scratch.mkdir()
    results = []
    for action in ("restore", "collection_restore"):
        output = target / action
        args = {"output": str(output)}
        if action == "restore":
            args["bundle"] = str(kit)
        else:
            args["bundles"] = [str(kit)]
        before = shutil.disk_usage(target).free
        review = fixture.app.call("preflight_" + action, args)
        cost = review["capacity"]
        assert cost["free_bytes"] == before and cost["capacity_ready"]
        if action == "restore":
            cmd = [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "RESTORE.py",
                ".",
                "--scratch",
                str(scratch),
                "--to",
                str(output),
                "--yes",
            ]
            process = subprocess.run(cmd, cwd=kit, capture_output=True, text=True, timeout=120)
            assert process.returncode == 0, process.stderr[-1000:]
            result = json.loads(process.stdout)
            assert result["state"] == "RESTORED_VERIFIED"
            assert result["capacity"]["required_now_bytes"] == cost["required_now_bytes"]
        else:
            result = fixture.app.call(action, dict(args, approval=review["approval"]))
            assert result["published"]
        assert listing(output / namespace) == expected
        results.append(
            dict(
                action=action,
                free_before=before,
                charged=before - shutil.disk_usage(target).free,
                estimated=cost["required_now_bytes"],
                logical=cost["known_logical_bytes"],
                unit=cost["allocation_unit_bytes"],
                state=result["state"],
            )
        )
    print(json.dumps(dict(commit=__commit__, entries=len(expected), limit=LIMIT, results=results)))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    if len(sys.argv) == 1:
        isolated([sys.executable, "-B", str(Path(__file__).resolve())], limit=LIMIT)
    elif len(sys.argv) == 3 and sys.argv[1] == "isolated":
        destination = volume(Path(sys.argv[2]), limit=LIMIT)
        case = Fixture()
        case.setUp()
        try:
            trial(case, destination)
        finally:
            case.tearDown()
