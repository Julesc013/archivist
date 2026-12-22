"""One-pass, non-executable inventory reports. No source payloads or durable catalogue."""

from __future__ import annotations

from collections import Counter
import gzip
import hashlib
import json
import os
from pathlib import Path

from . import composition, inventory
from .planning import MAX_GROUP_DEPTH
from .recovery import publish_new
from .traversal import DirectoryFrontier, MAX_PATH_BYTES
from .util import (
    Problem,
    canonical,
    disjoint,
    fsync_dir,
    hash_file,
    no_links,
    rel_parts,
    require,
    root_identity,
    uid,
)

FORMAT = "ArchivistSummary/1"
HEAD_BYTES = 128 * 1024
DEFAULT_QUEUE = 16 * 1024**2


def options(args):
    require(
        isinstance(args, dict)
        and set(args) <= {"root", "snapshot_id", "depth", "mix", "cross_mounts", "queue_bytes"},
        "SUMMARY_OPTIONS",
        "Unknown summary option",
    )
    live = "root" in args
    require(live != ("snapshot_id" in args), "SUMMARY_OPTIONS", "Select a source or one saved scan")
    name = args["root" if live else "snapshot_id"]
    require(
        isinstance(name, str) and name and "\0" not in name,
        "SUMMARY_OPTIONS",
        "Choose a source or scan ID",
    )
    depth = args.get("depth", 1)
    require(
        depth == "all" or type(depth) is int and 0 <= depth <= MAX_GROUP_DEPTH,
        "SUMMARY_DEPTH",
        f"Use all or a depth from 0 to {MAX_GROUP_DEPTH}",
    )
    mix = args.get("mix", True)
    queue = args.get("queue_bytes", DEFAULT_QUEUE)
    require(
        type(mix) is bool
        and type(args.get("cross_mounts", False)) is bool
        and (live or not args.get("cross_mounts")),
        "SUMMARY_OPTIONS",
        "Invalid classification or mount policy",
    )
    require(
        type(queue) is int and 1024 <= queue <= 1024**3,
        "SUMMARY_LIMIT",
        "Queue budget must be 1 KiB to 1 GiB",
    )
    return depth, mix, queue


def totals(mix):
    return dict(
        files=0,
        directories=0,
        logical_bytes=0,
        largest_file=0,
        tar_padding=0,
        tar_member_budget=0,
        **({"groups": {}} if mix else {}),
    )


