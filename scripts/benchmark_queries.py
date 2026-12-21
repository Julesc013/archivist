#!/usr/bin/env python3
"""Compare equivalent member join orderings on an owned synthetic workspace.

The report measures metadata queries, not filesystem scanning, package building
or tape throughput. It preserves the application's SQLite durability settings,
adds no indexes and deletes only its own TemporaryDirectory.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import itertools
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from archivist import __version__, storage_capabilities
from archivist.application import Application
from archivist.compat import platform_description
from archivist.store import SCHEMA, Store


JOIN = (
    " FROM members m JOIN nodes n ON n.id=m.node_id WHERE m.plan_id=? AND m.package_id=? ORDER BY "
)
PAGE_COLUMNS = "n.id,n.name,n.kind,n.size,n.mtime_ns,n.mode,n.class,n.extension,n.sha256"
SOURCE_FILES = (
    "scripts/benchmark_queries.py",
    "source/store.py",
    "source/schema.py",
    "source/compat.py",
    "source/planning.py",
    "source/artifacts.py",
    "source/preservation.py",
    "source/application.py",
)


def query_pairs(rows, plan_id="bench-plan", package_id="P000001", page_size=100):
    queries = {}
    for name, columns, tail, args in (
        ("all_package_members", "n.*", "", ()),
        ("preservation_members", "n.id,n.kind", "", ()),
        ("first_member_page", PAGE_COLUMNS, " LIMIT ? OFFSET ?", (page_size, 0)),
        (
            "last_member_page",
            PAGE_COLUMNS,
            " LIMIT ? OFFSET ?",
            (page_size, max(0, rows - page_size)),
        ),
    ):
        queries[name] = {
            "baseline": "SELECT " + columns + JOIN + "n.id" + tail,
            "candidate": "SELECT " + columns + JOIN + "m.node_id" + tail,
            "parameters": (plan_id, package_id, *args),
        }
    return queries


def exact_result(db, query):
    """Compare every typed value and its order, outside the timed samples."""
    left = db.execute(query["baseline"], query["parameters"])
    right = db.execute(query["candidate"], query["parameters"])
    sentinel = object()
    digest = hashlib.sha256()
    count = 0
    for first, second in itertools.zip_longest(left, right, fillvalue=sentinel):
        if first is sentinel or second is sentinel or tuple(first) != tuple(second):
            raise RuntimeError("Query variants returned different ordered results")
        values = [
            {"blob_hex": value.hex()} if isinstance(value, bytes) else value for value in first
        ]
        digest.update(json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode())
        digest.update(b"\n")
        count += 1
    return {"rows": count, "sha256": digest.hexdigest(), "typed_ordered_values_equal": True}


def consume(db, query, parameters):
    wall, cpu = time.perf_counter(), time.process_time()
    cursor = db.execute(query, parameters)
    count = 0
    while True:
        batch = cursor.fetchmany(1024)
        if not batch:
            break
        count += len(batch)
    return {
        "wall_seconds": time.perf_counter() - wall,
        "cpu_seconds": time.process_time() - cpu,
        "rows": count,
    }


def plans(db, sql, parameters):
    return [dict(row) for row in db.execute("EXPLAIN QUERY PLAN " + sql, parameters)]


def database_bytes(store):
    base = store.root / "workspace.sqlite"
    return {
        "database_bytes": base.stat().st_size,
        "wal_bytes": Path(str(base) + "-wal").stat().st_size
        if Path(str(base) + "-wal").exists()
        else 0,
        "shared_memory_bytes": Path(str(base) + "-shm").stat().st_size
        if Path(str(base) + "-shm").exists()
        else 0,
        "page_count": store.db.execute("PRAGMA page_count").fetchone()[0],
        "page_size": store.db.execute("PRAGMA page_size").fetchone()[0],
        "freelist_count": store.db.execute("PRAGMA freelist_count").fetchone()[0],
    }


def source_hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCE_FILES}


def git(*arguments):
    try:
        return subprocess.check_output(
            ["git", *arguments], cwd=ROOT, stderr=subprocess.DEVNULL, text=True
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def populate(store, rows):
    """Use the real schema but insert metadata only; no source files are made."""
    stamp = "2026-01-01T00:00:00Z"
    db = store.db
    db.execute(
        "INSERT INTO sources VALUES (?,?,?,?,?)",
        ("bench-source", "Synthetic", "/synthetic-not-read", "{}", stamp),
    )
    db.execute(
        "INSERT INTO snapshots VALUES (?,?,?,?,?,?,?,?,?)",
        (
            "bench-snapshot",
            "bench-source",
            "COMPLETE",
            "synthetic",
            stamp,
            stamp,
            "0" * 64,
            "{}",
            json.dumps({"eligible_files": rows, "directories": 1}),
        ),
    )
    db.execute(
        "INSERT INTO plans VALUES (?,?,?,?,?,?,?,?,?)",
        ("bench-plan", "Query fixture", stamp, "{}", "0" * 64, None, "READY", "{}", "{}"),
    )
    db.execute(
        "INSERT INTO plan_sources VALUES (?,?,?)", ("bench-plan", "bench-snapshot", "synthetic")
    )
    db.execute(
        "INSERT INTO packages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "bench-plan",
            "P000001",
            "0" * 64,
            "bench-snapshot",
            "data",
            "",
            "benchmark",
            "none",
            0,
            rows * 4096,
            rows * 5120,
            rows,
            0,
            "READY",
        ),
    )
    key = db.execute("INSERT INTO observation_keys(snapshot_id) VALUES('bench-snapshot')").lastrowid
    db.execute(
        "INSERT INTO nodes(id,snapshot_key,parent,name,kind,eligible,mode,digest) VALUES (1,?,NULL,'','directory',1,493,?)",
        (key, bytes(32)),
    )
    insert = (
        "INSERT INTO nodes(id,snapshot_key,parent,name,kind,size,mtime_ns,ctime_ns,mode,device,inode,"
        "attributes,eligible,extension,class,sha256,inferred,total_bytes,total_files,total_cost,"
        "text_bytes,digest) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    db.executemany(
        insert,
        (
            (
                number + 2,
                key,
                1,
                "file-%08d.dat" % number,
                "file",
                4096,
                1767225600000000000 + number,
                1767225600000000000 + number,
                420,
                "1",
                str(number + 2),
                0,
                1,
                ".dat",
                "binary",
                number.to_bytes(32, "big"),
                0,
                4096,
                1,
                5120,
                0,
                number.to_bytes(32, "big"),
            )
            for number in range(rows)
        ),
    )
    # Reverse insertion keeps logical ordering independent from insertion order.
    db.executemany(
        "INSERT INTO members VALUES (?,?,?)",
        (("bench-plan", number + 2, "P000001") for number in reversed(range(rows))),
    )
    store.commit()
    if db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal":
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise RuntimeError("Synthetic fixture has invalid references")


def benchmark(rows, repeats, parent=None):
    hashes = source_hashes()
    source_commit = git("rev-parse", "HEAD")
    tracked_changes = git("diff", "--name-only", "HEAD")
    report = {
        "format": "ArchivistQueryMicrobenchmark/1",
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "scope": "Warm synthetic metadata-query microbenchmark; no filesystem enumeration, compression, archive construction, restore or tape throughput is measured.",
        "source": {
            "commit": source_commit,
            "tracked_changes": tracked_changes,
            "sha256": hashes,
            "schema_sha256": hashlib.sha256(SCHEMA.encode()).hexdigest(),
        },
        "environment": {
            "version": __version__,
            "python": sys.version,
            "sqlite": sqlite3.sqlite_version,
            "platform": platform_description(),
            "cpu_count": os.cpu_count(),
        },
        "fixture": {
            "file_nodes": rows,
            "directory_nodes": 1,
            "package_members": rows,
            "package_count": 1,
            "input_order": "Member insertion reversed; node IDs ascending",
            "source_files_created": 0,
        },
        "method": {
            "repeats_per_variant": repeats,
            "warmup_passes_per_variant": 1,
            "fetch_batch_rows": 1024,
            "cache": "Warm traversals; SQLite and OS caches are not evicted or controlled",
            "order": "Alternate baseline/candidate and candidate/baseline by repetition",
            "statistics": "Unanalysed committed schema; no ANALYZE, added index, forced query plan, or changed SQLite durability setting",
            "timed_scope": "execute plus complete fetchmany traversal; equality comparison and hashing are outside timing",
            "temporary_query_peak_bytes": None,
            "temporary_query_peak_note": "Not measured; EXPLAIN QUERY PLAN reports use of a temporary sort without establishing its byte size",
            "rss_scope": "No per-query RSS or memory-bound claim",
        },
        "queries": {},
    }
    with tempfile.TemporaryDirectory(prefix="archivist-query-bench-", dir=parent) as temporary:
        workspace = Path(temporary) / "workspace"
        with Store(
            workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
        ) as store:
            start = time.perf_counter()
            populate(store, rows)
            report["fixture"]["synthetic_setup_seconds"] = time.perf_counter() - start
            observation = storage_capabilities.inspect_path(store.root, "workspace")
            report["environment"]["filesystem"] = observation["filesystem"]
            report["sqlite_settings"] = {
                name: store.db.execute("PRAGMA " + name).fetchone()[0]
                for name in (
                    "journal_mode",
                    "synchronous",
                    "temp_store",
                    "cache_size",
                    "page_size",
                    "automatic_index",
                )
            }
            report["storage_before_queries"] = database_bytes(store)
            report["indexes_added"] = []
            for name, query in query_pairs(rows).items():
                result = {**query, "exact_results": exact_result(store.db, query)}
                result["variants"] = {}
                for variant in ("baseline", "candidate"):
                    result["variants"][variant] = {
                        "query_plan": plans(store.db, query[variant], query["parameters"]),
                        "warmup": consume(store.db, query[variant], query["parameters"]),
                        "samples": [],
                    }
                for number in range(repeats):
                    order = (
                        ("baseline", "candidate") if number % 2 == 0 else ("candidate", "baseline")
                    )
                    for position, variant in enumerate(order, 1):
                        sample = consume(store.db, query[variant], query["parameters"])
                        if sample["rows"] != result["exact_results"]["rows"]:
                            raise RuntimeError("Timed query returned a different row count")
                        result["variants"][variant]["samples"].append(
                            {"repeat": number + 1, "position_in_pair": position, **sample}
                        )
                for variant in result["variants"].values():
                    seconds = [sample["wall_seconds"] for sample in variant["samples"]]
                    variant["wall_seconds"] = {
                        "minimum": min(seconds),
                        "median": statistics.median(seconds),
                        "maximum": max(seconds),
                    }
                    variant["median_cpu_seconds"] = statistics.median(
                        sample["cpu_seconds"] for sample in variant["samples"]
                    )
                baseline = result["variants"]["baseline"]["wall_seconds"]["median"]
                candidate = result["variants"]["candidate"]["wall_seconds"]["median"]
                result["median_elapsed_reduction_percent"] = 100 * (baseline - candidate) / baseline
                result["median_speed_ratio"] = baseline / candidate
                report["queries"][name] = result
            report["storage_after_queries"] = database_bytes(store)
            report["storage_unchanged"] = (
                report["storage_before_queries"] == report["storage_after_queries"]
            )
    if source_hashes() != hashes:
        raise RuntimeError("Relevant implementation changed during measurement; discard this run")
    report["owned_fixture_removed"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--scratch-parent", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New JSON report file")
    arguments = parser.parse_args()
    if not 100 <= arguments.rows <= 1000000 or not 2 <= arguments.repeats <= 100:
        parser.error("Use 100..1,000,000 rows and 2..100 repetitions")
    if arguments.output.exists() or not arguments.output.parent.is_dir():
        parser.error("Output must be a new file under an existing directory")
    report = benchmark(arguments.rows, arguments.repeats, arguments.scratch_parent)
    with arguments.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(arguments.output)


if __name__ == "__main__":
    main()
