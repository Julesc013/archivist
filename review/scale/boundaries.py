"""Metadata-only probes. Never write a large payload or mount a device."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import platform
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time

from fixture import Application, ROOT, emit, rss
from layout import check
from archivist import __commit__, __version__, handoff, planning, recovery
from archivist.inventory import tar_cost
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import canonical


def receipt_probe(base, count):
    # A minimal receipt with known checksums. Terminate before any payload lookup.
    receipt = dict(
        format="AP20Package/1",
        package_id="P000001",
        codec="none",
        member_count=count,
        artifact_sha256="0" * 64,
        manifest_sha256="1" * 64,
        tar_bytes=10240,
        artifact_bytes=10240,
        manifest_bytes=0,
        logical_bytes=0,
    )
    raw = canonical(receipt)
    path = base / "receipt.json"
    with path.open("xb") as f:
        f.write(raw)
    reference = dict(
        package_id="P000001", receipt=path.name, receipt_sha256=hashlib.sha256(raw).hexdigest()
    )
    try:
        recovery.validate_receipt(base, reference)
    except recovery.RecoveryError as error:
        check(str(error) == "Too many members", str(error))
        return str(error)
    raise ValueError("receipt passed unexpectedly")


def header(size):
    entry = tarfile.TarInfo("scale-12345678/f00000000001.bin")
    entry.size = size
    entry.mtime = 1700000000
    entry.pax_headers = {"mtime": "1700000000.000000001"}
    raw = entry.tobuf(tarfile.PAX_FORMAT)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r|") as reader:
        info = reader.next()
        check((info.size, info.name) == (entry.size, entry.name), "PAX header")
    return len(raw)


# Allow two copies of the synthetic catalogue plus the same live reserve
# used during generation and SQL work. Prior measured peak was 145 B/row.
RESERVE = 3 * 1024**3
ROW_ALLOWANCE = 192


def space(path):
    if shutil.disk_usage(path).free < RESERVE:
        raise RuntimeError("reserve reached")
    return sum(f.stat().st_size for f in path.iterdir() if f.is_file())


def run(work, n, size, policies):
    sid = "scan-" + "0" * 16
    cost = tar_cost(size, 96)
    with Store(work, workspace_approval=Application.review_workspace(work)["approval"]) as store:
        db = store.db
        db.execute("INSERT INTO sources VALUES('s','scale','/offline','{}','fixture')")
        counts = canonical(dict(eligible_files=n, excluded=0, errors=0)).decode()
        db.execute(
            "INSERT INTO snapshots VALUES(?, 's','COMPLETE','synthetic','fixture','fixture',?,'{}',?)",
            (sid, "0" * 64, counts),
        )
        key = db.execute("INSERT INTO observation_keys(snapshot_id) VALUES(?)", (sid,)).lastrowid
        db.execute(
            """INSERT INTO nodes(id,snapshot_key,parent,name,kind,eligible,total_bytes,total_files,total_cost,digest)
            VALUES (1,?,NULL,'','directory',1,?,?,?,zeroblob(32))""",
            (key, n * size, n, n * cost),
        )
        start = time.perf_counter()
        for i in range(0, n, 20000):
            db.execute(
                """WITH RECURSIVE seq(i) AS (SELECT ? UNION ALL SELECT i+1 FROM seq WHERE i+1<?)
            INSERT INTO nodes(snapshot_key,parent,name,kind,size,mtime_ns,eligible,extension,total_bytes,total_files,total_cost,digest)
             SELECT ?,1,printf('f%011d.bin',i),'file',?,1700000000000000001,1,'bin',?,1,?,zeroblob(32) FROM seq""",
                (i, min(i + 20000, n), key, size, size, cost),
            )
            db.commit()
            if i % 100000 == 0:
                bytes_now = space(work)
                if i % 5000000 == 0 and n > 1:
                    emit(phase="load", rows=min(i + 20000, n), bytes=bytes_now, memory=rss())
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        emit(
            phase="catalogue",
            synthetic_rows=n,
            size=size,
            load_s=time.perf_counter() - start,
            bytes=space(work),
            metadata_charge=cost - size,
            header_bytes=header(size),
        )
        results = []
        for policy in policies:
            start, cpu = time.perf_counter(), time.process_time()
            last = [start]

            def tick(event):
                if time.perf_counter() - last[0] > 30:
                    last[0] = time.perf_counter()
                    emit(
                        phase="progress",
                        activity=event["phase"],
                        elapsed_s=last[0] - start,
                        bytes=space(work),
                        memory=rss(),
                    )

            # Keep the benchmark's own free-space reserve even during one long INSERT SELECT.
            def stop_if_full():
                return int(shutil.disk_usage(work).free < RESERVE)

            db.set_progress_handler(stop_if_full, 1000000)
            try:
                with recovery.scratch_scope(work):
                    plan = planning.create_plan(store, [sid], Progress(tick), policy=policy)
            finally:
                db.set_progress_handler(None, 0)
            wall, cpu_cost = time.perf_counter() - start, time.process_time() - cpu
            packages = list(
                db.execute(
                    "SELECT id,file_count,estimated_bytes FROM packages WHERE plan_id=? AND kind='data'",
                    (plan["id"],),
                )
            )
            counts = sorted(row[1] for row in packages)
            check(plan["counts"]["exact_once"] and sum(counts) == n, "unexpected membership")
            if n > recovery.MAX_MEMBERS:
                check(
                    plan["state"] == "READY" and counts == [10000000, 10000001],
                    "expected balanced reader-sized packages",
                )
            else:
                check(counts == [n], "unexpected package split")
                # The generated PAX file needs the per-entry metadata charge
                # and one archive tail. The raw file size alone cannot fit.
                expected_size = cost + planning.PACKAGE_OVERHEAD
                check(packages[0][2] == expected_size, "wrong PAX allowance")
                fits = expected_size <= plan["policy"]["maximum"]
                check(plan["state"] == ("READY" if fits else "BLOCKED"), "wrong fit decision")
            # This generated inventory has dense IDs, one root and no exclusions.
            # Reconcile physical rows directly, independently of the runtime view.
            expected = {row[0]: row[1] for row in packages}
            assigned = dict.fromkeys(expected, 0)
            cursor = 1
            physical = 0
            for node, span, package in db.execute(
                """SELECT m.node_id,m.span,k.package_id FROM members m
                   JOIN owner_keys k ON k.id=m.package_key AND k.plan_key=m.plan_key
                   WHERE m.plan_key=(SELECT id FROM plan_keys WHERE plan_id=?)
                   ORDER BY m.node_id""",
                (plan["id"],),
            ):
                check(node == cursor and 1 <= span <= 8192, "hole or overlap in plan")
                if node == 1:
                    check(span == 1 and package not in expected, "wrong directory membership")
                else:
                    assigned[package] += span
                physical += 1
                cursor += span
            check(cursor == n + 2 and assigned == expected, "unreconciled membership")
            result = dict(
                phase="planner",
                reconciled_files=cursor - 2,
                state=plan["state"],
                maximum=plan["policy"]["maximum"],
                size=size,
                files=n,
                package_counts=counts,
                physical_rows=physical,
                data_estimate=sum(row[2] for row in packages),
                wall_s=wall,
                cpu_s=cpu_cost,
                bytes=space(work),
                memory=rss(),
                reader_count_exceeded=max(counts) > recovery.MAX_MEMBERS,
            )
            emit(**result)
            results.append(result)
    closed = space(work)
    emit(phase="closed", bytes=closed, memory=rss())
    return dict(rows=n, size=size, closed_bytes=closed, plans=results)


def check_checkout():
    def git(*arguments):
        return subprocess.check_output(["git", "-C", str(ROOT), *arguments], text=True).strip()

    check(git("rev-parse", "HEAD") == __commit__, "unexpected product revision")
    check(not git("status", "--porcelain", "-uno"), "modified tracked inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path, help="Existing disposable directory with free space")
    parser.add_argument(
        "--large",
        action="store_true",
        help="Create 20,000,001 synthetic file rows with a checked scratch reserve",
    )
    parser.add_argument("--evidence", type=Path, help="Save a checked large-run release receipt")
    args = parser.parse_args()
    if args.evidence:
        if not args.large:
            parser.error("--evidence requires --large")
        check_checkout()
    emit(
        phase="limits",
        sqlite=sqlite3.sqlite_version,
        reader_members=recovery.MAX_MEMBERS,
        handoff_records=handoff.MAX_RECORDS,
        handoff_bytes=handoff.MAX_BYTES,
        baseline=subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
        ).strip(),
    )
    with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as tmp:
        base = Path(tmp)
        n = 20000001
        reason = receipt_probe(base, n)
        emit(phase="receipt", members=n, refused=reason)
        big = 100 * 10**12
        exact = tar_cost(big, 96) + planning.PACKAGE_OVERHEAD
        single = run(
            base / "one",
            1,
            big,
            [
                {},
                {"maximum": big},
                {"maximum": exact - 1},
                {"maximum": exact},
                {"maximum": exact + 1},
                {"maximum": big + 1024**2},
            ],
        )
        if args.large:
            required = RESERVE + 2 * n * ROW_ALLOWANCE
            check(shutil.disk_usage(base).free >= required, f"need {required} free scratch bytes")
            # Make member count the sole constraint. Automatic sizing would
            # intentionally choose many smaller independent restore units.
            large = run(
                base / "many",
                n,
                0,
                [dict(minimum=0, target=recovery.MAX_BYTES, maximum=recovery.MAX_BYTES)],
            )
    if args.evidence:
        check_checkout()
        check(not base.exists(), "temporary catalogue survived cleanup")
        report = dict(
            source_commit=__commit__,
            product_version=__version__,
            sqlite=sqlite3.sqlite_version,
            system=platform.platform(),
            python=platform.python_version(),
            reader_members=recovery.MAX_MEMBERS,
            refused_count=n,
            refusal=reason,
            single=single,
            large=large,
            cleanup_complete=True,
        )
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
