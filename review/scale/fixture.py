"""Produce an isolated, offline control workspace using real filesystem acquisition."""

from __future__ import annotations

import argparse
import base64
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from archivist.application import Application  # noqa: E402
from archivist import issue_schema  # noqa: E402
from scripts.benchmark_v2 import filesystem_facts, rss, workspace_footprint  # noqa: E402
from scripts.qualified_operations import approved_call  # noqa: E402


@lru_cache(maxsize=32)
def _membership_bits(plan, owner, first, span, mask):
    """Independent schema 9 reader for the disposable comparison databases."""
    if not (
        2 <= span <= 512 and (first - 1) % 512 + span <= 512 and len(mask) == (span + 7) // 8 + 8
    ):
        raise ValueError("unexpected bitmap extent")
    body, seal = mask[:-8], mask[-8:]
    key = struct.pack("<QQQH", plan, owner, first, span)
    bits = int.from_bytes(body, "little")
    if (
        not bits & 1
        or bits.bit_length() != span
        or hashlib.blake2s(key + body, digest_size=8).digest() != seal
    ):
        raise ValueError("invalid fixture ownership mask")
    return bits


def _includes(plan, owner, first, span, mask, node):
    return (_membership_bits(plan, owner, first, span, mask) >> (node - first)) & 1


