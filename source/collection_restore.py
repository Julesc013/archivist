"""Checked recovery across independently sealed sets into one owned new target.

The session is scratch and audit evidence, never a replacement archive format.
Missing cartridges can be supplied in later reviewed calls. No caller may merge
into an arbitrary existing directory or overwrite a mismatching restored member.
"""

from __future__ import annotations
import contextlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from pathlib import Path
from . import recovery, storage_capabilities
from .compat import configure_sqlite
from .progress import Progress
from .util import (
    Problem,
    add_allocated_bytes,
    atomic_json,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    hash_file,
    is_link,
    json_read,
    locked,
    no_links,
    now,
    require,
    root_identity,
    uid,
)

SESSION_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE catalogues(sha256 TEXT PRIMARY KEY,path TEXT NOT NULL,document TEXT NOT NULL);
CREATE TABLE packages(
 id TEXT PRIMARY KEY,receipt TEXT NOT NULL,reference TEXT NOT NULL,root TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('AVAILABLE','RESTORED')),result TEXT,verified TEXT
);
"""


def _json(value):
    return canonical(value).decode("utf-8")


def _identity(index):
    sources = index.get("sources")
    require(isinstance(sources, list) and sources, "COLLECTION_IDENTITY", "Missing source bindings")
    bindings = []
    for source in sources:
        require(
            isinstance(source, dict)
            and all(
                isinstance(source.get(key), str)
                for key in ("source_id", "snapshot_id", "namespace")
            ),
            "COLLECTION_IDENTITY",
            "Invalid source binding",
        )
        require(
            len(recovery.parts(source["namespace"])) == 1,
            "COLLECTION_NAMESPACE",
            "A source namespace must be one safe path component",
        )
        bindings.append({key: source[key] for key in ("source_id", "snapshot_id", "namespace")})
    require(
        len({item["namespace"] for item in bindings}) == len(bindings),
        "COLLECTION_NAMESPACE",
        "Duplicate source namespace",
    )
    require(
        all(
            isinstance(index.get(key), str) and index[key]
            for key in ("collection_id", "plan_id", "plan_fingerprint")
        ),
        "COLLECTION_IDENTITY",
        "Archive set lacks a stable collection/plan identity",
    )
    return {
        "collection_id": index["collection_id"],
        "plan_id": index["plan_id"],
        "plan_fingerprint": index["plan_fingerprint"],
        "planned_packages": index["planned_packages"],
        "sources": sorted(bindings, key=lambda item: item["namespace"]),
    }


def _package_identity(receipt):
    return {
        key: receipt.get(key)
        for key in (
            "package_id",
            "logical_package_id",
            "plan_id",
            "source_namespace",
            "codec",
            "level",
            "artifact_sha256",
            "artifact_bytes",
            "manifest_sha256",
            "manifest_bytes",
            "tar_bytes",
            "logical_bytes",
            "member_count",
            "preservation",
            "native_streams",
        )
    }


def _publication_identity_mode(path):
    """FAT file IDs can depend on their directory entry and change on rename.

    Only the native Windows FAT-family adapter uses immutable child anchors.
    Other filesystems and historical sessions retain strict root-ID matching.
    https://learn.microsoft.com/windows/win32/api/fileapi/ns-fileapi-by_handle_file_information
    """
    if os.name != "nt":
        return None
    facts = recovery.filesystem_facts(path)
    if str(facts.get("driver") or "").lower() in ("fat", "fat12", "fat16", "fat32", "exfat"):
        return "windows-fat-anchors-v1"
    return None


def _child_anchors(root, names):
    bounded = []
    for name in names:
        require(
            len(bounded) < 1024,
            "RESTORE_PUBLICATION_IDENTITY",
            "Publication child identities exceed their bound",
        )
        bounded.append(name)
    names = sorted(bounded)
    require(
        0 < len(names) <= 1024 and len(names) == len(set(names)),
        "RESTORE_PUBLICATION_IDENTITY",
        "Publication needs a bounded nonempty set of unchanged child identities",
    )
    anchors = {}
    for name in names:
        require(
            len(recovery.parts(name)) == 1,
            "RESTORE_PUBLICATION_IDENTITY",
            "A publication anchor must be a direct child",
        )
        child = no_links(root / name)
        value = child.stat()
        require(
            stat.S_ISDIR(value.st_mode) or (stat.S_ISREG(value.st_mode) and value.st_nlink == 1),
            "RESTORE_PUBLICATION_IDENTITY",
            "Publication anchor type or link count differs",
        )
        anchors[name] = {**root_identity(child), "type": stat.S_IFMT(value.st_mode)}
    return anchors


def _anchors_match(root, anchors):
    if not isinstance(anchors, dict) or not 0 < len(anchors) <= 1024:
        return False
    try:
        return _child_anchors(root, anchors) == anchors
    except (OSError, Problem, recovery.RecoveryError):
        return False


def _session_marker(session):
    session = no_links(Path(session))
    marker = json_read(no_links(session / "SESSION.json"))
    identity_matches = isinstance(marker, dict) and marker.get("session_identity") == root_identity(
        session
    )
    if isinstance(marker, dict) and marker.get("publication_identity") is not None:
        anchors = marker.get("session_anchors")
        identity_matches = (
            marker["publication_identity"] == _publication_identity_mode(session)
            and marker["publication_identity"] == "windows-fat-anchors-v1"
            and isinstance(anchors, dict)
            and set(anchors) == {"work", "manifests"}
            and _anchors_match(session, anchors)
        )
    require(
        isinstance(marker, dict)
        and marker.get("format") == "ArchivistRestoreSession/1"
        and identity_matches,
        "RESTORE_SESSION",
        "The directory is not the recorded owned restore session",
    )
    require(
        marker.get("intent_digest") == digest(marker.get("intent")),
        "RESTORE_SESSION",
        "Session intent digest differs",
    )
    return marker


def _publication_binding(marker):
    return {
        "format": "ArchivistRestorePublication/1",
        "session_id": marker["id"],
        "intent_digest": marker["intent_digest"],
        "private_root_identity": marker["data_identity"],
        "output": marker["intent"]["output"],
        "output_parent_identity": marker["intent"]["output_parent_identity"],
    }


def _published_owned(output, session, marker):
    if marker.get("publication_identity") is None:
        return root_identity(output) == marker["data_identity"]
    if marker.get("publication_identity") != _publication_identity_mode(output):
        return False
    try:
        record = recovery.read_json(no_links(session / "PUBLICATION.json"), limit=512 * 1024)
        binding = _publication_binding(marker)
        return (
            isinstance(record, dict)
            and set(record) == set(binding) | {"anchors"}
            and all(record.get(key) == value for key, value in binding.items())
            and str(output) == binding["output"]
            and root_identity(output.parent) == binding["output_parent_identity"]
            and _child_anchors(output, (child.name for child in output.iterdir()))
            == record["anchors"]
        )
    except (OSError, Problem, recovery.RecoveryError):
        return False


def _prepare_publication(state, data):
    marker = state["marker"]
    if marker.get("publication_identity") is None:
        return
    require(
        root_identity(data) == marker["data_identity"],
        "RESTORE_SESSION_IDENTITY",
        "Private restore root changed before publication",
    )
    record = {
        **_publication_binding(marker),
        "anchors": _child_anchors(data, (child.name for child in data.iterdir())),
    }
    # Exclusive immutable publication preserves the exact boundary across a
    # process exit before or after moving the root to its final parent.
    recovery._new_native_json(state["session"] / "PUBLICATION.json", record)


@contextlib.contextmanager
def _session_db(session, create=False, read_only=False):
    from . import write_access

    path = no_links(session / "session.sqlite", missing_ok=create)
    db = (
        write_access.connect_immutable(path, timeout=2)
        if read_only
        else sqlite3.connect(str(path), timeout=2)
    )
    try:
        db.row_factory = sqlite3.Row
        configure_sqlite(db, read_only=read_only)
        if create:
            db.execute("PRAGMA journal_mode=DELETE")
            db.executescript(SESSION_SCHEMA)
            db.execute("PRAGMA user_version=1")
            db.commit()
        require(
            db.execute("PRAGMA user_version").fetchone()[0] == 1,
            "RESTORE_SESSION_VERSION",
            "Unsupported restore-session schema",
        )
        require(
            not db.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('trigger','view') "
                "OR UPPER(sql) LIKE 'CREATE VIRTUAL%'"
            ).fetchone(),
            "RESTORE_SESSION_SCHEMA",
            "Executable session schema is not accepted",
        )
        if not read_only:
            db.execute("PRAGMA synchronous=FULL")
            require(
                db.execute("PRAGMA synchronous").fetchone()[0] == 2,
                "SQLITE_DURABILITY",
                "Restore-session durability was not enabled",
            )
        yield db
    finally:
        db.close()


def _cached(session, progress):
    rows = {}
    with _session_db(session, read_only=True) as db:
        for stored in db.execute("SELECT * FROM packages ORDER BY id"):
            row = dict(stored)
            require(
                re.fullmatch(r"P[0-9]{6,}", row["id"]) is not None,
                "RESTORE_SESSION",
                "Invalid cached package ID",
            )
            row["receipt"] = json.loads(row["receipt"])
            row["reference"] = json.loads(row["reference"])
            row["manifest"] = no_links(session / "manifests" / (row["id"] + ".jsonl.gz"))
            require(
                hash_file(row["manifest"], progress) == row["receipt"]["manifest_sha256"],
                "RESTORE_SESSION",
                "Cached manifest differs from its recorded checksum",
            )
            row["available"] = False
            rows[row["id"]] = row
            progress.check()
        catalogues = [json.loads(row[0]) for row in db.execute("SELECT document FROM catalogues")]
    return rows, catalogues


def _expected(indexes, identity, requested):
    expected = set()
    declarations = {}
    have_complete_declaration = False
    groups = group_data = None
    for index in indexes:
        if "directory_metadata_groups" in index:
            current = index["directory_metadata_groups"]
            if groups is None:
                group_data = current
                groups = recovery.DirectoryGroups(dict(identity, directory_metadata_groups=current))
            require(
                current == group_data,
                "COLLECTION_DEPENDENCIES",
                "Archive sets disagree about grouped directory dependencies",
            )
            continue
        dependencies = index.get("directory_metadata_dependencies")
        metadata = index.get("directory_metadata_packages", [])
        if isinstance(dependencies, dict) and isinstance(metadata, list):
            for ident, values in dependencies.items():
                require(
                    isinstance(values, list) and all(isinstance(value, str) for value in values),
                    "COLLECTION_DEPENDENCIES",
                    "Invalid directory metadata dependencies",
                )
                require(
                    ident not in declarations or declarations[ident] == sorted(values),
                    "COLLECTION_DEPENDENCIES",
                    "Archive sets disagree about package dependencies",
                )
                declarations[ident] = sorted(values)
            declared = set(dependencies) | set(metadata)
            if len(declared) == identity["planned_packages"]:
                have_complete_declaration = True
                expected.update(declared)
        if index["scope"] == "COMPLETE_PLAN":
            have_complete_declaration = True
            expected.update(reference["package_id"] for reference in index["packages"])
    if groups is not None:
        require(
            all(groups.knows(ident) for ident in expected)
            and all(groups.get(ident) == values for ident, values in declarations.items()),
            "COLLECTION_DEPENDENCIES",
            "Archive sets disagree about directory groups",
        )
        if requested:
            require(
                all(groups.knows(ident) for ident in requested),
                "COLLECTION_SELECTION",
                "Unknown requested package",
            )
            return set(requested) | groups.required(requested), True, groups
        # Count the full plan by identity. A detached volume can contain
        # billions of packages the operator has not attached yet.
        return set(), False, groups
    if requested:
        selected = set(requested)
        for ident in requested:
            selected.update(declarations.get(ident, ()))
        require(
            not expected or selected <= expected,
            "COLLECTION_SELECTION",
            "Unknown requested package",
        )
        return selected, True, None
    return expected, have_complete_declaration, None


def _inspect(
    bundles,
    output,
    session,
    packages,
    permissions,
    discard_xattrs,
    progress,
    native_metadata=None,
    member_paths=None,
):
    require(
        isinstance(bundles, (list, tuple)),
        "COLLECTION_ROOTS",
        "Provide a list of explicit archive-set roots",
    )
    require(
        packages is None
        or (
            isinstance(packages, (list, tuple))
            and packages
            and all(
                isinstance(value, str) and re.fullmatch(r"P[0-9]{6,}", value) for value in packages
            )
            and len(packages) == len(set(packages))
        ),
        "COLLECTION_SELECTION",
        "Select distinct whole-package identifiers",
    )
    marker = _session_marker(session) if session is not None else None
    if marker:
        intent = marker["intent"]
        output = output or intent["output"]
        permissions = intent["permissions"] if permissions is None else permissions
        discard_xattrs = intent["discard_xattrs"] if discard_xattrs is None else discard_xattrs
        native_metadata = (
            intent.get("native_metadata", "native") if native_metadata is None else native_metadata
        )
        packages = intent["requested"] if packages is None else packages
        if member_paths is None:
            member_paths = intent.get("member_paths")
    permissions = False if permissions is None else permissions
    discard_xattrs = False if discard_xattrs is None else discard_xattrs
    native_metadata = "native" if native_metadata is None else native_metadata
    recovery.native_policy_check(native_metadata, (), output=False)
    require(
        type(permissions) is bool and type(discard_xattrs) is bool,
        "RESTORE_OPTIONS",
        "Restore permission/loss choices must be booleans",
    )
    require(output is not None, "RESTORE_OUTPUT", "Choose a new restore output")
    output = no_links(Path(output), missing_ok=True)
    require(output.parent.is_dir(), "RESTORE_OUTPUT", "Restore parent directory must exist")
    available, offline, catalogues, rows = [], [], [], {}
    identity = marker["intent"]["collection"] if marker else None
    if marker:
        session = no_links(Path(session))
        rows, catalogues = _cached(session, progress)
    callback = progress.recovery_callback()
    seen_roots = set()
    for supplied in bundles:
        progress.check()
        root = no_links(Path(supplied), missing_ok=True)
        if str(root) in seen_roots:
            continue
        seen_roots.add(str(root))
        if not root.is_dir():
            offline.append(str(root))
            continue
        require(disjoint(root, output), "RESTORE_OVERLAP", "Restore output overlaps an archive set")
        root, kit, refs = recovery.inspect_kit(root, progress=callback)
        index = kit["index"]
        observed = _identity(index)
        require(
            identity is None or identity == observed,
            "COLLECTION_IDENTITY",
            "Archive sets differ in collection, immutable plan or source namespaces",
        )
        identity = observed
        # Session package rows retain the checked receipts and references.
        # Persist only what _expected needs to reconstruct offline coverage.
        declaration = {
            key: index[key]
            for key in (
                "scope",
                "directory_metadata_dependencies",
                "directory_metadata_packages",
                "directory_metadata_groups",
            )
            if key in index
        }
        if index["scope"] == "COMPLETE_PLAN" and "directory_metadata_groups" not in index:
            declaration["packages"] = []
        catalogues.append(declaration)
        available.append(
            {
                "root": str(root),
                "archive_identity": kit["archive_identity"],
                "catalogue_sha256": kit["catalogue_sha256"],
                "seal_sha256": kit["seal_sha256"],
                "index": declaration,
            }
        )
        for ref in refs:
            receipt, _, manifest = recovery.validate_receipt(
                root, ref, callback, hash_payload=False
            )
            require(
                receipt.get("plan_id") == identity["plan_id"]
                and receipt.get("source_namespace")
                in {item["namespace"] for item in identity["sources"]},
                "COLLECTION_IDENTITY",
                "Package does not belong to this plan/source binding",
            )
            ident = receipt["package_id"]
            if "packages" in declaration:
                declaration["packages"].append({"package_id": ident})
            prior = rows.get(ident)
            require(
                prior is None or _package_identity(prior["receipt"]) == _package_identity(receipt),
                "COLLECTION_CONFLICT",
                "Conflicting replicas of one logical package",
                package_id=ident,
            )
            if prior is None or not prior["available"]:
                rows[ident] = {
                    "id": ident,
                    "receipt": receipt,
                    "reference": ref,
                    "root": str(root),
                    "manifest": manifest,
                    "available": True,
                    "state": prior["state"] if prior else "AVAILABLE",
                }
    require(
        identity is not None, "COLLECTION_OFFLINE", "No verified collection catalogue is available"
    )
    selected, declared, groups = _expected(catalogues, identity, packages)
    if groups is not None:
        require(
            all(
                groups.namespace(ident) == row["receipt"]["source_namespace"]
                for ident, row in rows.items()
            ),
            "COLLECTION_DEPENDENCIES",
            "A package differs from the recorded source group",
        )
    if not selected:
        selected = set(rows)
    rows = {ident: row for ident, row in rows.items() if ident in selected}
    require(rows, "COLLECTION_EMPTY", "No selected package manifests are available")
    selection = recovery.MemberSelection(member_paths) if member_paths is not None else None
    intent = {
        "collection": identity,
        **({"member_paths": selection.paths} if selection else {}),
        "output": str(output),
        "output_parent_identity": root_identity(output.parent),
        "requested": sorted(packages) if packages else None,
        "permissions": permissions,
        "discard_xattrs": discard_xattrs,
        "native_metadata": native_metadata,
    }
    if marker and "native_metadata" not in marker["intent"] and native_metadata == "native":
        # Existing 2.3 sessions have no native profiles or policy field. Preserve
        # their exact intent/digest rather than silently rewrite owned evidence.
        intent.pop("native_metadata")
    if session is None:
        session = output.with_name("." + output.name + ".archivist-restore-" + digest(intent)[:16])
        session = no_links(session, missing_ok=True)
        if session.exists():
            # Retry discovers only the deterministic, bound owned session.
            return _inspect(
                bundles,
                output,
                session,
                packages,
                permissions,
                discard_xattrs,
                progress,
                native_metadata=native_metadata,
                member_paths=member_paths,
            )
    if marker:
        require(
            marker["intent"] == intent,
            "RESTORE_SESSION_IDENTITY",
            "Restore options, collection or destination identity differ from the owned session",
        )
    require(
        disjoint(session, output) and session.parent == output.parent,
        "RESTORE_SESSION_PATH",
        "The restore session must be a sibling of its new output",
    )
    for record in available:
        require(
            disjoint(Path(record["root"]), session),
            "RESTORE_OVERLAP",
            "Restore session overlaps an archive set",
        )
    if output.exists():
        require(
            marker is not None
            and _published_owned(output, session, marker)
            and not (session / "data").exists(),
            "RESTORE_OUTPUT",
            "Existing output is not this session's published new directory",
        )
    storage = storage_capabilities.inspect_path(output.parent, role="restore")
    recovery.native_policy_check(
        native_metadata,
        (row["receipt"].get("preservation", recovery.BASE_PROFILE) for row in rows.values()),
        output=True,
        filesystem=storage["filesystem"],
    )
    require(
        storage["read_only"] is not True, "RESTORE_READ_ONLY", "Restore destination is read-only"
    )
    require(
        "ltfs" not in str(storage["filesystem"].get("driver") or "").lower(),
        "RESTORE_LTFS",
        "Restore expanded files to ordinary disk storage",
    )
    missing = selected - rows.keys() if declared else set()
    absent_ranges = []
    if groups is not None and not packages:
        missing = groups.metadata.keys() - rows.keys()
        absent_ranges = groups.absent_ranges(rows)
    unavailable = {
        ident for ident, row in rows.items() if not row["available"] and row["state"] != "RESTORED"
    }
    expected_count = len(selected) if packages or declared else identity["planned_packages"]
    missing_count = expected_count - len(rows) + len(unavailable)
    require(
        missing_count >= 0, "COLLECTION_COUNT", "Too many distinct packages for the recorded plan"
    )
    return {
        "intent": intent,
        "selection": selection,
        "session": session,
        "marker": marker,
        "output": output,
        "rows": rows,
        "available": available,
        "offline_roots": offline,
        "storage": storage,
        "native_metadata": native_metadata,
        "selected": sorted(selected),
        "expected_count": expected_count,
        "missing_packages": missing | unavailable,
        "groups": groups,
        "missing_count": missing_count,
        "absent_ranges": absent_ranges,
    }


def _media_request(state, pending, count):
    """Suggest one useful next set without inferring a volume or expanding missing spans."""

    # Canonical package IDs are padded to *at least* six digits.
    def order(ident):
        return len(ident), ident

    ids = sorted(pending, key=order)
    ranges = state["absent_ranges"]
    report = {
        "missing_package_ids": ids,
        "missing_payload_ranges": ranges,
        "missing_packages": count,
        "offline_roots": state["offline_roots"],
    }
    if not count:
        return report

    identity = state["intent"]["collection"]
    groups = state["groups"]
    target = {
        "collection_id": identity["collection_id"],
        "plan_id": identity["plan_id"],
    }
    # An older partial catalogue may declare only a count. Never invent IDs.
    ident = ids[0] if ids else None
    if ranges and (not ident or order(ranges[0][0]) < order(ident)):
        ident, target["through_package_id"] = ranges[0]
    action = "Attach another archive set for this collection"
    if ident and re.fullmatch(r"P[0-9]{6,}", ident):
        action = f"Attach an archive set containing {ident}"
        target["package_id"] = ident
        if ident in state["rows"]:
            row = state["rows"][ident]
            target["last_seen_root"] = row["root"]
            target["source_namespace"] = row["receipt"]["source_namespace"]
        elif groups is not None:
            target["source_namespace"] = groups.namespace(ident)
    report["next_media"] = target
    report["next_action"] = (
        action + ", or any other missing set. Review the same session to continue."
    )
    return report


@contextlib.contextmanager
def _paths(state, progress):
    with tempfile.TemporaryDirectory(
        prefix="archivist-collection-paths-", dir=recovery.scratch_directory()
    ) as folder:
        db = sqlite3.connect(str(Path(folder) / "paths.sqlite"))
        try:
            configure_sqlite(db)
            recovery.create_path_table(db)
            db.execute("CREATE TABLE attrs(path TEXT PRIMARY KEY,values_json TEXT NOT NULL)")
            db.execute("CREATE TABLE native_exports(path TEXT PRIMARY KEY,kind TEXT NOT NULL)")
            db.execute(
                "CREATE TABLE restored_file_identities(path TEXT PRIMARY KEY,device TEXT NOT NULL,"
                "inode TEXT NOT NULL,UNIQUE(device,inode))"
            )
            with progress.sqlite(db):
                for row in state["rows"].values():
                    progress.check()
                    recovery.prepare_manifest_paths(
                        row["receipt"],
                        row["manifest"],
                        db,
                        progress.recovery_callback(),
                        selection=state["selection"],
                    )
                    for member in recovery.manifest_rows(row["manifest"]):
                        progress.check()
                        require(
                            recovery.parts(member["name"])[0] == row["receipt"]["source_namespace"],
                            "COLLECTION_NAMESPACE",
                            "Member escapes its recorded source namespace",
                        )
                        if state["selection"] and not state["selection"].includes(member):
                            continue
                        if row["receipt"].get("preservation") == recovery.XATTR_PROFILE:
                            db.execute(
                                "INSERT INTO attrs VALUES(?,?)",
                                (member["name"], _json(member["xattrs"])),
                            )
                        if (
                            row["receipt"].get("preservation") in recovery.NATIVE_PROFILES
                            and state["native_metadata"] == "portable"
                        ):
                            relative, _ = recovery.native_export_record(member)
                            db.executemany(
                                "INSERT OR IGNORE INTO native_exports VALUES (?, 'directory')",
                                [(recovery.NATIVE_EXPORT_ROOT,), (relative,)],
                            )
                            db.executemany(
                                "INSERT INTO native_exports VALUES (?, 'file')",
                                [
                                    (item["path"],)
                                    for item in recovery.native_export_objects(member)
                                ],
                            )
                if state["selection"] and not state["missing_count"]:
                    state["selection"].require_matches()
                db.commit()
            state["destination_names"] = recovery.check_destination_paths(
                db,
                storage_capabilities.restore_path_facts(state["storage"]),
                state["output"],
                progress.recovery_callback(),
                portable_native=state["native_metadata"] == "portable"
                and any(
                    row["receipt"].get("preservation") in recovery.NATIVE_PROFILES
                    for row in state["rows"].values()
                ),
                alternate_outputs=() if state["output"].exists() else (state["session"] / "data",),
                control_paths=()
                if state["output"].exists()
                else (state["session"] / "work" / ("member-" + "0" * 32 + ".partial"),)
                + (
                    (
                        state["session"].with_name(state["session"].name + ".initializing-00000000")
                        / "SESSION.json.partial-00000000",
                    )
                    if state["marker"] is None
                    else ()
                ),
            )
            yield db
        finally:
            db.close()


_PARTIAL_NAME = re.compile(r"(?:(?:member|native)-[0-9a-f]{32}|manifest-[0-9a-f]{16})\.partial")


def _retained_partials(state, progress):
    """Observe the session's work directory without reading data or inferring ownership."""
    count = total = allocated = 0
    complete = True
    if state["marker"] is not None:
        work = no_links(state["session"] / "work")
        try:
            with os.scandir(work) as entries:
                for entry in entries:
                    progress.check()
                    if not _PARTIAL_NAME.fullmatch(entry.name):
                        continue
                    try:
                        info = os.stat(entry.path, follow_symlinks=False)
                    except OSError:
                        complete = False
                        continue
                    if is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        complete = False
                        continue
                    count += 1
                    total += info.st_size
                    allocated = add_allocated_bytes(allocated, info)
        except OSError:
            complete = False
    return {
        "files": count,
        "logical_bytes": total,
        "allocated_bytes": allocated if complete else None,
        "complete": complete,
    }


