"""Re-submit a completed job with a large synthetic receipt in fresh Linux processes.

Run with the checkout and tests on PYTHONPATH. Only the repeated request or
result lookup is subject to the extra address-space allowance. No device or payload is used.
"""

import json
from pathlib import Path
import platform
import resource
import subprocess
import sys
import tempfile

from approval_helpers import reviewed_app
from archivist import __commit__
from archivist.jobs import Coordinator, Journal
from archivist.progress import Progress


KEY = "accepted"
ARGUMENTS = {"paths": ["unchanged"]}
RECEIPT = 12 * 1024**2


def memory():
    observed = {}
    for row in Path("/proc/self/status").read_text().splitlines():
        name, _, field = row.partition(":")
        if name in ("VmSize", "VmRSS", "VmHWM"):
            observed[name] = int(field.split()[0]) * 1024
    return observed


def measure(path, ident, extra, operation):
    app = reviewed_app(path)
    coordinator = Coordinator(app)
    try:
        before = memory()
        previous = resource.getrlimit(resource.RLIMIT_AS)
        if extra:
            resource.setrlimit(resource.RLIMIT_AS, (before["VmSize"] + extra, previous[1]))
        try:
            if operation == "acknowledge":
                accepted = coordinator.submit("verify", ARGUMENTS, idempotency_key=KEY)
                assert accepted == ident
                state = "same_job"
            else:
                record = coordinator.journal.show(ident)
                assert record["state"] == "COMPLETE" and record["attempt_count"] == 1
                if record.get("result_omitted"):
                    assert "result" not in record and record["result_bytes"] > RECEIPT
                    state = "deferred"
                else:
                    assert len(record["result"]["data"]) == RECEIPT
                    state = "loaded"
        except MemoryError:
            state = "memory_error"
        finally:
            resource.setrlimit(resource.RLIMIT_AS, previous)
        after = memory()
    finally:
        coordinator.close()
    print(json.dumps(dict(extra=extra, before=before, after=after, state=state)))


def exercise(operation):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp).resolve() / "control"
        app = reviewed_app(path)
        journal = Journal(path)
        job = journal.enqueue(app, "verify", ARGUMENTS, KEY)
        ident = job["id"]
        attempt = journal.claim(ident, "fixture")
        assert attempt is not None
        journal.finish(ident, attempt, "COMPLETE", Progress().state(), {"data": "x" * RECEIPT})
        runs = []
        for extra in (0, 8 * 1024**2):
            raw = subprocess.check_output(
                [sys.executable, "-B", __file__, str(path), ident, str(extra), operation]
            )
            runs.append(json.loads(raw))
            result = journal.show(ident)
            assert result["state"] == "COMPLETE" and result["attempt_count"] == 1
            assert result["result"] == {"data": "x" * RECEIPT}
            assert len(journal.list()) == 1
    assert not path.parent.exists()
    print(
        json.dumps(
            dict(
                commit=__commit__,
                python=platform.python_version(),
                platform=platform.platform(),
                receipt_data_bytes=RECEIPT,
                operation=operation,
                runs=runs,
                cleanup=True,
            )
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Qualification requires assertions")
    if len(sys.argv) == 5:
        measure(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4])
    elif sys.argv[1:] in ([], ["--details"]):
        exercise("details" if sys.argv[1:] else "acknowledge")
    else:
        raise SystemExit("Optional argument --details measures explicit result lookup")
