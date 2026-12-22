"""Offline retention experiment. Use a clean trusted checkout and disposable scratch."""

from __future__ import annotations

import argparse
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile


def require(ok):
    if not ok:
        raise ValueError("Retention experiment invariant failed")


def fingerprint(db):
    # Compare actual recorded rows, including the original ownership encoding.
    hashes = {}
    for table in ("nodes", "plans", "plan_sources", "packages", "members", "issues"):
        check = hashlib.sha256()
        for row in db.execute("SELECT * FROM " + table + " ORDER BY 1,2,3"):
            check.update(repr(row).encode("utf-8") + b"\n")
        hashes[table] = check.hexdigest()
    return hashes


def report(db, depth, path, expected, composition):
    # Minimal browsing report. Directory IDs always precede their children in
    # this generated fixture. It is not a lossless scan or a portable plan.
    parents = {}
    groups = {}
    visible = 0
    total = {}
    with gzip.GzipFile(str(path), "xb", compresslevel=3, mtime=0) as stream:

        def record(*args):
            stream.write(
                json.dumps(args, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
            )

        record("preview", depth)
        for i, parent, name, kind, size, category, extension in db.execute(
            "SELECT id,parent,name,kind,size,class,extension FROM nodes WHERE eligible=1 ORDER BY id"
        ):
            level, boundary = (0, None) if parent is None else parents[parent]
            if kind == "directory":
                if boundary is None:
                    record("d", i, parent, name)
                    if level == depth:
                        boundary = i
                        groups[i] = {}
                parents[i] = (level + 1, boundary)
            else:
                require(kind == "file")
                composition.include(total, size, category, extension, name)
                if boundary is None:
                    record("f", parent, name, size)
                    visible += 1
                else:
                    composition.include(groups[boundary], size, category, extension, name)
        for key, group in groups.items():
            record("rollup", key, group)
    require(total == expected)
    # Independently re-read every retained file and every bucket. Reported
    # shares must reproduce the full-file mix including TAR padding.
    reread = {}
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for row in map(json.loads, stream):
            if row[0] == "f":
                ext, category = composition.classify(row[2])
                composition.include(reread, row[3], category, ext, row[2])
            elif row[0] == "rollup":
                for key, values in row[2].items():
                    dest = reread.setdefault(key, dict.fromkeys(values, 0))
                    for field, n in values.items():
                        dest[field] += n
    require(reread == total)
    return dict(depth=depth, visible_files=visible, rollups=len(groups), bytes=path.stat().st_size)


def resident_copy(path, checkout):
    # Use a new process per database so the previous run's heap cannot be reused.
    program = """
import sqlite3, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts.benchmark_v2 import rss
db = sqlite3.connect(Path(sys.argv[2]).as_uri() + "?mode=ro", uri=True)
mem = sqlite3.connect(":memory:")
before = rss()["current_rss_bytes"]
db.backup(mem)
db.close()
after = rss()["current_rss_bytes"]
pages = mem.execute("pragma page_count").fetchone()[0]
size = mem.execute("pragma page_size").fetchone()[0]
assert mem.execute("pragma integrity_check").fetchone() == ("ok",)
print(json.dumps({"pages_bytes":pages * size,"before":before,"after":after,
    "rss_delta":after - before if None not in (before,after) else None}))
"""
    return json.loads(
        subprocess.check_output(
            [sys.executable, "-I", "-B", "-c", program, str(checkout), str(path)]
        )
    )


def codecs(archive, path):
    # Recompress the identical database component. These are raw frames, not
    # importable projects. The lab database fits in memory by construction.
    data = archive.read("workspace.sqlite")
    require(hashlib.sha256(data).hexdigest() == json.loads(archive.read("FORMAT.json"))["sha256"])
    result = {"zip_component_bytes": archive.getinfo("workspace.sqlite").compress_size}
    path.write_bytes(data)
    for level in (1, 3, 9):
        packed = subprocess.check_output(
            ["zstd", "-q", "--single-thread", "-c", "-" + str(level), str(path)]
        )
        require(subprocess.check_output(["zstd", "-q", "-dc"], input=packed) == data)
        result["zstd_%s_bytes" % level] = len(packed)
    return result


def run(checkout, base, per_folder):
    from archivist import composition
    from archivist.application import Application
    from scripts.qualified_operations import approved_call
    from scripts.benchmark_v2 import filesystem_facts, rss, workspace_footprint

    tree, work = base / "tree", base / "control"
    tree.mkdir()
    folders = [tree, tree]
    for branch in range(9):
        folder = tree / ("branch-%02d" % branch)
        for level in range(1, 23):
            folder.mkdir()
            folders.append(folder)
            folder = folder / ("level-%02d" % (level + 1))
    expected = {}
    count = len(folders) * per_folder
    for i in range(count):
        name = "document-" + hashlib.sha256(str(i).encode()).hexdigest()[:28]
        suffix = ("csv", "txt", "mp4", "zip", "dat")[i % 5]
        name += "." + suffix
        size = i % 256 + 1
        (folders[i // per_folder] / name).write_bytes(bytes([i % 256]) * size)
        ext, category = composition.classify(name)
        composition.include(expected, size, category, ext, name)
    results = dict(
        commit=subprocess.check_output(
            ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
        ).strip(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        platform=platform.platform(),
        filesystem=filesystem_facts(base).get("filesystem_type"),
        zstd=subprocess.check_output(["zstd", "--version"], text=True).strip(),
        files=count,
        directories=len(set(folders)),
        logical_bytes=sum(g["bytes"] for g in expected.values()),
        groups=expected,
        runs=[],
    )
    for hashed in (False, True):
        control = work.with_name("control-" + str(int(hashed)))
        app = Application(
            control, workspace_approval=Application.review_workspace(control)["approval"]
        )
        row = dict(scan_hashes=hashed)

        def timed(action, **args):
            start = time.perf_counter()
            result = approved_call(app, action, args)
            row[action + "_seconds"] = round(time.perf_counter() - start, 3)
            return result

        scan = timed(
            "scan",
            root=str(tree),
            backend="filesystem",
            label="retention",
            hash_files=hashed,
            cache_extensions=True,
            cache_fingerprints=False,
        )
        require(scan["state"] == "COMPLETE" and scan["counts"]["eligible_files"] == count)
        require(scan["counts"]["eligible_bytes"] == results["logical_bytes"])
        row["after_scan"] = workspace_footprint(control)
        tree.rename(base / "offline")
        plan = timed("plan", snapshots=[scan["snapshot_id"]], policy={"minimum": 0})
        require(plan["state"] == "READY" and plan["counts"]["exact_once"])
        row["after_plan"] = workspace_footprint(control)
        output = base / ("work-%s.ap20" % hashed)
        timed("export", output=str(output))
        row["compressed_workspace_bytes"] = output.stat().st_size
        with zipfile.ZipFile(output) as archive:
            row["snapshot_bytes"] = archive.getinfo("workspace.sqlite").file_size
            row["compression"] = codecs(archive, base / ("snapshot-%s.db" % hashed))
        imported = base / ("import-%s" % hashed)
        result = timed("import", input=str(output), output=str(imported))
        require(result["state"] == "IMPORTED_UNBOUND")
        row["imported"] = workspace_footprint(imported)
        row["fresh_process"] = resident_copy(imported / "workspace.sqlite", checkout)
        with closing(
            sqlite3.connect((imported / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
        ) as db:
            require(db.execute("SELECT count(sha256) FROM nodes").fetchone()[0] == hashed * count)
            require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",))
            before = rss()["current_rss_bytes"]
            with closing(sqlite3.connect(":memory:")) as mem:
                db.backup(mem)
                after = rss()["current_rss_bytes"]
                row["ram_copy_rss_delta"] = after - before if None not in (before, after) else None
                copies = fingerprint(mem)
                if not hashed:
                    results["reports"] = [
                        report(mem, d, base / ("preview-%s.gz" % d), expected, composition)
                        for d in (1, 4, 16, None)
                    ]
            require(copies == fingerprint(db))
        with closing(
            sqlite3.connect((control / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
        ) as original:
            require(copies == fingerprint(original))
        row["import_and_ram_tables_matched"] = sorted(copies)
        results["runs"].append(row)
        (base / "offline").rename(tree)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("scratch", type=Path)
    parser.add_argument(
        "--per-folder", type=int, default=500, choices=range(1, 501), metavar="1..500"
    )
    args = parser.parse_args()
    root = args.checkout.resolve()
    sys.path.insert(0, str(root))
    with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as name:
        print(json.dumps(run(root, Path(name), args.per_folder), indent=2))