def _session_layout(state):
    """Get actual SQLite page geometry without creating a destination file."""
    if state["marker"] is None:
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.executescript(SESSION_SCHEMA)
            page = db.execute("PRAGMA page_size").fetchone()[0]
            return page, page * db.execute("PRAGMA page_count").fetchone()[0]
    # Existing database pages already reduce free space on this volume.
    with _session_db(state["session"], read_only=True) as db:
        return db.execute("PRAGMA page_size").fetchone()[0], 0


def _capacity_review(state, paths, progress):
    """Budget present work; only fresh byte checks earn payload reuse credit."""
    data = state["output"] if state["output"].exists() else state["session"] / "data"
    if state["marker"] is not None:
        _check_destination(state, data)
    review = recovery.RestoreAllocation(state["output"], state["native_metadata"])
    block_size, allocation_basis = review.unit, review.basis
    page_size, state_bytes = _session_layout(state)
    total = reused = remaining = available_remaining = allocation = uncertain_reuse = 0
    native_reused = native_remaining = native_allocation = 0
    cache_bytes = name_bytes = 0
    for row in state["rows"].values():
        progress.check()
        # Include one SQLite page per package for the result and row overhead.
        state_bytes += (
            len(canonical(row["receipt"]))
            + len(canonical(row["reference"]))
            + len(os.fsencode(row["root"]))
            + page_size
        )
        cached = state["session"] / "manifests" / (row["id"] + ".jsonl.gz")
        if state["marker"] is not None and cached.exists():
            require(
                hash_file(no_links(cached), progress) == row["receipt"]["manifest_sha256"],
                "RESTORE_MANIFEST_CHANGED",
                "Existing cached manifest has different contents",
            )
        else:
            cache_bytes += recovery.allocated_bytes(row["receipt"]["manifest_bytes"], block_size)
        for member in recovery.manifest_rows(row["manifest"]):
            progress.check()
            if state["selection"] and not state["selection"].includes(member):
                continue
            target = data.joinpath(*recovery.parts(member["name"]))
            native = review.observe(member)
            native_verified = False
            if native["members"]:
                try:
                    if target.exists() or state["native_metadata"] == "portable":
                        recovery.verify_native_output(
                            target,
                            member,
                            state["native_metadata"],
                            data,
                            progress.recovery_callback(),
                        )
                        native_verified = True
                except PermissionError:
                    pass  # No reuse credit until a fresh read is possible.
                except (FileNotFoundError, recovery.RecoveryError):
                    if row["state"] == "RESTORED" or not recovery.native_pending_output(
                        target,
                        member,
                        state["native_metadata"],
                        data,
                        state["session"] / "work",
                    ):
                        raise
                if native_verified:
                    native_reused += native["stream_bytes"]
                else:
                    native_remaining += native["stream_bytes"]
                    if row["available"]:
                        native_allocation += native["allocation_bytes"]
            if member["kind"] != "file":
                continue
            size = member["size"]
            total += size
            verified = False
            try:
                present = target.exists()
                if present:
                    value = no_links(target).stat()
                    require(
                        stat.S_ISREG(value.st_mode)
                        and value.st_nlink == 1
                        and value.st_size == size,
                        "RESTORE_MEMBER_CHANGED",
                        "Restored file type, link count or size changed",
                        path=member["name"],
                    )
                    progress.phase("Review restored bytes for capacity", size, "bytes")
                    require(
                        hash_file(target, progress) == member["sha256"],
                        "RESTORE_MEMBER_CHANGED",
                        "Restored file checksum differs; existing bytes were retained",
                        path=member["name"],
                    )
                    verified = True
            except PermissionError:
                # Read-only review never changes restrictive owned modes. They
                # may be reconciled at execution, but earn no speculative credit.
                uncertain_reuse += size
            if verified:
                reused += size
            else:
                remaining += size
                if row["available"]:
                    available_remaining += size
                    allocation += recovery.allocated_bytes(size, block_size)
                    name_bytes += len(member["name"].rsplit("/", 1)[-1].encode("utf-8"))
    missing_directories = 4 if state["marker"] is None else 0
    for (path,) in paths.execute("SELECT path FROM paths WHERE kind='directory'"):
        progress.check()
        try:
            present = data.joinpath(*recovery.parts(path)).exists()
        except PermissionError:
            present = False
        if not present:
            missing_directories += 1
            name_bytes += len(path.rsplit("/", 1)[-1].encode("utf-8"))
    state_bytes += sum(len(canonical(item["index"])) for item in state["available"])
    # Round the session and its rollback journal separately. Allow for
    # journal framing, marker and publication, including long selections.
    database = recovery.allocated_bytes(state_bytes, page_size)
    state_allowance = 2 * recovery.allocated_bytes(database, block_size)
    directory_allowance = missing_directories * block_size + recovery.allocated_bytes(
        name_bytes, block_size
    )
    reserve = recovery.allocated_bytes(page_size, block_size) + block_size
    if state["marker"] is None:
        reserve += recovery.allocated_bytes(len(canonical(state["intent"])) + page_size, block_size)
    required = (
        allocation
        + native_allocation
        + cache_bytes
        + state_allowance
        + directory_allowance
        + reserve
    )
    free = min(state["storage"]["free_bytes"], shutil.disk_usage(state["output"].parent).free)
    return {
        "free_bytes": free,
        # These bytes already affect free space and earn no reuse credit.
        "retained_partials": _retained_partials(state, progress),
        "known_logical_bytes": total,
        "verified_reusable_bytes": reused,
        "unverified_reuse_bytes": uncertain_reuse,
        "remaining_known_expanded_bytes": remaining,
        "available_expanded_bytes_to_write": available_remaining,
        "expanded_allocation_bytes": allocation,
        "known_native_stream_bytes": review.totals["stream_bytes"],
        "verified_reusable_native_stream_bytes": native_reused,
        "remaining_native_stream_bytes": native_remaining,
        "native_metadata_allocation_bytes": native_allocation,
        "allocation_unit_bytes": block_size,
        "allocation_basis": allocation_basis,
        "manifest_cache_bytes": cache_bytes,
        "session_page_bytes": page_size,
        "session_state_allowance_bytes": state_allowance,
        "directory_allowance_bytes": directory_allowance,
        "reserve_bytes": reserve,
        "required_now_bytes": required,
        "capacity_ready": free >= required,
        "future_coverage_bytes_known": len(state["rows"]) == state["expected_count"],
        "basis": "Current available work plus verified reuse, manifest cache, metadata/journal and directory allowances; future missing manifests are not estimated",
    }, review.requirements()