class Summary:
    """The walk drains each branch before its siblings. Only one rollup is live."""

    def __init__(self, args, emit, progress):
        self.depth, self.mix, self.queue = options(args)
        self.bound = MAX_GROUP_DEPTH + 1 if self.depth == "all" else self.depth
        self.emit, self.progress = emit, progress
        self.total = totals(self.mix)
        self.active = None
        self.counts = Counter()
        self.issues = Counter()
        self.pending = []
        self.rows = []
        self.row_bytes = self.records = self.shown = self.rolled = 0
        self.depth_here = 0
        self.live = "root" in args
        self.errors = 0

    def record(self, row):
        self.records += 1
        if self.emit:
            self.emit(row)
        elif len(self.rows) < 100 and self.row_bytes < HEAD_BYTES:
            self.row_bytes += len(canonical(row))
            if self.row_bytes <= HEAD_BYTES:
                self.rows.append(row)

    def close_branch(self):
        if self.active is not None:
            self.record(self.active)
            self.rolled += 1
            self.active = None

    def begin_directory(self, key, anchored):
        # The walk always pops the last eligible directory it discovered.
        self.depth_here = key.count("/") + 1 if key else 0
        if 0 < self.depth_here <= self.bound:
            self.close_branch()
            if self.depth_here == self.bound:
                self.active = {"record": "subtree", "path": key, **totals(self.mix)}
            else:
                self.record({"record": "directory", "path": key})
        self.total["directories"] += 1
        if self.active is not None:
            self.active["directories"] += 1
        if self.live:
            expected = self.pending.pop()
            if anchored:
                return expected

    def add(self, path, kind, size=0, eligible=True, device=None, inode=None, **unused):
        if not eligible:
            return
        if self.live and path:
            rel_parts(path, max_bytes=MAX_PATH_BYTES)
        if kind == "directory":
            # Bound the number of identities as well as the encoded path stack.
            require(
                len(self.pending) < self.queue // 256,
                "SUMMARY_LIMIT",
                "Too many pending folders for this RAM budget",
            )
            self.pending.append((str(device), str(inode)))
        elif kind == "file":
            self.file(path, size)

    def file(self, path, size):
        require(type(size) is int and 0 <= size < 2**63, "SUMMARY_LIMIT", "Unsupported file size")
        cost = inventory.tar_cost(size, len(path.encode()) + 80)
        require(
            self.total["tar_member_budget"] + cost < 2**63,
            "SUMMARY_LIMIT",
            "Total exceeds the supported inventory range",
        )
        name = path.rpartition("/")[2]
        if self.mix:
            ext, category = inventory.classify(name)
        for bucket in (self.total, self.active):
            if bucket is None:
                continue
            bucket["files"] += 1
            bucket["logical_bytes"] += size
            bucket["largest_file"] = max(bucket["largest_file"], size)
            bucket["tar_padding"] += (-size) % 512
            bucket["tar_member_budget"] += cost
            if self.mix:
                composition.include(bucket["groups"], size, category, ext, name)
        if self.depth_here < self.bound:
            self.record({"record": "file", "path": path, "size": size})
            self.shown += 1

    def issue(self, path, code, detail="", severity="warning", node_id=None):
        self.issues[code] += 1
        self.errors += int(severity == "error")
        if self.active is not None:
            problems = self.active.setdefault("issues", {})
            problems[code] = problems.get(code, 0) + 1

    def finish(self):
        self.close_branch()
        require(not self.pending, "SUMMARY_LIMIT", "Unprocessed directory identities")
        return {
            "format": FORMAT,
            "state": "INCOMPLETE" if self.errors else "REVIEW" if self.issues else "COMPLETE",
            "depth": self.depth,
            "executable": False,
            "payload_bytes_read": 0,
            "totals": self.total,
            "issues": dict(self.issues),
            "errors": self.errors,
            "named_files": self.shown,
            "summarised_files": self.total["files"] - self.shown,
            "collapsed_folders": self.rolled,
            "records": self.records,
            **(
                {}
                if self.emit
                else {"preview": self.rows, "truncated": self.records > len(self.rows)}
            ),
        }


def recorded(store, snapshot, summary, progress):
    """Iterative walk of the parent index, including empty eligible folders."""
    scan = store.need("snapshots", snapshot)
    require(scan["state"] in ("COMPLETE", "REVIEW"), "SUMMARY_SCAN", "Select a completed scan")
    root = store.one(
        "SELECT id,snapshot_key FROM nodes WHERE snapshot_key=(SELECT id FROM observation_keys WHERE snapshot_id=?) AND parent IS NULL",
        (snapshot,),
    )
    require(root is not None, "SCAN_ROOT", "Missing inventory root")
    expected = json.loads(scan["counts"])
    progress.phase("Summarise saved scan", expected.get("eligible_files"), "files")
    pending = [root["id"]]
    while pending:
        progress.check()
        ident = pending.pop()
        path = store.path(ident)
        summary.begin_directory(path, False)
        prefix = path + "/" if path else ""
        for row in store.db.execute(
            "SELECT id,name,kind,size FROM nodes WHERE snapshot_key=? AND parent=? AND eligible=1 ORDER BY name",
            (root["snapshot_key"], ident),
        ):
            progress.check()
            if row["kind"] == "directory":
                require(
                    len(pending) < summary.queue // 64,
                    "SUMMARY_LIMIT",
                    "Too many pending folders for this RAM budget",
                )
                pending.append(row["id"])
            elif row["kind"] == "file":
                summary.file(prefix + row["name"], row["size"])
                progress.update(summary.total["files"])
    for row in store.db.execute(
        "SELECT code,severity,COUNT(*) n FROM issues WHERE snapshot_id=? GROUP BY code,severity",
        (snapshot,),
    ):
        summary.issues[row["code"]] += row["n"]
        if row["severity"] == "error":
            summary.errors += row["n"]
    require(
        (summary.total["files"], summary.total["logical_bytes"])
        == (expected["eligible_files"] or 0, expected["eligible_bytes"]),
        "SUMMARY_SCAN",
        "Recorded totals differ from the visible inventory",
    )
    return {
        **summary.finish(),
        "basis": "recorded",
        "backend": scan["backend"],
        "scope": "Recorded eligible entries only. Original coverage and exclusions still apply.",
    }


