"""Streaming acquisition and normalized evidence. Index observations are not snapshots."""

from __future__ import annotations

from .node_schema import HASH_VALUE, encode_hash
from . import execution_evidence, node_schema, quantities, recovery
import csv
from contextlib import ExitStack
from itertools import chain, groupby, islice
from operator import itemgetter
import datetime as dt
import hashlib
import io
import json
import ntpath
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path
from .path_cache import PathCache
from . import resources
from .recovery import transfer_blocks
from .traversal import MAX_PATH_BYTES, DirectoryCursor, DirectoryFrontier
from .util import (
    DigestReader,
    regular_identity,
    Problem,
    canonical,
    collision_key,
    is_link,
    no_links,
    now,
    portable_name,
    regular_source,
    rel_parts,
    require,
    root_identity,
    uid,
    within,
)

TEXT = frozenset(
    "txt text md rst csv tsv json jsonl xml yaml yml ini cfg conf log sql html htm css js mjs ts tsx jsx py pyw pyi c cc cpp cxx h hpp cs java go rs rb sh bash zsh ps1 psm1 bat cmd lua toml tex srt vtt svg".split()
)
COMPRESSED = frozenset(
    "jpg jpeg png webp avif heic heif mp3 aac m4a flac ogg opus mp4 mkv mov avi webm m4v zip 7z rar gz bz2 xz zst lz4 woff2 docx xlsx pptx".split()
)
ATTRS = {
    "R": 1,
    "H": 2,
    "S": 4,
    "D": 16,
    "A": 32,
    "V": 64,
    "N": 128,
    "T": 256,
    "L": 1024,
    "C": 2048,
    "O": 4096,
    "I": 8192,
    "E": 16384,
    "X": 131072,
    "P": 524288,
    "U": 1048576,
    "M": 4194304,
}
RISK_ATTRIBUTES = 0x1000 | 0x4000 | 0x40000 | 0x400000


def classify(name):
    ext = name.rsplit(".", 1)[1].lower() if "." in name and not name.startswith(".") else ""
    return ext, "text" if ext in TEXT else "compressed" if ext in COMPRESSED else "unknown"


# The immutable inventory already stores every input to a leaf fingerprint.
# Only a directory needs the ordered digests of its descendants.
FINGERPRINT_FIELDS = (
    "name",
    "kind",
    "size",
    "mtime_ns",
    "ctime_ns",
    "mode",
    "attributes",
    "eligible",
    "sha256",
    "inferred",
)


def metadata_hash(row):
    return hashlib.sha256(canonical({key: row[key] for key in FINGERPRINT_FIELDS}))


def node_digest(row):
    saved = row["digest"]
    if saved is not None:
        require(
            isinstance(saved, bytes) and len(saved) == 32,
            "NODE_DIGEST",
            "Invalid inventory fingerprint",
        )
        return saved
    require(
        "kind" in row.keys() and row["kind"] != "directory",
        "NODE_DIGEST",
        "Missing required inventory fingerprint",
    )
    return metadata_hash(row).digest()