def _require_capacity(capacity, coverage_complete):
    require(
        capacity["capacity_ready"],
        "RESTORE_SPACE",
        "Insufficient space for available expanded files and restore session state",
        capacity=capacity,
        coverage_complete=coverage_complete,
        capacity_ready=False,
    )


def preflight(
    bundles,
    output=None,
    *,
    session=None,
    packages=None,
    member_paths=None,
    permissions=None,
    discard_xattrs=None,
    native_metadata=None,
    progress=None,
):
    progress = progress or Progress()
    state = _inspect(
        bundles,
        output,
        session,
        packages,
        permissions,
        discard_xattrs,
        progress,
        native_metadata=native_metadata,
        member_paths=member_paths,
    )
    return _review(state, progress)


def _review(state, progress):
    checked = set()
    for row in state["rows"].values():
        # Restored rows are read back from the destination. Offline rows
        # may arrive in a later media turn with different tools available.
        if row["available"] and row["state"] != "RESTORED":
            recovery.require_decoder(row["receipt"], checked)
    with _paths(state, progress) as db:
        largest = db.execute(
            "SELECT COALESCE(MAX(size),0) FROM paths WHERE kind='file'"
        ).fetchone()[0]
        count = db.execute("SELECT COUNT(*) FROM paths WHERE explicit=1").fetchone()[0]
        capacity, native_requirements = _capacity_review(state, db, progress)
        # Reuse the exact Python aggregate from the required manifest walk.
        # SQLite SUM over signed 64-bit file sizes can overflow for a collection.
        total = capacity["known_logical_bytes"]
        largest = max(largest, native_requirements["largest_file_bytes"])
    require(
        total <= recovery.MAX_SELECTION_BYTES,
        "RESTORE_SIZE",
        "Selected output exceeds the catalogue",
    )
    coverage_complete = state["missing_count"] == 0
    _require_capacity(capacity, coverage_complete)
    maximum = state["storage"]["max_file_bytes"]
    require(
        maximum is None or largest <= maximum,
        "RESTORE_FILE_LIMIT",
        "An expanded member exceeds the restore filesystem's file-size limit",
    )
    if not state["intent"]["discard_xattrs"] and any(
        row["receipt"].get("preservation") == recovery.XATTR_PROFILE
        for row in state["rows"].values()
    ):
        require(
            os.name == "posix"
            and all(
                hasattr(os, name) for name in ("listxattr", "getxattr", "setxattr", "removexattr")
            ),
            "XATTR_UNSUPPORTED",
            "Explicitly accept metadata loss on a host without user xattrs",
        )
    bound = {
        "operation": "collection_restore",
        "intent": state["intent"],
        "session": str(state["session"]),
        "storage_binding": state["storage"]["binding"],
        "catalogues": [
            {
                key: item[key]
                for key in ("root", "archive_identity", "catalogue_sha256", "seal_sha256")
            }
            for item in state["available"]
        ],
        "packages": [
            _package_identity(state["rows"][ident]["receipt"]) for ident in sorted(state["rows"])
        ],
    }
    return {
        **bound,
        "approval": digest(bound),
        "output": str(state["output"]),
        "selected_package_ids": sorted(state["rows"]),
        "expected_packages": state["expected_count"],
        **_media_request(state, state["missing_packages"], state["missing_count"]),
        "logical_bytes_available": total,
        "members_available": count,
        "largest_expanded_file": largest,
        "coverage_complete": coverage_complete,
        "capacity_ready": capacity["capacity_ready"],
        "capacity": capacity,
        "native_metadata": state["native_metadata"],
        "native_metadata_requirements": native_requirements,
        "destination_names": state["destination_names"],
        "can_complete": coverage_complete and capacity["capacity_ready"],
        "payload_verified": False,
        "storage_inspection": state["storage"],
        "scope": "Whole selected packages and their declared directory metadata dependencies",
        **(state["selection"].evidence() if state["selection"] else {}),
    }


