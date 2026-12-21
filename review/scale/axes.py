"""Independent boundary arithmetic and synthetic ancestry. No device qualification."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import tempfile
import time

from fixture import Application, ROOT, emit, rss, workspace_footprint
from archivist import recovery
from archivist.inventory import InventoryBuilder
from archivist.progress import Progress
from archivist.store import Store
from archivist.traversal import MAX_PATH_BYTES
from archivist.util import Problem, rel_parts
from archivist.web import desktop_values

COMPONENTS = (8, 12, 14, 31, 32, 63, 64, 127, 128, 143, 248, 255, 256, 260, 32767)
PATHS = tuple(2**i for i in range(9, 25))
COUNTS = (
    (0, 1, 4096, 20000000)
    + tuple(10**i for i in range(16))
    + tuple(
        threshold - adjust
        for power in (8, 15, 16, 31, 32, 53, 63, 64)
        for threshold in (1 << power,)
        for adjust in (1, 0)
    )
)


def around(centres):
    return sorted(
        {centre + delta for centre in centres for delta in range(-2, 3) if centre + delta >= 0}
    )


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def path_checks():
    values = around(COMPONENTS + PATHS)
    for size in values:
        # Construct the exact length with ordinary-sized components. These
        # are lexical probes only, independent of native pathname calls.
        q, r = divmod(size, 128)
        name = ("x" * 127 + "/") * q + "x" * r
        if not r:
            name = name[:-1] + "x"
        check(len(name.encode("utf-8")) == size, "incorrect fixture length")
        try:
            parts = rel_parts(name, max_bytes=MAX_PATH_BYTES)
        except Problem as exc:
            check(
                exc.code == "PATH_LENGTH" and size > MAX_PATH_BYTES, f"inventory refusal at {size}"
            )
        else:
            check(size <= MAX_PATH_BYTES and "/".join(parts) == name, f"inventory accepted {size}")
        try:
            parts = recovery.parts(name)
        except recovery.RecoveryError:
            check(size > recovery.MAX_MEMBER_PATH_BYTES, f"reader refusal at {size}")
        else:
            check(
                size <= recovery.MAX_MEMBER_PATH_BYTES and "/".join(parts) == name,
                f"reader accepted {size}",
            )
    emit(
        phase="lexical",
        probes=len(values),
        largest=values[-1],
        inventory=MAX_PATH_BYTES,
        member=recovery.MAX_MEMBER_PATH_BYTES,
    )


def numeric_checks():
    values = around(COUNTS)
    db = sqlite3.connect(":memory:")
    try:
        for n in values:
            for signed in (n, -n):
                wire = desktop_values(signed)
                check(
                    wire == (str(signed) if abs(signed) > 2**53 - 1 else signed),
                    "desktop conversion",
                )
                try:
                    stored = db.execute("SELECT ?", (signed,)).fetchone()[0]
                except OverflowError:
                    check(not -(1 << 63) <= signed < 1 << 63, "SQLite refused valid integer")
                else:
                    check(stored == signed and type(stored) is int, "SQLite rounded an integer")
    finally:
        db.close()
    emit(phase="numeric", signed_probes=2 * len(values), largest=values[-1], physical_entries=0)


def ancestry(scratch, depth):
    if shutil.disk_usage(scratch).free < 2 * 1024**3 + depth * 1024:
        raise RuntimeError("Insufficient scratch for the requested catalogue")
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        work = Path(tmp) / "control"
        with Store(
            work, workspace_approval=Application.review_workspace(work)["approval"]
        ) as store:
            builder = InventoryBuilder(
                store, str(Path(tmp) / "offline"), "Depth", "synthetic", {}, Progress()
            )
            root = builder.ensure_dir("")
            started = time.monotonic()
            for start in range(1, depth + 1, 4096):
                if shutil.disk_usage(work).free < 1024**3:
                    raise RuntimeError("Control space reserve reached")
                store.db.executemany(
                    "INSERT INTO nodes(id,snapshot_key,parent,name,kind,eligible,inferred) "
                    "VALUES (?,?,?,'d','directory',1,1)",
                    (
                        (root + i, builder.snapshot_key, root + i - 1)
                        for i in range(start, min(start + 4096, depth + 1))
                    ),
                )
                store.commit()
            load = time.monotonic() - started
            started = time.monotonic()
            count = 0
            for row in store.ancestry(root + depth):
                check(
                    row["kind"] == "directory" and row["name"] == ("d" if count < depth else ""),
                    "wrong name",
                )
                check(
                    row["parent"] == (root + depth - count - 1 if count < depth else None),
                    "wrong parent",
                )
                count += 1
            check(count == depth + 1, "wrong ancestry")
            walk = time.monotonic() - started
            try:
                rendered = store.path(root + depth)
            except Problem as exc:
                check(
                    exc.code == "PATH_LENGTH" and 2 * depth - 1 > MAX_PATH_BYTES,
                    "unexpected render refusal",
                )
                outcome = exc.code
            else:
                check(
                    rendered == "d/" * (depth - 1) + "d" and len(rendered) <= MAX_PATH_BYTES,
                    "wrong path",
                )
                outcome = "exact"
            emit(
                phase="synthetic",
                levels=depth,
                rows=count,
                rendered_bytes=2 * depth - 1,
                rendered=outcome,
                load_s=load,
                walk_s=walk,
                footprint=workspace_footprint(work),
                memory=rss(),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--depth", type=int, default=4096)
    args = parser.parse_args()
    if not 1 <= args.depth <= 1048576:
        parser.error("Choose 1–1048576 levels")
    emit(
        phase="environment",
        platform=platform.platform(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        host=os.name,
        source_tree=subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD:source"], text=True
        ).strip(),
    )
    numeric_checks()
    path_checks()
    ancestry(args.scratch.resolve(strict=True), args.depth)
