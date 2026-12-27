#!/usr/bin/env python3
"""Bounded catalogue and actual-filesystem scaling in fresh processes; no tape.

Creates all test sources/workspaces inside its own TemporaryDirectory and removes
only that directory. The JSON report is the only persistent output. Timings are
explicitly selected warm-fixture samples, not physical hardware throughput guarantees.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import runpy
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Exercise the real 1 MiB queue independently of the runner's absolute path.
# 20,000 relative names of 64 ASCII bytes plus their four-byte lengths.
WIDE = {
    "name": "filesystem-wide",
    "mode": "filesystem",
    "groups": 20000,
    "directory_name_bytes": 64,
    "members": 1,
    "file_bytes": 128,
}

DEFAULT_POLICY = {
    "minimum": 10_000_000_000,
    "target": 100_000_000_000,
    "maximum": 200_000_000_000,
    "codec": "none",
}


def rss():
    current = None
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        current = pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    peak = None
    try:
        import resource

        raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak = int(raw if sys.platform == "darwin" else raw * 1024)
    except ImportError:
        pass
    return {"current_rss_bytes": current, "peak_rss_bytes": peak}


def filesystem_facts(path):
    resolved = Path(path).resolve()
    answer = {"path": str(resolved), "device": resolved.stat().st_dev}
    if hasattr(os, "statvfs"):
        values = os.statvfs(resolved)
        answer.update(block_size=values.f_bsize, fragment_size=values.f_frsize)
    try:
        best = None
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            fields = left.split()
            mount = Path(fields[4].replace("\\040", " "))
            if (resolved == mount or mount in resolved.parents) and (
                best is None or len(str(mount)) > len(best["mount"])
            ):
                best = {"mount": str(mount), "filesystem_type": right.split()[0]}
        if best:
            answer.update(best)
    except (OSError, ValueError, IndexError):
        pass
    return answer


def environment(path):
    # Import only in the parent; workers must load their frozen implementation.
    sys.path.insert(0, str(ROOT))
    from archivist.compat import platform_description

    cpu = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    try:
        machine = os.uname().machine or None
    except (AttributeError, OSError):
        machine = None
    return {
        "platform": platform_description(),
        "machine": machine,
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "cpu_model_reported": cpu or None,
        "logical_cpus_visible": os.cpu_count(),
        "cpu_affinity_count": len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else None,
        "filesystem": filesystem_facts(path),
        "isolation": "Fresh Python workers; shared host and uncontrolled concurrent load; no cold-cache flush.",
    }


def file_hash(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def snapshot_implementation(directory):
    """Freeze only executable Python inputs; ongoing edits cannot alter workers."""
    directory.mkdir()
    for attempt in range(3):
        paths = [
            ROOT / "archivist.py",
            ROOT / "scripts/qualified_operations.py",
            *sorted((ROOT / "source").rglob("*.py")),
        ]
        digests = {}
        for source in paths:
            relative = source.relative_to(ROOT)
            target = directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            content = source.read_bytes()
            target.write_bytes(content)
            digests[relative.as_posix()] = hashlib.sha256(content).hexdigest()
        if paths == [
            ROOT / "archivist.py",
            ROOT / "scripts/qualified_operations.py",
            *sorted((ROOT / "source").rglob("*.py")),
        ] and all(file_hash(ROOT / path) == value for path, value in digests.items()):
            return digests
    raise RuntimeError("Implementation changed repeatedly while freezing benchmark inputs")


def freeze_benchmark_identity(implementation, digests):
    """Give the workers a stable identity and retain both source checksums."""
    name = "source/_version.py"
    path = implementation / name
    version = runpy.run_path(str(path))
    revision = version["revision"](ROOT)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digests[name]:
        raise RuntimeError("Version source changed before stamping")
    stamped = version["freeze"](data, revision)
    if stamped != data:
        path.write_bytes(stamped)
    frozen = runpy.run_path(str(path))
    if frozen["REVISION"] != revision:
        raise RuntimeError("Benchmark workers have a different revision")
    return {
        "product_version": frozen["__version__"],
        "source_commit": frozen["__commit__"],
        "checkout_version_sha256": digests[name],
        "tested_source_sha256": {**digests, name: hashlib.sha256(stamped).hexdigest()},
    }


def million_case(layout):
    """Separate source allocation, optional indexes and sparse address space."""
    return {
        "name": "filesystem-million-" + layout,
        "mode": "filesystem",
        "groups": 1000,
        "members": 1000,
        "file_bytes": {"empty": 0, "written": 1024, "mixed": 1048576, "sparse": 1048576}[layout],
        "sparse": layout in ("mixed", "sparse"),
        "mixed": layout == "mixed",
        "hash_files": layout == "written",
        "cache_extensions": layout in ("written", "mixed"),
        "cache_fingerprints": layout in ("written", "mixed"),
    }


def fixture(spec, directory):
    """Create deterministic synthetic input outside the timed application phases."""
    started = time.perf_counter()
    expected_bytes = 0
    if spec["mode"] == "filesystem":
        source = directory / "source"
        source.mkdir()
        file_bytes = spec.get("file_bytes", 1024)
        sparse = spec.get("sparse", False)
        if sparse:
            if spec.get("hash_files"):
                raise ValueError("Sparse metadata fixtures must not read logical payloads")
            # A truncate can allocate data on filesystems without sparse
            # support. Qualify the controlled Linux provider using a small
            # owned probe before any multi-gigabyte logical truncation.
            if not sys.platform.startswith("linux") or filesystem_facts(source).get(
                "filesystem_type"
            ) not in ("ext4", "xfs", "btrfs", "tmpfs"):
                raise RuntimeError(
                    "Sparse sweep requires a known hole-capable Linux fixture filesystem"
                )
            probe = source / ".sparse-probe"
            try:
                with probe.open("xb") as stream:
                    stream.truncate(64 * 1024 * 1024)
                blocks = getattr(probe.stat(), "st_blocks", None)
                if blocks is None or blocks * 512 > 4096:
                    raise RuntimeError("Sparse fixture allocation was not demonstrated")
            finally:
                if probe.exists():
                    probe.unlink()
        # Rotate whole subtrees. Only the last size in a sparse case is a hole.
        sizes = (0, 256, 4096, file_bytes) if spec.get("mixed") else (file_bytes,)
        content = {
            size: (b"0123456789abcdef" * ((size + 15) // 16))[:size]
            for size in sizes
            if not (sparse and size == file_bytes)
        }
        sparse_files = 0
        source_allocated = 0 if hasattr(os.stat_result, "st_blocks") else None
        groups, members, depth = (
            spec.get("groups", 2000),
            spec.get("members", 5),
            spec.get("depth", 0),
        )
        files, directories = 0, 1
        for group in range(groups):
            size = sizes[group % len(sizes)]
            hole = sparse and size == file_bytes
            name = f"Directory-{group:05d}".ljust(spec.get("directory_name_bytes", 0), "x")
            folder = source / name
            folder.mkdir()
            directories += 1
            for level in range(max(1, depth)):
                if depth:
                    folder = folder / f"L{level:03d}"
                    folder.mkdir()
                    directories += 1
                for member in range(members):
                    path = folder / f"file-{member}.bin"
                    if hole:
                        with path.open("xb") as stream:
                            stream.truncate(size)
                        sparse_files += 1
                    else:
                        path.write_bytes(content[size])
                    if source_allocated is not None:
                        allocated = path.stat().st_blocks * 512
                        if hole and allocated > 4096:
                            raise RuntimeError("Sparse fixture unexpectedly allocated source data")
                        source_allocated += allocated
                    expected_bytes += size
                    files += 1
        return {
            **spec,
            "input": str(source),
            "expected_files": files,
            "expected_directories": directories,
            "expected_bytes": expected_bytes,
            "expected_content_sha256": None
            if sparse
            else hashlib.sha256(content[file_bytes]).hexdigest(),
            "expected_sparse_files": sparse_files,
            "source_file_allocated_bytes": source_allocated,
            "source_create_seconds": time.perf_counter() - started,
            "filesystem": filesystem_facts(source),
            "shape": {
                "groups": groups,
                "members_per_level": members,
                "nested_levels": depth,
                "file_bytes": sizes if spec.get("mixed") else file_bytes,
                "sparse": sparse,
                "cache": "recently-created; no cold-cache flush",
                "hash_files": spec.get("hash_files", False),
            },
            "policy": {**DEFAULT_POLICY, "minimum": 0},
        }
    export = directory / "fixture.efu"
    expected_files = spec["files"]
    expected_directories = 0
    with export.open("w", encoding="utf-8", newline="") as stream:
        output = csv.writer(stream)
        output.writerow(["Filename", "Size", "Date Modified", "Attributes"])
        if spec["shape_name"] == "fixed_tree":
            expected_directories = 1126
            for i in range(expected_files):
                extension = [
                    "txt",
                    "jpg",
                    "iso",
                    "json",
                    "mp4",
                    "bin",
                    "flac",
                    "zip",
                    "py",
                    "unknown",
                ][i % 10]
                name = f"D:\\Collection{i % 25:02d}\\Group{i % 100:03d}\\Project{i % 1000:04d}\\record-{i:08d}.{extension}"
                size = 1000 + (i * 7919) % 100_000_000
                output.writerow([name, size, "133000000000000000", 32])
                expected_bytes += size
            shape = "25 collections / 100 groups / 1,000 projects; fixed 1,126 directories including root; mixed suffixes; synthetic sizes of 1,000 to 100,000,999 bytes."
        elif spec["shape_name"] == "broad":
            expected_directories = 1 + 150 + expected_files
            for i in range(expected_files):
                name = f"D:\\Bucket{i // 200:03d}\\Directory{i:06d}\\file.bin"
                output.writerow([name, 128, "133000000000000000", 32])
                expected_bytes += 128
            shape = "150 bucket directories, 200 single-file child directories per bucket; 30,000 files and 30,151 directories including root; root/bucket/directory hierarchy."
        else:
            expected_directories = 1 + 32 + 32 * 256
            for branch in range(32):
                parts = [f"Branch{branch:02d}"]
                for depth in range(256):
                    parts.append(f"L{depth:03d}")
                    name = "D:\\" + "\\".join(parts) + "\\file.bin"
                    output.writerow([name, 128, "133000000000000000", 32])
                    expected_bytes += 128
            shape = "32 independent branches, each 256 nested directories with one 128-byte file at every level; 8,192 files / 8,225 directories including root; maximum 257 directory components."
    return {
        **spec,
        "input": str(export),
        "expected_files": expected_files,
        "expected_directories": expected_directories,
        "expected_bytes": expected_bytes,
        "input_bytes": export.stat().st_size,
        "input_sha256": file_hash(export),
        "source_create_seconds": time.perf_counter() - started,
        "shape": shape,
        "policy": dict(DEFAULT_POLICY),
    }


def query_timing(app, action, arguments):
    started = time.perf_counter()
    answer = app.call(action, arguments)
    duration = time.perf_counter() - started
    if isinstance(answer, dict) and (
        "packages" in answer or "rows" in answer or "groups" in answer
    ):
        count = len(answer.get("packages", answer.get("rows", answer.get("groups", []))))
        response_kind = "page"
    elif isinstance(answer, dict):
        count = None
        response_kind = "object"
    else:
        count = len(answer)
        response_kind = "list"
    trace = {"seconds": duration, "rows_returned": count, "response_kind": response_kind}
    if isinstance(answer, dict):
        trace["result"] = {
            key: answer[key]
            for key in (
                "total",
                "offset",
                "limit",
                "coverage",
                "payload_verified",
                "membership_changed",
                "execution_approved",
            )
            if key in answer
        }
    if response_kind == "page" and count > arguments.get("limit", 100):
        raise AssertionError("Query returned more rows than its requested page")
    return trace, answer


def workspace_footprint(workspace):
    logical = allocated = 0
    allocation_known = True
    for item in workspace.rglob("*"):
        if item.is_file():
            observed = item.stat()
            logical += observed.st_size
            blocks = getattr(observed, "st_blocks", None)
            if blocks is None:
                allocation_known = False
            else:
                allocated += blocks * 512
    return {"logical_bytes": logical, "allocated_bytes": allocated if allocation_known else None}


def application_worker(spec):
    sys.path.insert(0, str(spec.get("implementation_root", ROOT)))
    from archivist.application import Application
    from scripts.qualified_operations import approved_call
    from archivist.store import Store
    from archivist.progress import Progress

    workspace = Path(spec["workspace"])
    app = Application(
        workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
    )
    memory = {"before_acquisition": rss()}
    start = time.perf_counter()
    progress_observation = {"callbacks": 0, "maximum_callback_gap_seconds": 0.0, "phases": {}}
    last_callback = [start]

    def observe_progress(state):
        current = time.perf_counter()
        progress_observation["maximum_callback_gap_seconds"] = max(
            progress_observation["maximum_callback_gap_seconds"], current - last_callback[0]
        )
        last_callback[0] = current
        progress_observation["callbacks"] += 1
        phase = state["phase"]
        progress_observation["phases"][phase] = progress_observation["phases"].get(phase, 0) + 1

    progress = Progress(observe_progress)
    if spec["mode"] == "filesystem":
        observation = approved_call(
            app,
            "scan",
            {
                "root": spec["input"],
                "backend": "filesystem",
                "label": spec["name"],
                # Pin the spill boundary under test independently of host RAM.
                "queue_bytes": 1024 * 1024,
                "hash_files": spec.get("hash_files", False),
                "cache_extensions": spec.get("cache_extensions", False),
                "cache_fingerprints": spec.get("cache_fingerprints", False),
            },
            progress,
        )
    else:
        observation = approved_call(
            app,
            "import_efu",
            {"input": spec["input"], "root": "D:\\", "label": spec["name"]},
            progress,
        )
    acquired = time.perf_counter()
    memory["after_acquisition"] = rss()
    scan_footprint = workspace_footprint(workspace)
    plan_started = time.perf_counter()
    plan = approved_call(
        app, "plan", {"snapshots": [observation["snapshot_id"]], "policy": spec["policy"]}, progress
    )
    planned = time.perf_counter()
    memory["after_plan"] = rss()
    queries = {}
    queries["first_package_page"], first = query_timing(
        app, "packages", {"plan_id": plan["id"], "limit": 100}
    )
    last_offset = ((first["total"] - 1) // 100) * 100 if first["total"] else 0
    queries["last_package_page"], last = query_timing(
        app, "packages", {"plan_id": plan["id"], "limit": 100, "offset": last_offset}
    )
    if first["packages"]:
        package = first["packages"][0]["id"]
        queries["package_detail"], detail = query_timing(
            app, "package", {"plan_id": plan["id"], "package_id": package}
        )
        queries["first_member_page"], _ = query_timing(
            app, "members", {"plan_id": plan["id"], "package_id": package, "limit": 100}
        )
        if detail["id"] != package:
            raise AssertionError("Package detail disagrees with package page")
    if spec.get("extended_queries"):
        queries["review_page"], review = query_timing(
            app, "plan_review", {"plan_id": plan["id"], "limit": 100}
        )
        queries["estimate_page"], estimates = query_timing(
            app, "estimates", {"plan_id": plan["id"], "limit": 100}
        )
        queries["duplicate_coverage"], duplicates = query_timing(
            app, "duplicates", {"plan_id": plan["id"], "limit": 100}
        )
        if review["total"] != first["total"] or estimates["total"] != first["total"]:
            raise AssertionError("Review/estimate totals disagree with plan package count")
        if (
            duplicates["coverage"]["files"] != spec["expected_files"]
            or duplicates["coverage"]["hashed_files"] != 0
        ):
            raise AssertionError("Duplicate coverage invented hashes or missed fixture files")
    memory["after_queries"] = rss()
    with Store(
        workspace,
        create=False,
        workspace_approval=Application.review_workspace(workspace)["approval"],
    ) as store:
        actual = store.one(
            "SELECT SUM(kind='file') files, SUM(kind='directory') directories, SUM(CASE WHEN kind='file' THEN size ELSE 0 END) logical_bytes FROM observed_nodes WHERE snapshot_id=?",
            (observation["snapshot_id"],),
        )
        included = store.db.execute(
            "SELECT COUNT(*) FROM owned_members WHERE plan_id=?", (plan["id"],)
        ).fetchone()[0]
        state = store.one("SELECT state FROM snapshots WHERE id=?", (observation["snapshot_id"],))[
            "state"
        ]
        hashed, matching, extensions, fingerprints = store.db.execute(
            "SELECT COUNT(sha256), COUNT(CASE WHEN sha256=? THEN 1 END), "
            "COUNT(NULLIF(extension,'')), COUNT(digest) "
            "FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
            (spec.get("expected_content_sha256"), observation["snapshot_id"]),
        ).fetchone()
        issues = store.rows(
            "SELECT severity,code,COUNT(*) AS count FROM issues WHERE snapshot_id=? GROUP BY severity,code ORDER BY severity,code",
            (observation["snapshot_id"],),
        )
    expected = {
        "files": spec["expected_files"],
        "directories": spec["expected_directories"],
        "logical_bytes": spec["expected_bytes"],
    }
    invariants = {
        "counts_match_fixture": actual == expected,
        "membership_covers_each_file_and_directory": included
        == expected["files"] + expected["directories"],
        "exact_once_reported": plan["counts"]["exact_once"] is True,
        "package_query_totals_match_plan": first["total"]
        == last["total"]
        == plan["counts"]["packages"],
        "expected_last_page_count": len(last["packages"])
        == min(100, max(0, first["total"] - last_offset)),
        "acquisition_state_matches_fixture": (
            state == "REVIEW"
            and issues
            == [
                {
                    "severity": "info",
                    "code": "SPARSE_EXPANDED",
                    "count": spec["expected_sparse_files"],
                }
            ]
            and observation["counts"]["errors"] == 0
            and observation["counts"]["excluded"] == 0
            if spec.get("sparse")
            else state == "COMPLETE" and not issues
        ),
        "plan_ready": plan["state"] == "READY",
        "requested_hashes_match_independent_fixture": hashed == matching == spec["expected_files"]
        if spec.get("hash_files")
        else hashed == 0,
    }
    if not spec.get("sparse"):
        invariants["acquisition_complete"] = state == "COMPLETE"
    if spec["mode"] == "filesystem":
        invariants["extension_cache_matches_request"] = extensions == (
            expected["files"] if spec.get("cache_extensions") else 0
        )
        invariants["fingerprint_cache_matches_request"] = fingerprints == (
            expected["files"] if spec.get("cache_fingerprints") else 0
        )
    if spec.get("base_name") == WIDE["name"]:
        counts = observation["counts"]
        invariants["wide_frontier_spilled"] = (
            counts.get("frontier_memory_budget") == 1024 * 1024
            and counts.get("frontier_peak_entries") == WIDE["groups"]
            and counts.get("frontier_peak_bytes", 0) > 1024 * 1024
            and counts.get("frontier_spilled") == 1
        )
    if not all(invariants.values()):
        raise AssertionError({"expected": expected, "actual": actual, "invariants": invariants})
    final_footprint = workspace_footprint(workspace)
    result = {
        "acquisition_seconds": acquired - start,
        "plan_seconds": planned - plan_started,
        "acquisition_workspace": scan_footprint,
        "acquisition_state": state,
        "acquisition_issues": issues,
        "counts": actual,
        "indexed_files": {"sha256": hashed, "extension": extensions, "fingerprint": fingerprints},
        "counts_match_fixture": True,
        "invariants": invariants,
        "plan_state": plan["state"],
        "packages": plan["counts"]["packages"],
        "recorded_members": included,
        "queries": queries,
        "memory": memory,
        "progress": progress_observation,
        "traversal": {
            key: value
            for key, value in observation.get("counts", {}).items()
            if key.startswith("frontier_")
        },
        "workspace_bytes": final_footprint["logical_bytes"],
        "workspace_after_plan_and_queries": final_footprint,
        "workspace_definition": "Control files after Store connections close; logical sizes and st_blocks allocation when available. Excludes source/payload bytes and transient peaks.",
    }
    return result


def cache_worker(spec):
    """Separate fresh-process diagnostic; does not contaminate acquisition RSS."""
    sys.path.insert(0, str(spec.get("implementation_root", ROOT)))
    from archivist.application import Application
    from archivist.store import Store

    before = rss()
    started = time.perf_counter()
    with Store(
        spec["workspace"],
        create=False,
        workspace_approval=Application.review_workspace(spec["workspace"])["approval"],
    ) as store:
        for row in store.db.execute("SELECT id FROM nodes WHERE kind='directory' ORDER BY id"):
            store.path(row["id"])
        elapsed = time.perf_counter() - started
        after = rss()
        paths = store._paths
        footprint = (
            paths.object_bytes
            if hasattr(paths, "object_bytes")
            else sys.getsizeof(paths)
            + sum(sys.getsizeof(key) + sys.getsizeof(value) for key, value in paths.items())
        )
        characters = sum(len(value) for value in paths.values())
        result = {
            "seconds": elapsed,
            "entries": len(paths),
            "path_characters": characters,
            "average_characters_per_directory": characters / len(paths) if paths else 0,
            "maximum_path_characters": max(map(len, paths.values()), default=0),
            "python_cache_object_bytes": footprint,
            "memory_before": before,
            "memory_after": after,
            "cache_limits": {
                "max_entries": paths.max_entries,
                "max_key_value_bytes": paths.max_bytes,
                "accounted_key_value_bytes": paths.accounted_bytes,
            }
            if hasattr(paths, "accounted_bytes")
            else None,
            "scope": "Explicitly visits every directory path in a separate fresh worker. Python dict/key/value getsizeof total is diagnostic object size, not an exclusive allocation or process-RSS measure. Does not measure InventoryBuilder.dirs separately.",
        }
    return result


def execute_worker(kind, spec_file, timeout):
    process = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--worker", kind, str(spec_file)],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if process.returncode:
        raise RuntimeError(process.stderr[-5000:] or process.stdout[-5000:])
    return json.loads(process.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/validation/scaling-v2.json")
    parser.add_argument("--max-seconds", type=int, default=1200)
    parser.add_argument(
        "--temporary-parent",
        type=Path,
        help="Existing filesystem directory for owned fixtures; choose target storage instead of tmpfs",
    )
    parser.add_argument(
        "--million-only",
        action="store_true",
        help="Exactly 1,000,000 synthetic EFU file entries; no physical source payloads",
    )
    parser.add_argument(
        "--filesystem-million",
        nargs="?",
        const="empty",
        choices=("empty", "written", "sparse", "mixed"),
        help="Create one million files in 1,000 owned directories. The default uses empty files.",
    )
    parser.add_argument(
        "--sparse-sweep",
        action="store_true",
        help="Metadata-only 0.5, 1, 2, 5 and 10 decimal TB sparse logical sizes at a fixed 1,000 files",
    )
    parser.add_argument("--worker", nargs=2, metavar=("KIND", "SPEC"))
    parser.add_argument(
        "--filesystem-only",
        action="store_true",
        help="Actual wide/deep/hash file trees in fresh workers",
    )
    parser.add_argument("--repetitions", type=int, default=1)
    args = parser.parse_args()
    if args.max_seconds < 1:
        parser.error("--max-seconds must be positive")
    if (
        not 1 <= args.repetitions <= 10
        or sum(
            (
                args.filesystem_only,
                args.million_only,
                bool(args.filesystem_million),
                args.sparse_sweep,
            )
        )
        > 1
    ):
        parser.error("Choose one benchmark mode and between one and ten repetitions")
    if args.filesystem_million and args.repetitions != 1:
        parser.error(
            "Run one million-file fixture per invocation so owned inodes can be released between samples"
        )
    if args.worker:
        spec = json.loads(Path(args.worker[1]).read_text())
        function = application_worker if args.worker[0] == "application" else cache_worker
        print(json.dumps(function(spec)))
        return
    cases = [
        {"name": "efu-50000-fixed-tree", "mode": "efu", "shape_name": "fixed_tree", "files": 50000},
        {
            "name": "efu-100000-fixed-tree",
            "mode": "efu",
            "shape_name": "fixed_tree",
            "files": 100000,
        },
        {"name": "filesystem-10000-files-2000-dirs", "mode": "filesystem"},
        {
            "name": "efu-30000-broad-directories",
            "mode": "efu",
            "shape_name": "broad",
            "files": 30000,
        },
        {"name": "efu-8192-deep-directories", "mode": "efu", "shape_name": "deep", "files": 8192},
    ]
    if args.million_only:
        cases = [
            {
                "name": "efu-1000000-fixed-tree",
                "mode": "efu",
                "shape_name": "fixed_tree",
                "files": 1_000_000,
                "extended_queries": True,
            }
        ]
    if args.filesystem_million:
        cases = [million_case(args.filesystem_million)]
    if args.sparse_sweep:
        cases = [
            {
                "name": "sparse-%s-TB" % label,
                "mode": "filesystem",
                "groups": 100,
                "members": 10,
                "file_bytes": logical // 1000,
                "sparse": True,
            }
            for label, logical in (
                ("0.5", 500_000_000_000),
                ("1", 1_000_000_000_000),
                ("2", 2_000_000_000_000),
                ("5", 5_000_000_000_000),
                ("10", 10_000_000_000_000),
            )
        ]
    if args.filesystem_only:
        cases = [
            WIDE,
            {
                "name": "filesystem-deep",
                "mode": "filesystem",
                "groups": 4,
                "members": 1,
                "depth": 128,
                "file_bytes": 128,
            },
            {
                "name": "filesystem-hashed",
                "mode": "filesystem",
                "groups": 4,
                "members": 4,
                "file_bytes": 4 * 1024 * 1024,
                "hash_files": True,
            },
        ]
    cases = [
        {
            **case,
            "base_name": case["name"],
            "name": case["name"] + ("-r" + str(repetition + 1) if args.repetitions > 1 else ""),
            "repetition": repetition + 1,
        }
        for case in cases
        for repetition in range(args.repetitions)
    ]
    started = time.monotonic()
    checkout_digests = {}
    report = {
        "recorded_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "scope": "Single samples of synthetic inventory/planning operations in fresh processes. Million mode imports exactly 1,000,000 EFU file entries, not one million physical files. No tape, live Everything, compression, restore throughput, native GUI or cold-cache performance claim.",
        "interpretation": "Compare the 50k/100k pair at fixed topology and policy. Other shapes intentionally vary directory ratio/depth and sometimes planning policy. Peak RSS is cumulative within each worker, not additive per phase.",
        "runs": [],
        "max_seconds": args.max_seconds,
        "million_only": args.million_only,
        "filesystem_only": args.filesystem_only,
        "filesystem_million": bool(args.filesystem_million),
        "sparse_sweep": args.sparse_sweep,
        "repetitions": args.repetitions,
        "source_commit": None,
    }
    if args.filesystem_only:
        report["scope"] = (
            "Repeated actual wide/deep/hashed filesystem scans and planning in fresh workers. Recently created warm fixtures; no cold-cache, physical-device, tape or million-physical-file throughput claim."
        )
        report["interpretation"] = (
            "Compare medians and observed maxima on the recorded host. Three samples do not estimate a tail distribution. Whole-worker peak RSS includes planning; frontier byte metrics describe only queued paths."
        )
    if args.filesystem_million:
        report["scope"] = (
            f"One million actual files ({args.filesystem_million}). Recently created warm fixture. No physical disk qualification."
        )
        report["interpretation"] = (
            "Compare allocation and workspace separately. Only written hashes all files. Mixed enables both metadata caches and rotates directory sizes, including holes."
        )
    if args.sparse_sweep:
        report["scope"] = (
            "Fixed 1,000-file metadata-only sparse size sweep; no content reads, dense payload, physical throughput or real TB-scale qualification."
        )
        report["interpretation"] = (
            "Compare logical bytes at fixed entry count; report source file allocation separately when observable. Sparse files do not model dense media."
        )
    try:
        with tempfile.TemporaryDirectory(
            prefix="archivist-scaling-", dir=args.temporary_parent
        ) as temporary:
            base = Path(temporary)
            report["temporary_root_removed_after_run"] = str(base)
            available = shutil.disk_usage(base).free
            if available < 2 * 1024**3:
                raise RuntimeError("Benchmark requires 2 GiB available for bounded owned fixtures")
            if args.filesystem_million:
                if available < 5 * 1024**3:
                    raise RuntimeError("Million-file fixture requires 5 GiB available")
                allocation_unit = 4096
                if hasattr(os, "statvfs"):
                    fs = os.statvfs(base)
                    allocation_unit = max(allocation_unit, fs.f_frsize)
                    if fs.f_files and fs.f_favail < 1_020_000:
                        raise RuntimeError(
                            "Million-file fixture requires at least 1,020,000 free inodes"
                        )
                if args.filesystem_million in ("written", "mixed") and available < (
                    5 * 1024**3 + 1_000_000 * allocation_unit
                ):
                    raise RuntimeError("Insufficient scratch for data blocks plus fixture space")
            implementation = base / "implementation"
            checkout_digests = snapshot_implementation(implementation)
            report.update(freeze_benchmark_identity(implementation, checkout_digests))
            report["implementation_frozen"] = True
            report["environment"] = environment(base)
            for case in cases:
                directory = base / case["name"]
                directory.mkdir()
                spec = fixture(case, directory)
                spec["workspace"] = str(directory / "workspace")
                spec["implementation_root"] = str(implementation)
                spec_file = directory / "case.json"
                spec_file.write_text(json.dumps(spec))
                remaining = args.max_seconds - (time.monotonic() - started)
                if remaining < 1:
                    report["runs"].append({"name": case["name"], "status": "NOT_RUN_TIME_BUDGET"})
                    break
                try:
                    measurement = execute_worker(
                        "application",
                        spec_file,
                        min(
                            900
                            if args.million_only or args.filesystem_million
                            else 300
                            if args.filesystem_only
                            else 90,
                            remaining,
                        ),
                    )
                    remaining = args.max_seconds - (time.monotonic() - started)
                    if remaining < 1:
                        raise TimeoutError("Time budget expired before cache diagnostic")
                    cache = execute_worker("cache", spec_file, min(45, remaining))
                    run = {
                        "name": case["name"],
                        "status": "COMPLETE",
                        "fixture": spec,
                        "measurement": measurement,
                        "directory_cache_probe": cache,
                    }
                except (subprocess.TimeoutExpired, RuntimeError, TimeoutError) as exc:
                    run = {
                        "name": case["name"],
                        "status": "INCOMPLETE",
                        "fixture": spec,
                        "error": str(exc),
                    }
                report["runs"].append(run)
                print(
                    json.dumps(
                        {
                            "case": run["name"],
                            "status": run["status"],
                            "measurement": run.get("measurement"),
                        }
                    ),
                    flush=True,
                )
            report["temporary_root_removed_after_run"] = str(base)
            report["source_unchanged_during_run"] = all(
                file_hash(implementation / path) == value
                for path, value in report["tested_source_sha256"].items()
            )
    except (Exception, KeyboardInterrupt) as exc:
        report["setup_or_cleanup_error"] = {"type": type(exc).__name__, "message": str(exc)}
        report["interrupted"] = isinstance(exc, KeyboardInterrupt)
    removed = report.get("temporary_root_removed_after_run")
    report["temporary_root_exists_after_cleanup"] = bool(removed and Path(removed).exists())
    report["elapsed_total_seconds"] = time.monotonic() - started
    report["repeat_summary"] = {}
    for name in sorted({case["base_name"] for case in cases}):
        samples = [
            run["measurement"]
            for run in report["runs"]
            if run.get("fixture", {}).get("base_name") == name and run["status"] == "COMPLETE"
        ]
        if samples:
            report["repeat_summary"][name] = {
                "completed_samples": len(samples),
                **{
                    key: {
                        "median": statistics.median(sample[key] for sample in samples),
                        "maximum": max(sample[key] for sample in samples),
                    }
                    for key in ("acquisition_seconds", "plan_seconds", "workspace_bytes")
                },
            }
    report["working_tree_still_matches_tested_snapshot"] = bool(checkout_digests) and all(
        (ROOT / path).is_file() and file_hash(ROOT / path) == value
        for path, value in checkout_digests.items()
    )
    report["state"] = (
        "PASS"
        if (
            len(report["runs"]) == len(cases)
            and all(
                run["status"] == "COMPLETE" and all(run["measurement"]["invariants"].values())
                for run in report["runs"]
            )
            and report.get("source_unchanged_during_run", False)
            and not report["temporary_root_exists_after_cleanup"]
            and "setup_or_cleanup_error" not in report
        )
        else "FAIL"
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print("REPORT=" + str(args.output))
    if report["state"] != "PASS":
        raise SystemExit(130 if report.get("interrupted") else 1)


if __name__ == "__main__":
    main()