def _check_media(state, progress):
    """A remounted path must still point to the approved generation."""
    for item in state["available"]:
        root = no_links(Path(item["root"]))
        require(
            recovery.same_generation(root, item, progress.recovery_callback()),
            "COLLECTION_MEDIA_CHANGED",
            "Archive set changed after review. Check the attached media and review again.",
            root=str(root),
        )


def _initialize(state):
    session = state["session"]
    if state["marker"] is None:
        # Publish only a complete session. An interrupted setup retains its
        # distinct sibling scratch directory and cannot poison the deterministic
        # retry pathname with a missing marker or half-created SQLite schema.
        pending = Path(tempfile.mkdtemp(prefix=session.name + ".initializing-", dir=session.parent))
        for name in ("data", "work", "manifests"):
            child = pending / name
            child.mkdir(mode=0o700)
            fsync_dir(child)
        marker = {
            "format": "ArchivistRestoreSession/1",
            "id": uid("restore"),
            "created": now(),
            "intent": state["intent"],
            "intent_digest": digest(state["intent"]),
            "session_identity": root_identity(pending),
            "data_identity": root_identity(pending / "data"),
        }
        mode = _publication_identity_mode(pending)
        if mode is not None:
            marker["publication_identity"] = mode
            marker["session_anchors"] = _child_anchors(pending, ("work", "manifests"))
        atomic_json(pending / "SESSION.json", marker)
        with _session_db(pending, create=True) as db:
            db.execute("INSERT INTO meta VALUES('state','INCOMPLETE')")
            db.execute("INSERT INTO meta VALUES('intent_digest',?)", (marker["intent_digest"],))
            db.commit()
        fsync_dir(pending)
        require(
            root_identity(no_links(session.parent)) == state["intent"]["output_parent_identity"],
            "RESTORE_DESTINATION_CHANGED",
            "Restore destination changed during session initialization",
        )
        recovery.publish_new(pending, session)
        fsync_dir(session.parent)
        state["marker"] = marker
    return state["marker"]


