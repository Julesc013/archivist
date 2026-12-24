"""Kit driver. Use alongside control_exhaustion.py with matching tests on PYTHONPATH."""

import errno
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys

from approval_helpers import approved_call, reviewed_app
from archivist import __commit__, recovery
from archivist.progress import Progress
from archivist.util import hash_file
from control_exhaustion import LIMIT, volume, exhaust, isolated
from test_conversion_v3 import Conversion

HERE = [sys.executable, "-B", str(Path(__file__).resolve())]


def worker(root, mode):
    limited = volume(root)
    workspace = limited / mode
    args = json.loads((root / (mode + ".json")).read_bytes())
    app = reviewed_app(workspace)
    with recovery.scratch_scope(workspace):
        p = Progress()
        triggered = False

        def stop():
            nonlocal triggered
            if not triggered and p.name.startswith("Decode input "):
                if mode == "kill":
                    if p.done:
                        os._exit(71)
                else:
                    triggered = True
                    subprocess.run(HERE + ["fill", str(root)], check=True, timeout=20)
            return None

        p.control_poll = stop
        try:
            approved_call(app, "build", args, p)
        except OSError as err:
            assert mode == "full" and triggered and err.errno == errno.ENOSPC, repr(err)
            return
        raise AssertionError("Expected an interrupted write")


def exercise(root, mode):
    limited = volume(root)
    case = Conversion()
    case.setUp()
    try:
        case.workspace = limited / mode
        case.app = reviewed_app(case.workspace)
        with recovery.scratch_scope(case.workspace):
            case.seed()
            args = dict(case.moved(case.ids["Copy"]), conversion_scratch=1150000)
            case.source.rename(case.base / "offline")
            (root / (mode + ".json")).write_text(json.dumps(args))

            def inputs():
                return {
                    p.relative_to(case.parent): hash_file(p)
                    for p in case.parent.rglob("*")
                    if p.is_file()
                }

            before = inputs()
            child = subprocess.run(HERE + ["attempt", str(root), mode], timeout=45)
            assert child.returncode == (71 if mode == "kill" else 0), child
            if mode == "full":
                (limited / "fill").unlink()
            partials = list(case.workspace.glob("archivist-conversion-*"))
            lengths = [p.stat().st_size for p in partials]
            assert not lengths, "Decoded files survived the interrupted write"
            case.app = reviewed_app(case.workspace)
            assert inputs() == before
            reviewed = case.app.call("preflight_build", args)
            result = case.app.call("build", dict(args, approval=reviewed["approval"]))
            assert result["state"] == "COMPLETE"
            assert inputs() == before
            assert not list(case.workspace.glob("archivist-conversion-*"))
            # The two disposable mounts are separate devices.
            case.workspace = Path(shutil.move(case.workspace, case.base / "moved-control"))
            case.restore_without_parent(recovery.validate_kit(case.output)["index"])
            return dict(
                trigger=mode,
                child_exit=child.returncode,
                failed_attempt_scratch_bytes=lengths,
                exit_cleanup=(mode == "kill"),
                parent_changed=False,
                reviewed_resume=result["state"],
                detached_restore="PASS",
            )
    finally:
        case.tearDown()


if __name__ == "__main__":
    assert __debug__
    if len(sys.argv) == 1:
        isolated(HERE)
    elif sys.argv[1] == "fill":
        exhaust(Path(sys.argv[2]))
    elif sys.argv[1] == "attempt":
        worker(Path(sys.argv[2]), sys.argv[3])
    else:
        assert sys.argv[1] == "isolated"
        print(
            json.dumps(
                dict(
                    commit=__commit__,
                    bytes=LIMIT,
                    cases=[exercise(Path(sys.argv[2]), mode) for mode in ("kill", "full")],
                    status="PASS",
                ),
                indent=2,
            )
        )