def physical_owners(db):
    """Decode raw fixture ownership independently of the logical reader."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version < 7:
        db.execute("CREATE TEMP VIEW owned_members AS SELECT * FROM main.members")
    elif version >= 8:
        query = """
            CREATE TEMP VIEW owned_members AS
            SELECT pk.plan_id,n.id AS node_id,k.package_id FROM members m
            JOIN owner_keys k ON k.id=m.package_key AND k.plan_key=m.plan_key
            JOIN plan_keys pk ON pk.id=m.plan_key AND pk.plan_id=k.plan_id
            JOIN nodes n ON n.id BETWEEN m.node_id AND m.node_id+(m.span-1)
        """
        if version >= 9:
            db.create_function("fixture_includes", 6, _includes, deterministic=True)
            query += """ WHERE m.mask IS NULL OR
                fixture_includes(m.plan_key,m.package_key,m.node_id,m.span,m.mask,n.id)"""
        db.execute(query)
    else:
        db.execute("""
            CREATE TEMP VIEW owned_members AS
            SELECT pk.plan_id,m.node_id,k.package_id FROM members m
            JOIN owner_keys k ON k.id=m.package_key AND k.plan_key=m.plan_key
            JOIN plan_keys pk ON pk.id=m.plan_key AND pk.plan_id=k.plan_id
        """)


def emit(**values):
    print(json.dumps(values, sort_keys=True), flush=True)


def file_data(index, shape):
    if shape == "short":
        return ("f%011d.bin" % index), b""
    digest = hashlib.shake_256(str(index).encode("ascii"))
    if shape == "long":
        return base64.urlsafe_b64encode(digest.digest(177)).decode("ascii") + ".bin", b""
    tail = base64.urlsafe_b64encode(digest.digest(6 + index % 31)).decode("ascii")
    prefix = ("résumé-資料", "DSC", "version", "invoice")[index % 4]
    return prefix + "-" + tail + ".dat", digest.digest(1 + index % 256)


def fixture(
    base, count, fanout, shape, hashed, *, fingerprints=False, extensions=False, folder_bytes=9
):
    groups = (count + fanout - 1) // fanout
    if shutil.disk_usage(base).free < 3 * 1024**3 + 8192 * (count + groups):
        raise RuntimeError("Insufficient disposable storage")
    if hasattr(os, "statvfs"):
        available = os.statvfs(base).f_favail
        if 0 < available < count + groups + 100000:
            raise RuntimeError("Insufficient disposable inodes")
    emit(
        phase="environment",
        platform=platform.platform(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        filesystem=filesystem_facts(base).get("filesystem_type"),
        baseline=subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
        ).strip(),
        count=count,
        fanout=fanout,
        folder_bytes=folder_bytes,
        shape=shape,
        hashed=hashed,
        cache_fingerprints=fingerprints,
        cache_extensions=extensions,
    )
    work = base / "control"
    expected_bytes = 0
    name_bytes = 0
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        source = Path(tmp) / "tree"
        source.mkdir()
        for group in range(groups):
            directory = source / ("d%08d" % group).ljust(folder_bytes, "x")
            directory.mkdir()
            for i in range(group * fanout, min(count, (group + 1) * fanout)):
                name, payload = file_data(i, shape)
                name_bytes += len(name.encode("utf-8"))
                length = len(payload)
                if shape == "sparse":
                    # Pairs total 20,000 logical bytes. No dense transfer is implied.
                    small = (
                        int.from_bytes(hashlib.sha256(str(i // 2).encode()).digest()[:4], "little")
                        % 10001
                    )
                    length = 20000 - small if i % 2 else small
                expected_bytes += length
                with (directory / name).open("xb") as stream:
                    if shape == "sparse":
                        stream.truncate(length)
                    else:
                        stream.write(payload)
                if shape in ("spread", "sparse"):
                    ns = (
                        946684800000000000
                        + int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "little")
                        % 788918400000000000
                    )
                    os.utime(directory / name, ns=(ns, ns))
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        start, cpu = time.perf_counter(), time.process_time()
        scan = approved_call(
            app,
            "scan",
            dict(
                root=str(source),
                backend="filesystem",
                hash_files=hashed,
                label="scale",
                cache_fingerprints=fingerprints,
                cache_extensions=extensions,
            ),
        )
        emit(
            phase="scan",
            wall=time.perf_counter() - start,
            cpu=time.process_time() - cpu,
            footprint=workspace_footprint(work),
            memory=rss(),
            counts=scan["counts"],
            sampled_catalogue_bytes=scan["control_space"]["peak_catalogue_logical_bytes"],
            file_name_bytes=name_bytes,
        )
        expected_state = "COMPLETE"
        if shape == "sparse" and scan["counts"]["issues"]:
            from contextlib import closing

            with closing(
                sqlite3.connect((work / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
            ) as control:
                control.execute(issue_schema.VIEW)
                observed = list(
                    control.execute(
                        "SELECT severity,code,count(*) FROM issues GROUP BY severity,code"
                    )
                )
            if observed != [("info", "SPARSE_EXPANDED", scan["counts"]["issues"])]:
                raise ValueError("unexpected coverage issues")
            expected_state = "REVIEW"
        if scan["state"] != expected_state or scan["counts"]["eligible_files"] != count:
            raise ValueError(scan["counts"])
        if scan["counts"]["directory_name_bytes"] != groups * folder_bytes:
            raise ValueError("Incorrect folder name total")
        if scan["counts"]["eligible_bytes"] != expected_bytes:
            raise ValueError("Payload total changed")
        source.rename(Path(tmp) / "offline")
        start, cpu = time.perf_counter(), time.process_time()
        plan = approved_call(
            app, "plan", dict(snapshots=[scan["snapshot_id"]], policy={"minimum": 0})
        )
        emit(
            phase="plan",
            wall=time.perf_counter() - start,
            cpu=time.process_time() - cpu,
            footprint=workspace_footprint(work),
            memory=rss(),
            counts=plan["counts"],
            sampled_catalogue_bytes=plan["control_space"]["peak_catalogue_logical_bytes"],
        )
        start = time.perf_counter()
        types = app.call("types", {"snapshot_id": scan["snapshot_id"]})
        if types["total"] != 1 or types["rows"][0]["files"] != count:
            raise ValueError("Unexpected extension coverage")
        emit(phase="types", wall=time.perf_counter() - start)
        if not (plan["state"] == "READY" and plan["counts"]["exact_once"]):
            raise ValueError(plan["counts"])
    db = sqlite3.connect((work / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        if db.execute("SELECT COUNT(sha256) FROM nodes").fetchone()[0] != int(hashed) * count:
            raise ValueError("Unexpected hash coverage")
        if db.execute(
            "SELECT count(digest), sum(extension!='') FROM nodes WHERE kind='file'"
        ).fetchone() != (int(fingerprints) * count, int(extensions) * count):
            raise ValueError("Unexpected cache coverage")
        emit(
            phase="btree",
            bytes=dict(
                db.execute(
                    "SELECT name,sum(pgsize) FROM dbstat "
                    "WHERE name IN (SELECT name FROM sqlite_master WHERE tbl_name IN "
                    "('nodes','observation_keys','plan_keys','owner_keys','members','packages','plans','plan_sources','issues','issue_records','issue_groups')) GROUP BY name"
                )
            ),
        )
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New private benchmark directory")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--folder-bytes", type=int, default=9)
    parser.add_argument("--fanout", type=int, default=1000)
    parser.add_argument(
        "--shape", choices=("short", "mixed", "long", "spread", "sparse"), default="short"
    )
    parser.add_argument("--hash", action="store_true", help="Hash the generated input on scan")
    parser.add_argument("--cache-fingerprints", action="store_true")
    parser.add_argument("--cache-extensions", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.count <= 1000000 or not 1 <= args.fanout <= 1000000:
        parser.error("Use positive counts and fanout up to one million")
    if not 9 <= args.folder_bytes <= 240:
        parser.error("Choose between 9 and 240 bytes per folder component")
    if args.shape == "sparse" and args.hash:
        parser.error("Hashing sparse data changes the purpose of this study")
    args.output.mkdir(mode=0o700)
    fixture(
        args.output.resolve(),
        args.count,
        args.fanout,
        args.shape,
        args.hash,
        fingerprints=args.cache_fingerprints,
        extensions=args.cache_extensions,
        folder_bytes=args.folder_bytes,
    )


if __name__ == "__main__":
    main()