def _cache_manifest(state, row, progress):
    target = no_links(state["session"] / "manifests" / (row["id"] + ".jsonl.gz"), missing_ok=True)
    if target.exists():
        require(
            hash_file(target, progress) == row["receipt"]["manifest_sha256"],
            "RESTORE_SESSION",
            "Existing cached manifest has different contents",
        )
        return
    partial = state["session"] / "work" / (uid("manifest") + ".partial")
    with partial.open("xb") as destination, row["manifest"].open("rb") as source:
        progress.phase("Cache checked manifest", row["receipt"]["manifest_bytes"], "bytes")
        while block := source.read(recovery.CHUNK):
            progress.check()
            destination.write(block)
            progress.advance(len(block), row["id"])
        destination.flush()
        os.fsync(destination.fileno())
    require(
        hash_file(partial, progress) == row["receipt"]["manifest_sha256"],
        "RESTORE_MANIFEST_CHANGED",
        "Archive manifest changed while it was cached",
    )
    recovery.publish_new(partial, target)
    fsync_dir(target.parent)


def _register(state, db, progress):
    for item in state["available"]:
        old = db.execute(
            "SELECT document FROM catalogues WHERE sha256=?", (item["catalogue_sha256"],)
        ).fetchone()
        if old is None:
            db.execute(
                "INSERT INTO catalogues VALUES(?,?,?)",
                (item["catalogue_sha256"], item["root"], _json(item["index"])),
            )
    for row in state["rows"].values():
        _cache_manifest(state, row, progress)
        row["manifest"] = state["session"] / "manifests" / (row["id"] + ".jsonl.gz")
        old = db.execute("SELECT state FROM packages WHERE id=?", (row["id"],)).fetchone()
        if old:
            db.execute(
                "UPDATE packages SET receipt=?,reference=?,root=? WHERE id=?",
                (_json(row["receipt"]), _json(row["reference"]), row["root"], row["id"]),
            )
        else:
            db.execute(
                "INSERT INTO packages(id,receipt,reference,root,state) VALUES(?,?,?,?,'AVAILABLE')",
                (row["id"], _json(row["receipt"]), _json(row["reference"]), row["root"]),
            )
    db.commit()


