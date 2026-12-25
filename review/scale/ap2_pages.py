"""Measure AP2 pages before and after edits, using only this process's generated copies.

Run on Linux with PYTHONPATH=.:tests python3 -B review/scale/ap2_pages.py
Rebuilt databases are size experiments. Never import or publish them as projects.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from multiprocessing import get_context
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib

import replay_edits as fixture
from archivist import evidence, schema


def inspect(path):
    digest = hashlib.sha256()
    compressor = zlib.compressobj(3, zlib.DEFLATED, -15)
    compressed = 0
    with path.open("rb") as source:
        for data in iter(lambda: source.read(1024**2), b""):
            digest.update(data)
            compressed += len(compressor.compress(data))
    compressed += len(compressor.flush())
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        trees = dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name"))
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        free *= db.execute("PRAGMA page_size").fetchone()[0]
        length = path.stat().st_size
        assert free + sum(trees.values()) == length == schema.database_bytes(db)
        pages = {k: trees.pop(k) for k in ("nodes", "node_name", "node_scan", "members")}
        pages.update(other=sum(trees.values()), reusable=free)
        return dict(
            plans=db.execute("SELECT count(*) FROM plans").fetchone()[0],
            schema=db.execute("PRAGMA user_version").fetchone()[0],
            application=db.execute("PRAGMA application_id").fetchone()[0],
            dump=schema.logical_digest(db),
            image=length,
            sha256=digest.hexdigest(),
            raw_deflate=compressed,
            pages=pages,
        )


def measure(project, plans):
    image = project.with_suffix(".sqlite")
    compact = project.with_suffix(".packed")
    with zipfile.ZipFile(project) as archive:
        header = evidence.project_header(archive)
        assert header["format"] == evidence.PROJECT_FORMAT
        with archive.open("workspace.sqlite") as src, image.open("xb") as dest:
            shutil.copyfileobj(src, dest, 1024**2)
        original = inspect(image)
        assert original["plans"] == plans and original["sha256"] == header["sha256"]
        assert original["raw_deflate"] == archive.getinfo("workspace.sqlite").compress_size
    with closing(sqlite3.connect(image.as_uri() + "?mode=ro", uri=True)) as db:
        t = time.process_time()
        db.execute("VACUUM INTO ?", (str(compact),))
        cpu = time.process_time() - t
    packed = inspect(compact)
    # Compare rebuilding just one unique index. Start from the same image,
    # independently of VACUUM. Mirror the private store's page clearing.
    rebuilt = project.with_suffix(".reindexed")
    shutil.copyfile(image, rebuilt)
    with closing(sqlite3.connect(rebuilt)) as db:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        t = time.process_time()
        db.execute("REINDEX node_name")
        index_cpu = time.process_time() - t
    reindexed = inspect(rebuilt)
    for candidate in (packed, reindexed):
        assert all(original[k] == candidate[k] for k in ("plans", "application", "schema", "dump"))
    print(
        json.dumps(
            dict(
                project=project.name,
                saved_bytes=project.stat().st_size,
                original=original,
                packed=packed,
                vacuum_cpu_s=cpu,
                reindexed=reindexed,
                reindex_cpu_s=index_cpu,
            )
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=16384)
    n = parser.parse_args().files
    if not __debug__ or not 128 <= n <= 131072 or n % 128:
        parser.error("Use assertions and 128 to 131072 files in multiples of 128")
    print(
        json.dumps(
            dict(
                commit=fixture.__commit__,
                files=n,
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                zlib=zlib.ZLIB_RUNTIME_VERSION,
            )
        ),
        flush=True,
    )
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(root / "config")
        for action, arg, status in ((fixture.edit, n, 71), (fixture.reopen, "automatic", 0)):
            child = get_context("spawn").Process(target=action, args=(root, arg))
            child.start()
            child.join()
            assert child.exitcode == status
        measure(root / "Start.ap2", 1)
        measure(root / "Latest.ap2", fixture.EDITS + 1)
    assert not root.exists()


if __name__ == "__main__":
    main()
