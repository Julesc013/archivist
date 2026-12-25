"""Opt-in Linux growth test. Run alone with at least 4 GiB effective free RAM."""

from pathlib import Path
import json
import platform
import resource
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from archivist import __commit__
from archivist.store import Store

if not __debug__ or sys.argv[1:] != ["--exercise-gib"]:
    raise SystemExit("Use --exercise-gib on a disposable Linux host with 4 GiB available")
GIB = 1 << 30
if int(Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]) < 4 * 1024**2:
    raise SystemExit("Insufficient host headroom")
with Store.in_memory(2 * GIB) as src:
    image = bytearray(src.db.serialize())
with Store.in_memory(2 * GIB, image=image) as store:
    assert not image
    db = store.db
    db.execute("CREATE TABLE growth (value BLOB)")
    for i in range(260):
        with db:
            db.execute("INSERT INTO growth VALUES(zeroblob(4194304))")
    size = (
        db.execute("PRAGMA page_size").fetchone()[0] * db.execute("PRAGMA page_count").fetchone()[0]
    )
    assert GIB < size <= 2 * GIB
    assert db.execute("SELECT count(*) FROM growth").fetchone()[0] == 260
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    print(
        json.dumps(
            dict(
                commit=__commit__,
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                database_bytes=size,
                peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            )
        )
    )