def _check_destination(state, root):
    require(
        root_identity(state["output"].parent) == state["intent"]["output_parent_identity"],
        "RESTORE_DESTINATION_CHANGED",
        "Restore destination parent identity changed",
    )
    marker = _session_marker(state["session"])
    require(
        marker == state["marker"]
        and (
            _published_owned(no_links(root), state["session"], marker)
            if root == state["output"]
            else root_identity(no_links(root)) == marker["data_identity"]
        ),
        "RESTORE_SESSION_IDENTITY",
        "Owned restore tree identity changed",
    )


def _access_private_tree(data, paths, permissions, progress):
    if not permissions:
        return
    for path, kind in paths.execute("SELECT path,kind FROM paths ORDER BY LENGTH(path),path"):
        progress.check()
        target = data.joinpath(*recovery.parts(path))
        if not target.exists():
            continue
        no_links(target)
        value = target.stat()
        require(
            (kind == "directory" and stat.S_ISDIR(value.st_mode))
            or (kind == "file" and stat.S_ISREG(value.st_mode) and value.st_nlink == 1),
            "RESTORE_OWNERSHIP",
            "Owned restore object type/link count changed",
            path=path,
        )
        # Restrictive modes may have been applied during interrupted finalization.
        # The encompassing session remains private and never follows a link.
        os.chmod(target, stat.S_IMODE(value.st_mode) | (0o700 if kind == "directory" else 0o600))


