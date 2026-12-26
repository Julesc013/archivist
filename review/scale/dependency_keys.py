"""Measure a synthetic partial catalogue in a fresh Linux process. No payload I/O."""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import resource
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace

from archivist import __commit__, catalogue_format, recovery


def measure(db, data, directories, materialise):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute(
        "CREATE TABLE packages(plan_id TEXT,id TEXT,snapshot_id TEXT,kind TEXT,codec TEXT,"
        "PRIMARY KEY(plan_id,id))"
    )
    total = data + directories
    db.executemany(
        "INSERT INTO packages VALUES('plan',?,'scan',?,'store')",
        ((f"P{i:06d}", "data" if i <= data else "directories") for i in range(1, total + 1)),
    )
    db.commit()
    index = dict(
        format="AP20Archive/1",
        sources=[dict(namespace="source", snapshot_id="scan")],
        packages=[],
        planned_packages=total,
        helper_capabilities=list(recovery.HELPER_CAPABILITIES),
    )
    baseline = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    start = time.perf_counter()
    if materialise:
        rows = [
            dict(row)
            for row in db.execute(
                "SELECT id,snapshot_id,kind,codec FROM packages WHERE plan_id=? ORDER BY id",
                ("plan",),
            )
        ]
    else:
        rows = catalogue_format.PlanPackages(SimpleNamespace(db=db), "plan")
    document = catalogue_format.with_dependencies(index, rows)
    encoded = recovery.canonical(document)
    elapsed = time.perf_counter() - start
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    (group,) = document["directory_metadata_groups"]
    assert group["payloads"] == [[1, data]]
    expected = sorted(f"P{i:06d}" for i in range(data + 1, total + 1))
    assert group["directories"] == expected
    mapping, metadata = recovery.directory_dependencies(document)
    assert sorted(metadata) == expected
    for i in {1, data, data // 2, min(data, 999999), min(data, 1000000)}:
        assert sorted(mapping.get(f"P{i:06d}")) == expected
    return dict(
        payload_keys=data,
        directory_keys=directories,
        strategy="list" if materialise else "cursor",
        header_bytes=len(encoded),
        header_sha256=hashlib.sha256(encoded).hexdigest(),
        peak_before_kib=baseline,
        peak_kib=peak,
        encode_seconds=round(elapsed, 4),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("payloads", type=int)
    parser.add_argument("--directories", type=int, default=128)
    parser.add_argument("--materialise", action="store_true")
    parser.add_argument("--address-space", type=int)
    options = parser.parse_args()
    if sys.platform != "linux" or not __debug__:
        parser.error("Use Linux with assertions enabled")
    if options.payloads < 2 or options.payloads * options.directories * 10 <= recovery.MAX_JSON:
        parser.error("Choose enough keys to require grouped dependencies")
    if options.address_space:
        resource.setrlimit(resource.RLIMIT_AS, (options.address_space, options.address_space))
    with tempfile.TemporaryDirectory() as home:
        path = Path(home) / "keys.sqlite"
        with closing(sqlite3.connect(path)) as db:
            result = measure(db, options.payloads, options.directories, options.materialise)
        result["database_bytes"] = path.stat().st_size
    assert not Path(home).exists()
    result.update(
        commit=__commit__,
        python=sys.version.split()[0],
        sqlite=sqlite3.sqlite_version,
        address_space_bytes=options.address_space,
        cleanup=True,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
