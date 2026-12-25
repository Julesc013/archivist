"""Linux process-limit rehearsal. The kernel, browser and disk caches are outside it."""

import json
from pathlib import Path
import platform
import resource
import sqlite3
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
print(
    json.dumps(
        dict(
            commit=__commit__,
            python=platform.python_version(),
            sqlite=sqlite3.sqlite_version,
            process_address_bytes=limit,
            files=128,
            database_bytes=sizes,
            peak_kib=peaks,
        )
    )
)