def _verify_members(
    row,
    data,
    progress,
    missing_ok=False,
    *,
    native_metadata="native",
    work=None,
    paths=None,
    selection=None,
):
    progress.phase("Read back restored package", row["receipt"]["logical_bytes"], "bytes")
    missing = False
    for member in recovery.manifest_rows(row["manifest"]):
        progress.check()
        if selection and not selection.includes(member):
            continue
        target = data.joinpath(*recovery.parts(member["name"]))
        if not target.exists():
            if missing_ok:
                missing = True
                continue
            raise Problem(
                "RESTORE_MEMBER_MISSING", "Restored member is missing", path=member["name"]
            )
        no_links(target)
        value = target.stat()
        if member["kind"] == "directory":
            require(
                stat.S_ISDIR(value.st_mode),
                "RESTORE_MEMBER_CHANGED",
                "Restored directory type changed",
            )
        else:
            require(
                stat.S_ISREG(value.st_mode)
                and value.st_nlink == 1
                and value.st_size == member["size"],
                "RESTORE_MEMBER_CHANGED",
                "Restored file type, link count or size changed",
                path=member["name"],
            )
            if paths is not None:
                identity = (str(value.st_dev), str(value.st_ino))
                prior = paths.execute(
                    "SELECT device,inode FROM restored_file_identities WHERE path=?",
                    (member["name"],),
                ).fetchone()
                if prior is not None:
                    recovery.check(
                        tuple(prior) == identity,
                        "Restored file identity changed: " + member["name"],
                    )
                else:
                    try:
                        paths.execute(
                            "INSERT INTO restored_file_identities VALUES (?,?,?)",
                            (member["name"], *identity),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise recovery.RecoveryError(
                            "Restore file names collide on this filesystem: " + member["name"]
                        ) from exc
            require(
                hash_file(target, progress) == member["sha256"],
                "RESTORE_MEMBER_CHANGED",
                "Restored file checksum differs; existing bytes were retained",
                path=member["name"],
            )
        if row["receipt"].get("preservation") in recovery.NATIVE_PROFILES:
            try:
                recovery.verify_native_output(
                    target, member, native_metadata, data, progress.recovery_callback()
                )
            except (FileNotFoundError, recovery.RecoveryError):
                if (
                    missing_ok
                    and row["state"] != "RESTORED"
                    and recovery.native_pending_output(target, member, native_metadata, data, work)
                ):
                    missing = True
                else:
                    raise
    return not missing


def _reject_foreign_entries(data, paths, progress):
    for parent, directories, files in os.walk(data, followlinks=False):
        for name in directories + files:
            progress.check()
            target = Path(parent) / name
            no_links(target)
            relative = target.relative_to(data).as_posix()
            row = paths.execute("SELECT kind FROM paths WHERE path=?", (relative,)).fetchone()
            if row is None:
                row = paths.execute(
                    "SELECT kind FROM native_exports WHERE path=?", (relative,)
                ).fetchone()
            require(
                row is not None,
                "RESTORE_FOREIGN_ENTRY",
                "Unexpected entry in the owned restore tree; it was retained",
                path=relative,
            )
            expected = "directory" if target.is_dir() else "file"
            require(row[0] == expected, "RESTORE_MEMBER_CHANGED", "Restored member type differs")


def _apply_metadata(state, data, paths, progress):
    permissions = state["intent"]["permissions"]
    report = recovery.MetadataApplication(permissions)
    progress.phase("Apply restored file metadata", None, "files")
    for path, mtime, mode in paths.execute(
        "SELECT path,mtime_ns,mode FROM paths WHERE kind='file'"
    ):
        progress.check()
        target = no_links(data.joinpath(*recovery.parts(path)))
        value = target.stat()
        require(
            stat.S_ISREG(value.st_mode) and value.st_nlink == 1,
            "RESTORE_OWNERSHIP",
            "File link count changed before metadata application",
        )
        with target.open("r+b" if os.name == "nt" else "rb") as stream:
            attributes = paths.execute(
                "SELECT values_json FROM attrs WHERE path=?", (path,)
            ).fetchone()
            if attributes and not state["intent"]["discard_xattrs"]:
                recovery.apply_xattrs(target, json.loads(attributes[0]))
            os.utime(target, ns=(mtime, mtime))
            if permissions:
                os.chmod(target, mode & 0o777)
            report.observe(os.fstat(stream.fileno()), path, "file", mtime, mode)
            os.fsync(stream.fileno())
        progress.advance(1, path)
    progress.phase("Apply directory metadata last", None, "directories")
    for path, mtime, mode, explicit in paths.execute(
        "SELECT path,mtime_ns,mode,explicit FROM paths WHERE kind='directory' ORDER BY LENGTH(path) DESC,path"
    ):
        progress.check()
        target = data.joinpath(*recovery.parts(path))
        target.mkdir(parents=True, exist_ok=True)
        no_links(target)
        fd = (
            os.open(target, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            if os.name != "nt"
            else None
        )
        try:
            if explicit:
                attributes = paths.execute(
                    "SELECT values_json FROM attrs WHERE path=?", (path,)
                ).fetchone()
                if attributes and not state["intent"]["discard_xattrs"]:
                    recovery.apply_xattrs(target, json.loads(attributes[0]))
                os.utime(target, ns=(mtime, mtime))
                if permissions:
                    os.chmod(target, mode & 0o777)
                report.observe(
                    os.fstat(fd) if fd is not None else target.stat(),
                    path,
                    "directory",
                    mtime,
                    mode,
                )
            if fd is not None:
                os.fsync(fd)
        finally:
            if fd is not None:
                os.close(fd)
        progress.advance(1, path)
    fsync_dir(data)
    return report.result()


def _observe_published_metadata(state, data, paths, progress):
    """Reconcile without silently changing an already published directory."""
    report = recovery.MetadataApplication(state["intent"]["permissions"])
    progress.phase("Read back published metadata", None, "members")
    for path, kind, mtime, mode in paths.execute(
        "SELECT path,kind,mtime_ns,mode FROM paths WHERE explicit=1"
    ):
        progress.check()
        target = no_links(data.joinpath(*recovery.parts(path)))
        report.observe(target.stat(), path, kind, mtime, mode)
        attributes = paths.execute("SELECT values_json FROM attrs WHERE path=?", (path,)).fetchone()
        if attributes and not state["intent"]["discard_xattrs"]:
            expected = recovery.xattr_values(json.loads(attributes[0]))
            names = {
                name
                for name in os.listxattr(target, follow_symlinks=False)
                if name.startswith("user.")
            }
            require(
                names == set(expected)
                and all(
                    os.getxattr(target, name, follow_symlinks=False) == value
                    for name, value in expected.items()
                ),
                "RESTORE_METADATA_CHANGED",
                "Published user attributes differ; existing metadata was retained",
                path=path,
            )
        progress.advance(1, path)
    return {**report.result(), "read_only_reconciliation": True}


def restore(
    bundles,
    output=None,
    *,
    session=None,
    packages=None,
    member_paths=None,
    permissions=None,
    discard_xattrs=None,
    native_metadata=None,
    approval=None,
    progress=None,
):
    progress = progress or Progress()
    args = {
        "bundles": bundles,
        "output": output,
        "session": session,
        "packages": packages,
        "member_paths": member_paths,
        "permissions": permissions,
        "discard_xattrs": discard_xattrs,
        "native_metadata": native_metadata,
    }
    # Review the same references that execution will use. Resolving the roots
    # again after checking approval could silently select a replacement set.
    state = _inspect(progress=progress, **args)
    review = _review(state, progress)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Collection restore needs its current review",
        required=review["approval"],
    )
    has_native = any(
        row["receipt"].get("preservation") in recovery.NATIVE_PROFILES
        for row in state["rows"].values()
    )
    native_report = {
        "native_metadata_policy": state["native_metadata"],
        "native_metadata_applied": has_native and state["native_metadata"] == "native",
        "native_metadata_representation": "NOT_REQUESTED"
        if not has_native
        else "NATIVE"
        if state["native_metadata"] == "native"
        else "PORTABLE_EXPORT"
        if state["native_metadata"] == "portable"
        else "DISCARDED",
        "native_metadata_requirements": review["native_metadata_requirements"],
        "metadata_loss": has_native and state["native_metadata"] == "discard",
    }
    storage_check = recovery.probe_storage(
        state["output"].parent,
        "restore",
        progress.recovery_callback(),
        native_profiles={
            row["receipt"].get("preservation", recovery.BASE_PROFILE)
            for row in state["rows"].values()
        },
        native_policy=state["native_metadata"],
    )
    _check_media(state, progress)
    with _paths(state, progress) as paths:
        capacity, _ = _capacity_review(state, paths, progress)
        _require_capacity(capacity, state["missing_count"] == 0)
    marker = _initialize(state)
    session = state["session"]
    progress.event("INFO", "RESTORE_SESSION", session=str(session), output=str(state["output"]))
    with locked(session / "SESSION.lock"), _session_db(
        session
    ) as db, contextlib.ExitStack() as stack:
        data = state["output"] if state["output"].exists() else session / "data"
        _check_destination(state, data)
        _register(state, db, progress)
        # From here use the checksum-verified private copies, also on resume.
        paths = stack.enter_context(_paths(state, progress))
        published = data == state["output"]
        if not published:
            _access_private_tree(data, paths, state["intent"]["permissions"], progress)
        _reject_foreign_entries(data, paths, progress)
        recovery.prepare_destination_directories(
            data, paths, progress.recovery_callback(), existing=True, create=not published
        )
        pending = set(state["missing_packages"])
        results = []
        progress.set_overall(0, state["expected_count"], "restored and verified packages")
        for ident in sorted(state["rows"]):
            row = state["rows"][ident]
            progress.check()
            progress.set_package(ident, len(results) + 1, state["expected_count"])
            _check_destination(state, data)
            existing_verified = _verify_members(
                row,
                data,
                progress,
                missing_ok=True,
                native_metadata=state["native_metadata"],
                work=no_links(session / "work"),
                paths=paths,
                selection=state["selection"],
            )
            if existing_verified and row["state"] == "RESTORED":
                result = {"package_id": ident, "state": "RESTORED_BYTES_VERIFIED", "reused": True}
            elif published:
                raise Problem(
                    "RESTORE_MEMBER_MISSING", "Published collection is missing a recorded member"
                )
            elif row["available"]:
                result = recovery.verify_package(
                    Path(row["root"]),
                    row["reference"],
                    progress.recovery_callback(),
                    data,
                    discard_xattrs=state["intent"]["discard_xattrs"],
                    native_metadata=state["native_metadata"],
                    _transactional_work=no_links(session / "work"),
                    _defer_directory_xattrs=True,
                    _selection=state["selection"],
                )
                _verify_members(
                    row,
                    data,
                    progress,
                    native_metadata=state["native_metadata"],
                    work=no_links(session / "work"),
                    paths=paths,
                    selection=state["selection"],
                )
                result["state"] = "RESTORED_BYTES_VERIFIED"
            else:
                pending.add(ident)
                continue
            db.execute(
                "UPDATE packages SET state='RESTORED',result=?,verified=? WHERE id=?",
                (_json(result), now(), ident),
            )
            db.commit()
            results.append(result)
            progress.set_overall(
                len(results), state["expected_count"], "restored and verified packages"
            )
        missing_count = state["expected_count"] - len(results)
        if missing_count:
            require(
                not published,
                "RESTORE_PUBLICATION",
                "Published output has incomplete package coverage",
            )
            db.execute(
                "INSERT INTO meta VALUES('state','WAITING_MEDIA') ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )
            db.commit()
            return {
                "state": "WAITING_MEDIA",
                **({"scope": "SELECTED_PACKAGES"} if state["intent"]["requested"] else {}),
                **(state["selection"].evidence() if state["selection"] else {}),
                "retained_partials": capacity["retained_partials"],
                "execution_state": "WAITING",
                "session": str(session),
                "output": str(state["output"]),
                "published": False,
                "packages": len(results),
                "expected_packages": state["expected_count"],
                **_media_request(state, pending, missing_count),
                "results": results,
                **native_report,
            }
        _reject_foreign_entries(data, paths, progress)
        recovery.verify_destination_directories(data, paths, progress.recovery_callback())
        if not published:
            _prepare_publication(state, data)
        metadata = (
            _observe_published_metadata(state, data, paths, progress)
            if published
            else _apply_metadata(state, data, paths, progress)
        )
        _check_destination(state, data)
        if not published:
            db.execute(
                "INSERT INTO meta VALUES('state','READY') ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )
            db.commit()
            recovery.publish_new(data, state["output"])
        # A previous process can die after rename but before this durability
        # barrier. Reconciliation repeats it before recording completion.
        fsync_dir(state["output"].parent)
        require(
            _published_owned(state["output"], session, marker),
            "RESTORE_PUBLICATION",
            "Published restore identity differs from the owned tree",
        )
        db.execute(
            "INSERT INTO meta VALUES('state','COMPLETE') ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        db.commit()
        return {
            "state": "RESTORED_VERIFIED",
            "retained_partials": capacity["retained_partials"],
            "session": str(session),
            "output": str(state["output"]),
            "published": True,
            "packages": len(results),
            "expected_packages": state["expected_count"],
            "missing_packages": 0,
            "missing_package_ids": [],
            "results": results,
            **native_report,
            "metadata_loss": native_report["metadata_loss"]
            or metadata["state"] == "DEGRADED"
            or (
                state["intent"]["discard_xattrs"]
                and any(
                    row["receipt"].get("preservation") == recovery.XATTR_PROFILE
                    for row in state["rows"].values()
                )
            ),
            "metadata_application": metadata,
            "storage_check": storage_check,
            "scope": "COMPLETE_PLAN"
            if state["intent"]["requested"] is None
            else "SELECTED_PACKAGES",
            **(state["selection"].evidence() if state["selection"] else {}),
            "source_dependency": "Cached checked manifests and restored bytes; no source filesystem or original workspace required",
        }