def tar_cost(size, path_bytes=0):
    # Conservative PAX/header/padding estimate; output is still measured and gated.
    return ((size + 511) // 512) * 512 + 1536 + ((path_bytes + 512 + 511) // 512) * 512


def parse_attributes(value):
    value = str(value or "").strip()
    if re.fullmatch(r"(?:\d+|0[xX][0-9a-fA-F]+)", value):
        result = int(value, 16 if value[:2].lower() == "0x" else 10)
        require(0 <= result <= 0xFFFFFFFF, "ATTR_RANGE", "Attributes outside DWORD range")
        return result
    require(
        value and all(c.upper() in ATTRS for c in value),
        "ATTR_FORMAT",
        "Unknown or missing Everything attributes",
        value=value,
    )
    result = 0
    for c in value.upper():
        result |= ATTRS[c]
    return result


def timestamp_ns(value):
    value = str(value or "").strip()
    if not value:
        return None
    if value.isdigit():
        result = (int(value) - 116444736000000000) * 100
    else:
        try:
            stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                return None
            delta = stamp.astimezone(dt.timezone.utc) - dt.datetime(
                1970, 1, 1, tzinfo=dt.timezone.utc
            )
            result = ((delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds) * 1000
        except (ValueError, OverflowError):
            return None
    return result if -(2**63) <= result < 2**63 else None


def windows_relative(full, root):
    full, root = ntpath.normpath(full), ntpath.normpath(root)
    require(
        ntpath.isabs(full) and ntpath.isabs(root),
        "ABSOLUTE_PATH",
        "Everything export paths must be absolute",
    )
    if ntpath.normcase(full) == ntpath.normcase(root):
        return ""
    prefix = root.rstrip("\\") + "\\"
    if not ntpath.normcase(full).startswith(ntpath.normcase(prefix)):
        return None
    relative = full[len(prefix) :].replace("\\", "/")
    rel_parts(relative)
    return relative


# Bound the working set for a single wide directory. A block always
# contains at most this many component names, never complete paths.
FOLD_BATCH = 4096


class InventoryBuilder:
    def __init__(
        self,
        store,
        root,
        label,
        backend,
        provenance,
        progress,
        source_id=None,
        *,
        check_source=None,
    ):
        self.s, self.p = store, progress
        self.check_source = check_source
        self.cache_fingerprints = provenance.get("cache_fingerprints", True)
        self.cache_extensions = provenance.get("cache_extensions", True)
        self.file_name_bytes = self.directory_name_bytes = self.extension_bytes = 0
        # Discovery must retain a reachable leaf even when the current archive
        # profile cannot publish it. Input formats keep their own smaller limit.
        self.path_limit = (
            MAX_PATH_BYTES if backend == "filesystem" else recovery.MAX_MEMBER_PATH_BYTES
        )
        self.sid = source_id or uid("source")
        if source_id:
            existing = store.need("sources", source_id)
            require(
                os.path.normcase(os.path.abspath(existing["root"]))
                == os.path.normcase(os.path.abspath(str(root))),
                "SOURCE_BINDING",
                "Source ID is registered to a different root; explicitly bind it first",
            )
        else:
            if backend == "legacy-import":
                # An old record is evidence, never a request to access its source.
                identity = {"unbound": True, "legacy": True}
            else:
                identity = root_identity(Path(root)) if Path(root).is_dir() else {"unbound": True}
            store.db.execute(
                "INSERT INTO sources VALUES (?,?,?,?,?)",
                (
                    self.sid,
                    label or Path(root).name or str(root),
                    str(root),
                    canonical(identity).decode(),
                    now(),
                ),
            )
        self.id = uid("scan")
        store.db.execute(
            "INSERT INTO snapshots(id,source_id,state,backend,started,provenance) VALUES (?,?,?,?,?,?)",
            (self.id, self.sid, "RUNNING", backend, now(), canonical(provenance).decode()),
        )
        self.snapshot_key = store.db.execute(
            "INSERT INTO observation_keys(snapshot_id) VALUES(?)", (self.id,)
        ).lastrowid
        self.dirs: PathCache[str, int] = PathCache()
        self.counts = {
            "input_rows": 0,
            "accepted_rows": 0,
            "excluded_rows": 0,
            "outside_root_rows": 0,
            "invalid_rows": 0,
        }
        # Bound every nonnegative subtotal before SQLite SUM or plan padding.
        from .planning import PACKAGE_OVERHEAD

        self.p.start_inventory()
        self.observed_bytes = 0
        self.member_limit = quantities.SIGNED_MAX - PACKAGE_OVERHEAD
        self.total_budget = 0
        self.pending = 0
        self.ensure_dir("")
        store.commit()

    def begin_directory(self, key, anchored):
        if anchored:
            row = self.s.one(
                "SELECT device,inode FROM observed_nodes WHERE id=?", (self.ensure_dir(key),)
            )
            return row["device"], row["inode"]

    def ensure_dir(self, path):
        if path in self.dirs:
            return self.dirs[path]
        parts = rel_parts(path, True, max_bytes=self.path_limit)
        # Resolve a cold miss component by component. Caching every growing
        # prefix would copy quadratic bytes, even when the cache evicts them.
        parent = None
        for index, name in enumerate([""] + parts):
            old = self.s.one(
                "SELECT id,kind FROM nodes WHERE snapshot_key=? AND parent IS ? AND name=?",
                (self.snapshot_key, parent, name),
            )
            if old:
                if old["kind"] != "directory":
                    raise Problem(
                        "ANCESTRY",
                        "A non-directory is used as a parent",
                        path="/".join(parts[:index]),
                    )
                parent = old["id"]
            else:
                parent = self.s.db.execute(
                    "INSERT INTO nodes(snapshot_key,parent,name,kind,eligible,inferred) VALUES (?,?,?,'directory',1,1)",
                    (self.snapshot_key, parent, name),
                ).lastrowid
                self.directory_name_bytes += len(name.encode("utf-8"))
        self.dirs[path] = parent
        return parent

    def add(
        self,
        path,
        kind,
        size=0,
        mtime_ns=None,
        ctime_ns=None,
        mode=None,
        device=None,
        inode=None,
        attributes=0,
        eligible=True,
        sha256=None,
        inferred=False,
    ):
        parts = rel_parts(path, kind == "directory", max_bytes=self.path_limit)
        name = parts[-1] if parts else ""
        parent = self.ensure_dir("/".join(parts[:-1])) if parts else None
        prior = self.s.one(
            "SELECT id,kind,inferred FROM nodes WHERE snapshot_key=? AND parent IS ? AND name=?",
            (self.snapshot_key, parent, name),
        )
        require(
            not prior
            or (prior["kind"] == "directory" and kind == "directory" and prior["inferred"]),
            "DUPLICATE",
            "Duplicate or conflicting inventory path",
            path=path,
        )
        require(
            type(size) is int and 0 <= size < 2**63, "SIZE_RANGE", "Invalid file size", path=path
        )
        require(
            (mode is None or type(mode) is int and 0 <= mode <= 0o7777)
            and type(attributes) is int
            and 0 <= attributes <= 0xFFFFFFFF,
            "METADATA_RANGE",
            "Invalid mode or filesystem attributes",
            path=path,
        )
        observed = size if kind == "file" else 0
        cost = tar_cost(size, len(path.encode("utf-8")) + 80) if eligible and kind == "file" else 0
        require(
            cost <= self.member_limit,
            "INVENTORY_RANGE",
            "The individual padded member cost exceeds the package record range",
            path=path,
        )
        invalid_times = []
        for field, value in (("mtime_ns", mtime_ns), ("ctime_ns", ctime_ns)):
            if value is not None and (type(value) is not int or not -(2**63) <= value < 2**63):
                invalid_times.append((field, value))
                if field == "mtime_ns":
                    mtime_ns = None
                else:
                    ctime_ns = None
        ext, cls = classify(name)
        # Adding a digest later expands every SQLite record after its page
        # has filled. Form the leaf at final width on the first insert.
        leaf = None
        if self.cache_fingerprints and kind != "directory":
            leaf = metadata_hash(
                dict(
                    name=name,
                    kind=kind,
                    size=size,
                    mtime_ns=mtime_ns,
                    ctime_ns=ctime_ns,
                    mode=mode,
                    attributes=attributes,
                    eligible=int(eligible),
                    sha256=sha256,
                    inferred=int(inferred),
                )
            ).digest()
        values = (
            kind,
            size,
            mtime_ns,
            ctime_ns,
            mode,
            node_schema.identity(device),
            node_schema.identity(inode),
            attributes,
            int(eligible),
            ext if self.cache_extensions else "",
            cls,
            encode_hash(sha256),
            int(inferred),
            size if cost else 0,
            int(bool(cost)),
            cost,
            size if cost and cls == "text" else 0,
            leaf,
        )
        if prior:
            ident = prior["id"]
            self.s.db.execute(
                "UPDATE nodes SET kind=?,size=?,mtime_ns=?,ctime_ns=?,mode=?,device=?,inode=?,attributes=?,eligible=?,extension=?,class=?,sha256=?,inferred=?,total_bytes=?,total_files=?,total_cost=?,text_bytes=?,digest=? WHERE id=?",
                values + (ident,),
            )
        else:
            ident = self.s.db.execute(
                "INSERT INTO nodes(snapshot_key,parent,name,kind,size,mtime_ns,ctime_ns,mode,device,inode,attributes,eligible,extension,class,sha256,inferred,total_bytes,total_files,total_cost,text_bytes,digest) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (self.snapshot_key, parent, name) + values,
            ).lastrowid
        if kind == "file":
            self.file_name_bytes += len(name.encode("utf-8"))
            self.extension_bytes += len(ext.encode("utf-8"))
            self.p.observe_file(cls, size)
        elif kind == "directory" and not prior:
            self.directory_name_bytes += len(name.encode("utf-8"))
        self.observed_bytes += observed
        self.total_budget += cost
        for field, value in invalid_times:
            self.issue(
                path,
                "TIMESTAMP_RANGE",
                f"{field}={value} cannot be stored as signed 64-bit nanoseconds. "
                "Review the source metadata before building.",
                "error",
                ident,
            )
        if kind == "directory":
            self.dirs[path] = ident
        if name and not portable_name(name):
            self.s.issue(
                self.id,
                path,
                "NONPORTABLE_NAME",
                "This name is not safely representable on Windows; ordinary portable execution is blocked",
                "error",
                ident,
            )
        self.pending += 1
        if self.pending >= 2000:
            self.p.check_space()
            self.s.commit()
            self.pending = 0
        return ident

    def issue(self, path, code, detail="", severity="warning", node_id=None):
        self.s.issue(self.id, path, code, detail, severity, node_id)
        self.p.event("ERROR" if severity == "error" else "WARN", code, path=path)

    def failed(self, exc):
        # The original source or scratch failure is primary even when the
        # database cannot record it. A failed or interrupted scan is unusable.
        try:
            self.s.db.execute(
                "UPDATE snapshots SET state='FAILED',completed=?,counts=? WHERE id=?",
                (now(), canonical(self.counts).decode(), self.id),
            )
            self.s.commit()
        except Exception as secondary:
            description = str(secondary)[:500]
            if isinstance(exc, Problem):
                exc.detail["scan_record_error"] = description
            else:
                exc.scan_record_error = description

    def portable_names(self):
        """Preserve (parent, NFC casefold, name) order with bounded buffers.

        Seek the parent/name index between this observation's ID bounds.
        Parent IDs are global. Keep a separate observation filter in case
        concurrent or imported ranges overlap. Roots sort before all children.
        """
        db = self.s.db
        bounds = node_schema.bounds(db, self.snapshot_key)
        rows = chain(
            db.execute(
                "SELECT id,parent,name FROM nodes WHERE snapshot_key=? AND parent IS NULL",
                (self.snapshot_key,),
            ),
            db.execute(
                "SELECT id,parent,name FROM nodes INDEXED BY node_name "
                "WHERE parent BETWEEN ? AND ? AND snapshot_key=? ORDER BY parent,name",
                (*bounds, self.snapshot_key),
            ),
        )
        scratch = None
        with ExitStack() as contexts:
            for parent, siblings in groupby(rows, itemgetter(1)):
                self.p.check()
                records = ((collision_key(name), name, ident) for ident, _, name in siblings)
                batch = list(islice(records, FOLD_BATCH + 1))
                if len(batch) <= FOLD_BATCH:
                    for folded, name, ident in sorted(batch):
                        yield ident, parent, name, folded
                    continue
                if scratch is None:
                    if self.s.root is not None:
                        contexts.enter_context(recovery.scratch_scope(self.s.root))
                    scratch = contexts.enter_context(
                        self.s.temporary_database("archivist-portability-")
                    )
                    contexts.enter_context(self.p.sqlite(scratch))
                    scratch.execute(
                        "CREATE TABLE names(folded TEXT, name TEXT, id INTEGER, "
                        "PRIMARY KEY(folded,name)) WITHOUT ROWID"
                    )
                while batch:
                    self.p.check()
                    scratch.executemany("INSERT INTO names VALUES(?,?,?)", batch)
                    batch = list(islice(records, FOLD_BATCH))
                for ident, name, folded in scratch.execute(
                    "SELECT id,name,folded FROM names ORDER BY folded,name"
                ):
                    yield ident, parent, name, folded
                scratch.execute("DELETE FROM names")

    def finish(self, *, commit=True):
        self.p.phase("Reconcile", None, "entries")
        # All parent IDs precede child IDs, including inferred directories.
        directory_eligibility: PathCache[int, int] = PathCache()
        n = directories = 0
        for row in self.s.ordered_nodes(self.id):
            r = dict(row)
            n += 1
            parent_eligible = directory_eligibility.get(r["parent"])
            if r["parent"] is not None and parent_eligible is None:
                parent_eligible = self.s.one(
                    "SELECT eligible FROM nodes WHERE id=?", (r["parent"],)
                )["eligible"]
                directory_eligibility[r["parent"]] = parent_eligible
            path = self.s.observed_path(r)
            if parent_eligible == 0 and r["eligible"]:
                r["eligible"] = 0
                leaf = metadata_hash(r).digest() if r["digest"] is not None else None
                self.s.db.execute(
                    "UPDATE nodes SET eligible=0,total_bytes=0,total_files=0,total_cost=0,text_bytes=0,digest=? WHERE id=?",
                    (leaf, r["id"]),
                )
                self.issue(
                    path,
                    "EXCLUDED_ANCESTOR",
                    "Parent is excluded",
                    node_id=r["id"],
                )
            if r["kind"] == "directory":
                directories += 1
                directory_eligibility[r["id"]] = r["eligible"]
            self.p.update(n, path)
        del directory_eligibility
        previous = previous_id = None
        for ident, parent, _, folded in self.portable_names():
            key = (parent, folded)
            if key == previous:
                self.issue(
                    self.s.path(ident),
                    "PORTABLE_COLLISION",
                    "Case or Unicode-normalisation collision with node " + str(previous_id),
                    "error",
                    ident,
                )
            previous, previous_id = key, ident
        self.p.phase("Aggregate", directories, "directories")
        # Both projections stream the parent/name index. Derive
        # uncached leaves once, in the same sibling order as cached scans.
        fields = (
            "name,digest"
            if self.cache_fingerprints
            else "name,digest,"
            + ",".join(HASH_VALUE if key == "sha256" else key for key in FINGERPRINT_FIELDS[1:])
        )
        # Retain native summation for ordinary trees. A wide subtree may
        # contain both INTEGER and extended child counts in any order.
        byte_sum = (
            "ap2_sum"
            if max(self.observed_bytes, self.total_budget) > quantities.SIGNED_MAX
            else "SUM"
        )
        for done, row in enumerate(
            self.s.ordered_nodes(self.id, descending=True, directories_only=True), 1
        ):
            totals = self.s.db.execute(
                f"SELECT COALESCE({byte_sum}(total_bytes),0), COALESCE(SUM(total_files),0), "
                f"COALESCE({byte_sum}(total_cost),0), COALESCE({byte_sum}(text_bytes),0) "
                "FROM nodes WHERE parent=? AND eligible=1",
                (row["id"],),
            ).fetchone()
            h = metadata_hash(row)
            for index, child in enumerate(
                self.s.db.execute(
                    f"SELECT {fields} FROM nodes WHERE snapshot_key=? AND parent=? ORDER BY name",
                    (self.snapshot_key, row["id"]),
                )
            ):
                if index % 1024 == 0:
                    self.p.check()
                h.update(canonical(child["name"]))
                h.update(node_digest(child))
            self.s.db.execute(
                "UPDATE nodes SET total_bytes=?,total_files=?,total_cost=?,text_bytes=?,digest=? WHERE id=?",
                tuple(totals) + (h.digest(), row["id"]),
            )
            self.p.update(done)
        counts = self.s.one(
            "SELECT COUNT(*) AS observations, SUM(kind='file') AS files, SUM(kind='directory') AS directories, "
            f"COALESCE({byte_sum}(CASE WHEN kind='file' THEN size ELSE 0 END),0) AS observed_bytes, "
            f"COALESCE({byte_sum}(CASE WHEN kind='file' AND eligible=1 THEN size ELSE 0 END),0) AS eligible_bytes, "
            "SUM(kind='file' AND eligible=1) AS eligible_files, SUM(eligible=0) AS excluded "
            "FROM observed_nodes WHERE snapshot_id=?",
            (self.id,),
        )
        for field in ("observed_bytes", "eligible_bytes"):
            counts[field] = quantities.decode(counts[field])
        counts.update(self.counts)
        counts.update(
            file_name_bytes=self.file_name_bytes,
            directory_name_bytes=self.directory_name_bytes,
            extension_bytes=self.extension_bytes,
        )
        counts["issues"] = self.s.db.execute(
            "SELECT COUNT(*) FROM issues WHERE snapshot_id=?", (self.id,)
        ).fetchone()[0]
        counts["errors"] = self.s.db.execute(
            "SELECT COUNT(*) FROM issues WHERE snapshot_id=? AND severity='error'", (self.id,)
        ).fetchone()[0]
        root = self.s.one(
            "SELECT * FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL", (self.id,)
        )
        fingerprint = root["digest"].hex()
        self.p.check_space()
        # There must be no durable completed state before the final provider
        # check. A hard stop here leaves a running or absent observation.
        if self.check_source is not None:
            self.check_source()
            self.p.check()
        state = "REVIEW" if counts["issues"] else "COMPLETE"
        self.s.db.execute(
            "UPDATE snapshots SET state=?,completed=?,fingerprint=?,counts=? WHERE id=?",
            (state, now(), fingerprint, canonical(counts).decode(), self.id),
        )
        if commit:
            self.s.commit()
        return scan_receipt(self.s.need("snapshots", self.id))


def scan_receipt(row):
    frozen = json.loads(row["provenance"]).get("filesystem_snapshot")
    result = {
        "snapshot_id": row["id"],
        "source_id": row["source_id"],
        "state": row["state"],
        "backend": row["backend"],
        "fingerprint": row["fingerprint"],
        "counts": json.loads(row["counts"]),
        "consistency": "Live observations; not a filesystem snapshot",
        "preservation": "logical-files-v1; ACL/ADS/EFS/link topology and sparse allocation not preserved",
    }
    if frozen is not None:
        result.update(
            filesystem_snapshot=frozen,
            consistency="Read-only Btrfs snapshot of one subvolume. Application consistency is unverified.",
        )
    return result


def entry_stat(entry):
    """Windows DirEntry.stat omits device/inode/link-count identity fields."""
    if sys.platform == "win32":
        return os.stat(entry.path, follow_symlinks=False)
    return entry.stat(follow_symlinks=False)


def scan_filesystem(
    store,
    root,
    label,
    progress,
    hash_files=False,
    source_id=None,
    cross_mounts=False,
    *,
    cache_fingerprints=False,
    cache_extensions=False,
    queue_bytes=None,
    check_source=None,
    acquisition=None,
):
    root = no_links(Path(root))
    require(root.is_dir(), "SOURCE_DIR", "Source must be a directory")
    b = InventoryBuilder(
        store,
        str(root),
        label,
        "filesystem",
        {
            "hash_files": hash_files,
            "snapshot": bool(acquisition and "filesystem_snapshot" in acquisition),
            **(acquisition or {}),
            "cross_mounts": cross_mounts,
            "cache_fingerprints": cache_fingerprints,
            "cache_extensions": cache_extensions,
        },
        progress,
        source_id,
        check_source=check_source,
    )
    try:
        return walk_filesystem(
            b,
            root,
            store.root,
            DirectoryFrontier(store.root)
            if queue_bytes is None
            else DirectoryFrontier(store.root, queue_bytes),
            progress,
            cross_mounts,
            hash_files,
            show_paths=store.root is not None,
        )
    except BaseException as exc:
        b.failed(exc)
        raise


def walk_filesystem(
    b, root, workspace, frontier, progress, cross_mounts, hash_files=False, *, show_paths=True
):
    """One traversal for exact inventories and transient counts. Sinks own retention."""
    progress.phase("Scan", None, "entries")
    progress.set_overall(0, None, "entries")
    seen = 0
    rootstat = root.stat()
    b.add(
        "",
        "directory",
        mtime_ns=rootstat.st_mtime_ns,
        mode=stat.S_IMODE(rootstat.st_mode),
        device=rootstat.st_dev,
        inode=rootstat.st_ino,
    )
    # Only paths constructed from the verified root and a DirEntry name
    # reach the frontier. Avoid iterating over every ancestor for every
    # relative path on deep POSIX trees. Preserve Windows case handling.
    root_parts = root.parts
    workspace_parts = workspace.parts if workspace is not None else ()
    with frontier as queue, DirectoryCursor() as cursor:
        queue.bind_root(root)
        queue.append(root)
        while queue:
            directory = queue.pop()
            progress.check()
            require(
                directory.parts[: len(root_parts)] == root_parts,
                "SCAN_FRONTIER",
                "Queued directory is outside the source",
            )
            key = "/".join(directory.parts[len(root_parts) :])
            expected = b.begin_directory(key, cursor.anchored)
            try:
                with cursor.entries(directory, expected) as entries:
                    for e in entries:
                        progress.check()
                        path = directory / e.name
                        rel = key + "/" + e.name if key else e.name
                        seen += 1
                        b.counts["input_rows"] += 1
                        hashing = False
                        if workspace is not None and (
                            path.parts[: len(workspace_parts)] == workspace_parts
                            if os.name == "posix"
                            else within(path, workspace)
                        ):
                            b.issue(
                                rel,
                                "WORKSPACE_EXCLUDED",
                                "Working evidence is never included in its own source",
                            )
                            b.counts["excluded_rows"] += 1
                            continue
                        try:
                            st = entry_stat(e)
                            attrs = getattr(st, "st_file_attributes", 0)
                            common = {
                                "mtime_ns": st.st_mtime_ns,
                                "ctime_ns": st.st_ctime_ns,
                                "mode": stat.S_IMODE(st.st_mode),
                                "device": st.st_dev,
                                "inode": st.st_ino,
                                "attributes": attrs,
                            }
                            if is_link(st):
                                ident = b.add(rel, "link", eligible=False, **common)
                                b.issue(
                                    rel,
                                    "LINK_EXCLUDED",
                                    "No link traversal or link reconstruction",
                                    node_id=ident,
                                )
                                b.counts["excluded_rows"] += 1
                            elif stat.S_ISDIR(st.st_mode):
                                allowed = cross_mounts or st.st_dev == rootstat.st_dev
                                ident = b.add(rel, "directory", eligible=allowed, **common)
                                if allowed:
                                    try:
                                        queue.append(path)
                                    except OSError as exc:
                                        # Never misreport local scratch exhaustion as
                                        # an unreadable source or a skipped entry.
                                        raise Problem(
                                            "SCAN_FRONTIER",
                                            "Cannot store the pending directory queue",
                                            reason=str(exc),
                                        ) from exc
                                    b.counts["accepted_rows"] += 1
                                else:
                                    b.issue(
                                        rel,
                                        "MOUNT_EXCLUDED",
                                        "Cross-filesystem traversal is disabled",
                                        node_id=ident,
                                    )
                                    b.counts["excluded_rows"] += 1
                            elif stat.S_ISREG(st.st_mode):
                                eligible = not bool(attrs & RISK_ATTRIBUTES)
                                sha = None
                                if hash_files and eligible:
                                    hashing = True
                                    # Phase/path is visible even while opening or
                                    # waiting for the next read. Short per-file
                                    # transitions obey the normal callback budget
                                    # instead of forcing a SQL checkpoint each time.
                                    progress.phase("Hash source", st.st_size, "bytes", force=False)
                                    progress.update(0, rel)
                                    h = hashlib.sha256()
                                    stream_context = (
                                        regular_source(root, rel, max_bytes=b.path_limit)
                                        if len(rel) > recovery.MAX_MEMBER_PATH_BYTES // 4
                                        else regular_source(root, rel)
                                    )
                                    with stream_context as (stream, opened):
                                        require(
                                            (
                                                opened.st_dev,
                                                opened.st_ino,
                                                opened.st_size,
                                                opened.st_mtime_ns,
                                            )
                                            == (
                                                st.st_dev,
                                                st.st_ino,
                                                st.st_size,
                                                st.st_mtime_ns,
                                            )
                                            and (
                                                sys.platform == "win32"
                                                or opened.st_ctime_ns == st.st_ctime_ns
                                            ),
                                            "SOURCE_CHANGED",
                                            "File changed before hashing",
                                            path=rel,
                                        )
                                        for block in transfer_blocks(
                                            stream, resources.transfer_bytes
                                        ):
                                            progress.check()
                                            h.update(block)
                                            progress.advance(len(block), rel)
                                        after = os.fstat(stream.fileno())
                                        # On affected Windows runtimes, stat(path)
                                        # exposes birth time as ctime while fstat
                                        # exposes change time (CPython #157671).
                                        # Compare the same descriptor API before
                                        # and after reading; do not discard ctime.
                                        require(
                                            (
                                                after.st_dev,
                                                after.st_ino,
                                                after.st_size,
                                                after.st_mtime_ns,
                                                after.st_ctime_ns,
                                            )
                                            == (
                                                opened.st_dev,
                                                opened.st_ino,
                                                opened.st_size,
                                                opened.st_mtime_ns,
                                                opened.st_ctime_ns,
                                            ),
                                            "SOURCE_CHANGED",
                                            "File changed while hashing",
                                            path=rel,
                                        )
                                    sha = h.hexdigest()
                                ident = b.add(
                                    rel,
                                    "file",
                                    size=st.st_size,
                                    eligible=eligible,
                                    sha256=sha,
                                    **common,
                                )
                                b.counts["accepted_rows" if eligible else "excluded_rows"] += 1
                                if not eligible:
                                    b.issue(
                                        rel,
                                        "SPECIAL_ATTRIBUTE",
                                        "Offline, encrypted or recall-on-access file is excluded",
                                        node_id=ident,
                                    )
                                if st.st_nlink > 1:
                                    b.issue(
                                        rel,
                                        "HARDLINK_FLATTENED",
                                        "Each path is preserved as an independent regular file",
                                        "info",
                                        ident,
                                    )
                                if (
                                    getattr(st, "st_blocks", (st.st_size + 511) // 512) * 512
                                    < st.st_size
                                ):
                                    b.issue(
                                        rel,
                                        "SPARSE_EXPANDED",
                                        "Logical bytes will be archived; sparse allocation is not preserved",
                                        "info",
                                        ident,
                                    )
                            else:
                                ident = b.add(rel, "special", eligible=False, **common)
                                b.issue(
                                    rel,
                                    "SPECIAL_EXCLUDED",
                                    "Not a regular file/directory",
                                    node_id=ident,
                                )
                                b.counts["excluded_rows"] += 1
                        except (OSError, Problem, UnicodeError) as exc:
                            if isinstance(exc, Problem) and exc.code in (
                                "WRITE_ACCESS_REQUIRED",
                                "WORKSPACE_APPROVAL_REQUIRED",
                                "SCAN_FRONTIER",
                                "WORKSPACE_SPACE",
                                "SUMMARY_LIMIT",
                                "SUMMARY_OUTPUT",
                                "PAUSED",
                                "CANCELLED",
                            ):
                                # A broken control workspace/frontier is an
                                # operation failure, not an unreadable source
                                # entry that may be omitted from membership.
                                raise
                            b.counts["invalid_rows"] += 1
                            b.issue(
                                rel.encode("utf-8", "backslashreplace").decode(),
                                "ENTRY_ERROR",
                                str(exc),
                                "error",
                            )
                        if hashing:
                            progress.phase("Scan", None, "entries", force=False)
                        progress.set_overall(seen, None, "entries", force=False)
                        progress.update(seen, rel if show_paths else "")
            except (OSError, Problem) as exc:
                if isinstance(exc, Problem) and exc.code not in ("LINK_PATH", "MISSING_PATH"):
                    raise
                b.issue(
                    key or ".",
                    "ENUMERATION_ERROR",
                    str(exc),
                    "error",
                )
        b.counts.update(queue.metrics())
    progress.set_overall(seen, seen, "entries")
    return b.finish()


def listing_identity(st):
    return regular_identity(st, "EFU_INPUT", "Select an ordinary listing file")


def _parse_listing(stream, b, root, progress):
    csv.field_size_limit(1024 * 1024)
    reader = csv.reader(stream)
    header = next(reader, None)
    require(header is not None, "EFU_HEADER", "Missing export header")
    keys = [x.strip().lower() for x in header]
    require(
        len(keys) == len(set(keys)),
        "EFU_HEADER",
        "Duplicate export columns are not accepted",
    )
    require(
        "size" in keys and "attributes" in keys,
        "EFU_HEADER",
        "Export must contain Size and Attributes",
    )
    for line, values in enumerate(reader, 2):
        progress.check()
        b.counts["input_rows"] += 1
        try:
            require(len(values) == len(keys), "EFU_ROW", "Field count mismatch", line=line)
            r = dict(zip(keys, values))
            full = (
                r.get("filename")
                or r.get("full path and name")
                or r.get("full path")
                or ntpath.join(r["path"], r["name"])
            )
            rel = windows_relative(full, root)
            if rel is None:
                b.counts["outside_root_rows"] += 1
                continue
            attr = parse_attributes(r["attributes"])
            isdir = bool(attr & 16)
            link = bool(attr & 1024)
            size = 0
            if not isdir:
                require(
                    bool(re.fullmatch(r"\d+", r["size"].strip())),
                    "EFU_SIZE",
                    "File size must be integer bytes",
                    line=line,
                )
                size = int(r["size"])
            kind = "directory" if isdir else "link" if link else "file"
            eligible = not (link or bool(attr & RISK_ATTRIBUTES))
            mtime = timestamp_ns(r.get("date modified", r.get("date-modified", "")))
            ident = b.add(rel, kind, size=size, mtime_ns=mtime, attributes=attr, eligible=eligible)
            b.counts["accepted_rows" if eligible else "excluded_rows"] += 1
            if not eligible:
                b.issue(
                    rel,
                    "INDEX_EXCLUDED",
                    "Reparse/offline/encrypted/recall observation excluded",
                    node_id=ident,
                )
            if kind == "file" and mtime is None:
                b.issue(
                    rel,
                    "MTIME_UNKNOWN",
                    "No unambiguous modification time; bind/rescan before building",
                    "error",
                    ident,
                )
        except (KeyError, ValueError, Problem, UnicodeError) as exc:
            if isinstance(exc, Problem) and exc.code in (
                "WORKSPACE_SPACE",
                "CANCELLED",
                "PAUSED",
            ):
                raise
            b.counts["invalid_rows"] += 1
            b.issue("row:" + str(line), "INVALID_EXPORT_ROW", str(exc), "error")
        progress.update(b.counts["input_rows"])


def import_efu(
    store, source, root, label, progress, source_id=None, provenance=None, *, expected=None
):
    from .intent_files import checked_input

    b = None
    try:
        with checked_input(Path(source), (1 << 63) - 1, code="EFU_CHANGED") as (stream, before):
            require(
                expected is None or listing_identity(before) == expected,
                "EFU_CHANGED",
                "Listing identity changed after review",
            )
            meta = {
                **(provenance or {}),
                "input_bytes": before.st_size,
                "coverage": "Export observations only; index completeness unknown",
            }
            b = InventoryBuilder(
                store,
                root,
                label,
                "everything" if meta.get("live_ipc") else "efu",
                meta,
                progress,
                source_id,
            )
            progress.phase("Import index", None, "rows")
            reader = DigestReader(stream, before.st_size, progress, "EFU_CHANGED")
            with io.TextIOWrapper(
                io.BufferedReader(reader), encoding="utf-8-sig", newline=""
            ) as text:
                _parse_listing(text, b, root, progress)
            require(
                not reader.remaining and not stream.read(1),
                "EFU_CHANGED",
                "Listing length changed during import",
            )
            meta["input_sha256"] = reader.checksum.hexdigest()

        # Only complete the observation after the handle and visible path agree.
        # Earlier committed batches remain ineligible if the last check fails.
        store.db.execute(
            "UPDATE snapshots SET provenance=? WHERE id=? AND state='RUNNING'",
            (canonical(meta).decode(), b.id),
        )
        if b.counts["outside_root_rows"]:
            b.issue(
                "",
                "OUTSIDE_ROOT",
                str(b.counts["outside_root_rows"]) + " export rows were outside the selected root",
                "info",
            )
        return b.finish()
    except BaseException as exc:
        if b is not None:
            b.failed(exc)
        raise


def es_arguments(exe, root, target, instance="1.5a"):
    from .native_command_recipes import everything_export

    return everything_export(exe, root, target, instance)


def scan_everything(
    store,
    root,
    label,
    progress,
    es=None,
    instance="1.5a",
    timeout=1800,
    source_id=None,
    *,
    cache_fingerprints=False,
    cache_extensions=False,
):
    require(
        os.name == "nt",
        "EVERYTHING_PLATFORM",
        "Live Everything acquisition requires Windows; EFU import is cross-platform",
    )
    root = no_links(Path(root))
    require(root.is_dir(), "SOURCE_DIR", "Source must be a directory")
    exe = es or shutil.which("es.exe")
    require(
        exe and Path(exe).is_file(),
        "EVERYTHING_MISSING",
        "Install voidtools es.exe, start Everything and select its instance. No silent fallback was performed.",
    )
    require(1 <= timeout <= 86400, "TIMEOUT", "Export timeout must be between 1 and 86400 seconds")
    from .acquisition import everything

    readiness = everything(str(exe), instance, root, min(timeout, 5), progress)
    require(
        readiness["status"] == "AVAILABLE_WITH_UNPROVEN_COVERAGE",
        "EVERYTHING_FAILED",
        "Everything readiness check failed; no implicit filesystem scan occurred",
        readiness=readiness,
    )
    with tempfile.TemporaryDirectory(prefix="ap20-es-", dir=recovery.scratch_directory()) as td:
        target = Path(td) / "export.efu"
        args = es_arguments(exe, root, target, instance)
        progress.phase("Everything IPC", None, "bytes")
        started = time.monotonic()
        with recovery.temporary_file("archivist-everything-") as errors:
            from . import write_access

            if write_access.active():
                write_access.require_write(target)
            process = execution_evidence.start(args, stdout=errors, stderr=errors, shell=False)
            try:
                while process.poll() is None:
                    progress.check()
                    require(
                        time.monotonic() - started < timeout,
                        "EVERYTHING_TIMEOUT",
                        "Everything export exceeded the timeout",
                    )
                    progress.update(
                        target.stat().st_size if target.exists() else 0,
                        "Indexed export; no filesystem enumeration",
                    )
                    time.sleep(0.1)
                errors.seek(0)
                message = errors.read(8192).decode(errors="replace")
                require(
                    process.returncode == 0 and target.exists(),
                    "EVERYTHING_FAILED",
                    "ES export failed; no automatic filesystem scan occurred",
                    returncode=process.returncode,
                    stderr=message,
                )
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        result = import_efu(
            store,
            target,
            str(root),
            label,
            progress,
            source_id,
            {
                "live_ipc": True,
                "cache_fingerprints": cache_fingerprints,
                "cache_extensions": cache_extensions,
                "argv": args,
                "instance": instance,
                "acquisition_seconds": time.monotonic() - started,
                "readiness": readiness,
                "acquisition_policy": "report",
            },
        )
        if not result["counts"]["eligible_files"]:
            store.db.execute(
                "UPDATE snapshots SET state='FAILED' WHERE id=?", (result["snapshot_id"],)
            )
            store.commit()
            raise Problem(
                "EVERYTHING_EMPTY",
                "The indexed query returned no eligible files; coverage is unproven. Verify the index, or explicitly use filesystem scanning for an empty directory.",
            )
        return result
