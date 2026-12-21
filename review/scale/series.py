"""Repeat count and one-factor filesystem controls in fresh disposable workers."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile

from fixture import physical_owners, ROOT, emit, file_data


def cases(maximum):
    count = 1
    while count <= maximum:
        yield count, 1000, "mixed", False
        count *= 10
    # Compare name length at equal zero-length file count. Hold content and
    # names fixed when changing hashes or directory distribution.
    yield maximum, 1000, "short", False
    yield maximum, 1000, "long", False
    yield maximum, 1000, "mixed", True
    if maximum > 1000:
        yield maximum, maximum, "mixed", False
    yield min(10000, maximum), 1, "mixed", False


def check_saved(work, count, fanout, shape, hashed, folder_bytes=9):
    """Regenerate each expected name, parent and file hash outside timed work."""
    db = sqlite3.connect((work / "control/workspace.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        physical_owners(db)
        directories = (count + fanout - 1) // fanout + 1
        total = count + directories
        if db.execute("SELECT count(*) FROM nodes").fetchone() != (total,):
            raise ValueError("Unexpected observed population")
        actual = db.execute(
            "SELECT count(*) FROM owned_members m JOIN nodes n ON m.node_id=n.id "
            "JOIN packages p ON p.plan_id=m.plan_id AND p.id=m.package_id "
            "JOIN observation_keys k ON k.id=n.snapshot_key WHERE p.snapshot_id=k.snapshot_id"
        ).fetchone()
        if actual != (total,):
            raise ValueError("Unexpected planned population")
        root = db.execute(
            "SELECT id FROM nodes WHERE parent IS NULL AND kind='directory'"
        ).fetchone()[0]
        for i in range(count):
            if i % fanout == 0:
                group = db.execute(
                    "SELECT id FROM nodes WHERE parent=? AND kind='directory' AND name=?",
                    (root, ("d%08d" % (i // fanout)).ljust(folder_bytes, "x")),
                ).fetchone()[0]
            name, payload = file_data(i, shape)
            observed = db.execute(
                "SELECT size,sha256 FROM nodes WHERE parent=? AND kind='file' AND name=?",
                (group, name),
            ).fetchall()
            expected = hashlib.sha256(payload).digest() if hashed else None
            if observed != [(len(payload), expected)]:
                raise ValueError("Unexpected name, size or hash at ordinal %s" % i)
        if db.execute(
            "SELECT 1 FROM nodes n LEFT JOIN owned_members m ON n.id=m.node_id "
            "WHERE m.node_id IS NULL LIMIT 1"
        ).fetchone():
            raise ValueError("Unassigned observation")
    finally:
        db.close()


def run(parent, case, *, flags=(), baseline=None, folder_bytes=9):
    count, fanout, shape, hashed = case
    with tempfile.TemporaryDirectory(prefix="scale-series-", dir=parent) as tmp:
        work = Path(tmp).resolve() / "fixture"
        command = [
            sys.executable,
            str((baseline or ROOT) / "review/scale/fixture.py"),
            str(work),
            "--count",
            str(count),
            "--fanout",
            str(fanout),
            "--shape",
            shape,
        ]
        if folder_bytes != 9:
            command.extend(["--folder-bytes", str(folder_bytes)])
        command.extend(flags)
        if hashed:
            command.append("--hash")
        output = subprocess.check_output(command, text=True, timeout=1200)
        rows = {row["phase"]: row for row in map(json.loads, output.splitlines())}
        check_saved(work, count, fanout, shape, hashed, folder_bytes)
        result = {}
        for phase in ("scan", "plan"):
            row = rows[phase]
            result[phase] = {
                "wall_seconds": row["wall"],
                "cpu_seconds": row["cpu"],
                "worker_peak_rss_bytes": row["memory"]["peak_rss_bytes"],
                "settled_bytes": row["footprint"]["logical_bytes"],
                "sampled_catalogue_bytes": row["sampled_catalogue_bytes"],
            }
        if "types" in rows:
            result["types_seconds"] = rows["types"]["wall"]
        return dict(
            count=count,
            fanout=fanout,
            folder_bytes=folder_bytes,
            shape=shape,
            hashed=hashed,
            directories=rows["plan"]["counts"]["directories"],
            logical_bytes=rows["plan"]["counts"]["logical_bytes"],
            file_name_bytes=rows["scan"]["file_name_bytes"],
            **result,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path, help="Existing disposable Linux fixture parent")
    parser.add_argument(
        "--maximum", type=int, choices=(10, 100, 1000, 10000, 100000, 1000000), default=1000
    )
    parser.add_argument("--repetitions", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--seed", type=int, default=20261220)
    parser.add_argument(
        "--index-options", action="store_true", help="Run all eight scan choices at the same count"
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Trusted local reference checkout containing the original fixture",
    )
    args = parser.parse_args()
    rng = random.Random(args.seed)

    def source_id():
        return subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD:source"], text=True
        ).strip()

    source = source_id()
    emit(
        phase="start",
        source_tree=source,
        seed=args.seed,
        repetitions=args.repetitions,
        maximum=args.maximum,
    )
    samples = list(cases(args.maximum))
    trials = [(case, (), None) for case in samples]
    if args.index_options:
        from itertools import product

        trials = [
            (
                (args.maximum, 1000, "mixed", hashed),
                tuple(
                    flag
                    for flag, enabled in (("--cache-fingerprints", fp), ("--cache-extensions", ext))
                    if enabled
                ),
                None,
            )
            for hashed, fp, ext in product((False, True), repeat=3)
        ]
        if args.baseline:
            trials += [
                ((args.maximum, 1000, "mixed", hashed), (), args.baseline)
                for hashed in (False, True)
            ]
    elif args.baseline:
        parser.error("--baseline requires --index-options")
    for repeat in range(1, args.repetitions + 1):
        rng.shuffle(trials)
        for case, flags, baseline in trials:
            values = run(args.parent, case, flags=flags, baseline=baseline)
            if args.index_options:
                values.update(
                    flags=flags,
                    reference=bool(baseline),
                    worker_source=subprocess.check_output(
                        ["git", "-C", str(baseline or ROOT), "rev-parse", "HEAD:source"], text=True
                    ).strip(),
                )
            if source_id() != source:
                raise RuntimeError("Source revision changed during series")
            emit(phase="verified", repetition=repeat, **values)
    emit(phase="complete", trials=len(trials) * args.repetitions)


if __name__ == "__main__":
    main()