def run(store, args, progress, emit=None):
    summary = Summary(args, emit, progress)
    if not summary.live:
        require(store is not None, "SUMMARY_SCAN", "Open a project to inspect its scan")
        return recorded(store, args["snapshot_id"], summary, progress)
    root = no_links(Path(args["root"]))
    require(root.is_dir(), "SOURCE_DIR", "Source must be a directory")
    if store is not None:
        require(
            disjoint(root, store.root),
            "SOURCE_WORKSPACE",
            "Choose a source outside the control workspace",
        )
    identity = root_identity(root)
    result = inventory.walk_filesystem(
        summary,
        root,
        None,
        DirectoryFrontier(None, summary.queue),
        progress,
        args.get("cross_mounts", False),
        show_paths=False,
    )
    require(root_identity(root) == identity, "SOURCE_CHANGED", "Source changed during the summary")
    return {
        **result,
        "basis": "live",
        "backend": "filesystem",
        "scope": "Live metadata only. No content, portable collision or point-in-time check.",
        "cross_mounts": args.get("cross_mounts", False),
        "frontier_peak_bytes": summary.counts["frontier_peak_bytes"],
    }


def export(store, args, output, progress, checked_source=None):
    """Stream to a new object, read its decoded bytes back, then publish once."""
    options(args)
    dest = no_links(Path(output), missing_ok=True)
    require(not dest.exists(), "EXPORT_EXISTS", "Choose a new output")
    if "root" in args:
        require(
            disjoint(dest, no_links(Path(args["root"]))),
            "EXPORT_SOURCE",
            "Choose an output outside the source",
        )
        require(
            checked_source == root_identity(no_links(Path(args["root"]))),
            "SOURCE_CHANGED",
            "Source changed after summary approval",
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name("." + dest.name + ".partial-" + uid("summary"))
    expected = hashlib.sha256()
    with tmp.open("xb") as stream:
        with gzip.GzipFile(
            filename="", mode="wb", fileobj=stream, compresslevel=3, mtime=0
        ) as archive:

            def emit(record):
                data = canonical(record) + b"\n"
                expected.update(data)
                try:
                    archive.write(data)
                except OSError as exc:
                    # A failed report must never become a source exclusion.
                    raise Problem(
                        "SUMMARY_OUTPUT", "Cannot write summary", reason=str(exc)
                    ) from exc

            emit(
                {
                    "format": FORMAT,
                    "record": "header",
                    "depth": args.get("depth", 1),
                    "mix": args.get("mix", True),
                    "executable": False,
                }
            )
            result = run(store, args, progress, emit)
            emit({"record": "totals", **result})
        stream.flush()
        os.fsync(stream.fileno())
    progress.phase("Check compressed summary", None, "bytes")
    actual = hashlib.sha256()
    with gzip.open(tmp, "rb") as src:
        while chunk := src.read(1024**2):
            progress.check()
            actual.update(chunk)
            progress.advance(len(chunk))
    require(expected.digest() == actual.digest(), "SUMMARY_OUTPUT", "Summary readback differs")
    progress.check()
    checksum = hash_file(tmp)
    if "root" in args:
        require(
            root_identity(no_links(Path(args["root"]))) == checked_source,
            "SOURCE_CHANGED",
            "Source changed before report publication",
        )
    progress.check()
    publish_new(tmp, dest)
    fsync_dir(dest.parent)
    return {
        **result,
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "sha256": checksum,
        "readback": True,
    }
