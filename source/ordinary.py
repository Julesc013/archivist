"""Bounded service requests and receipts for the independent ordinary archive reader."""

from __future__ import annotations

from pathlib import Path

from . import foreign_archive, recovery
from .util import Problem, canonical, digest, disjoint, no_links, require, root_identity


def _request(args, *, writing=False):
    keys = {"input", "format", "members"}
    if writing:
        keys.update(("output", "data_only"))
    else:
        keys.add("expect_sha256")
    require(
        isinstance(args, dict) and set(args) <= keys,
        "ARGUMENTS",
        "Unsupported ordinary archive option",
    )
    path = args.get("input")
    require(
        isinstance(path, str) and path and "\0" not in path, "ARCHIVE", "Choose an archive file"
    )
    container = args.get("format", "auto")
    require(
        container in ("tar", "zip", "7z") or (not writing and container == "auto"),
        "ARCHIVE_FORMAT",
        "Choose TAR, ZIP or non-solid 7z",
    )
    members = args.get("members", [])
    require(
        isinstance(members, list)
        and len(members) <= 1000
        and all(isinstance(name, str) and name and "\0" not in name for name in members)
        and len(set(members)) == len(members)
        and len(canonical(members)) <= 256 * 1024,
        "ARCHIVE_SELECTION",
        "Select up to 1,000 distinct file paths within 256 KiB",
    )
    return path, container, members


def _receipt(report, callback):
    # Preserve one deterministic digest of every recorded entry and observed
    # file hash. Keep SQLite job history bounded even for a 100,000-entry input.
    rows = report["entries"]
    examples = []
    used = 0
    for row in rows:
        if "observed_sha256" in row:
            item = {key: row[key] for key in ("path", "bytes", "observed_sha256")}
            used += len(canonical(item))
            if used > 64 * 1024 or len(examples) == 100:
                break
            examples.append(item)
    return {
        "format": "ArchivistOrdinaryContent/1",
        "container": report["container"],
        **(
            {key: report[key] for key in ("compression", "decode_passes")}
            if "compression" in report
            else {}
        ),
        "state": report["state"],
        "selection": report["selection"],
        "files_hashed": report["files_hashed"],
        "bytes_hashed": report["bytes_hashed"],
        "integrity": report["integrity"],
        "selection_sha256": foreign_archive.listing_hash(rows, callback),
        "hashes": examples,
        "hashes_omitted": report["files_hashed"] - len(examples),
    }


def verify(args, progress):
    path, container, members = _request(args)
    expected = args.get("expect_sha256")
    require(
        expected is None or recovery.sha_text(expected),
        "ARCHIVE_DIGEST",
        "Supply the 64 lowercase hexadecimal digits of a previous selection SHA-256",
    )
    callback = progress.recovery_callback()
    try:
        report = foreign_archive.inspect(
            path, container, verify=True, members=members, progress=callback, allow_auto=True
        )
        result = _receipt(report, callback)
        if expected is not None:
            require(
                result["selection_sha256"] == expected,
                "ARCHIVE_MISMATCH",
                "Listing or selected content differs from the supplied reference",
                expected=expected,
                observed=result["selection_sha256"],
            )
            result["state"] = "REFERENCE_MATCH"
            result["integrity"] = "Listing and selected content match the supplied reference."
        return result
    except (recovery.RecoveryError, OSError) as exc:
        raise Problem("ARCHIVE_READ", str(exc)) from exc


def _restore_request(store, args):
    """Bind only ordinary files to a new tree outside the control area."""
    path, container, members = _request(args, writing=True)
    require(
        args.get("data_only") is True, "METADATA_POLICY", "Explicitly accept data-only recovery"
    )
    output = args.get("output")
    require(
        isinstance(output, str) and output and "\0" not in output,
        "ARCHIVE_OUTPUT",
        "Choose a new folder",
    )
    target = no_links(Path(output), missing_ok=True)
    source = no_links(Path(path))
    require(
        disjoint(target, store.root) and disjoint(target, source),
        "ARCHIVE_OUTPUT",
        "Restore outside the control workspace and archive",
    )
    return {"path": str(source), "container": container, "output": str(target), "members": members}


def review(store, args, progress, *, existing=None):
    """Recheck the service boundary while leaving member replay to the reader.

    The reader proof binds source, destination, listing, selection and decoded
    content. On execution the reader checks the first four before creating a
    partial, then the decoded content and readback before publication. Repeating
    the full review under the writer lock would add a third payload pass.
    """
    request = _restore_request(store, args)
    if existing is None:
        try:
            evidence = foreign_archive.review_restore(
                **request, progress=progress.recovery_callback()
            )
        except (recovery.RecoveryError, OSError) as exc:
            raise Problem("ARCHIVE_REVIEW", str(exc)) from exc
    else:
        parts = existing.split(".")
        require(
            len(parts) == 3 and all(recovery.sha_text(part) for part in parts),
            "APPROVAL",
            "Review the ordinary archive restore again",
        )
        evidence = {"approval": ".".join(parts[:2]), "output": request["output"]}
    binding = digest(
        {
            "operation": "archive_restore",
            "data_only": True,
            "request": request,
            "reader": evidence["approval"],
            "workspace": str(store.root),
            "identity": root_identity(store.root),
            "collection": store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        }
    )
    return {**evidence, "ordinary_binding": binding}


def restore(store, args, progress):
    args = dict(args)
    proof = args.pop("approval")
    request = _restore_request(store, args)
    try:
        report = foreign_archive.restore(
            **request, approval=proof, progress=progress.recovery_callback()
        )
    except (recovery.RecoveryError, OSError, Problem) as exc:
        locations = {
            key: getattr(exc, key)
            for key in ("partial_path", "published_path")
            if hasattr(exc, key)
        }
        if isinstance(exc, Problem):
            exc.detail.update(locations)
            raise
        raise Problem("ARCHIVE_RESTORE", str(exc), **locations) from exc
    # No cancellable work after publication. Readback checked this proof.
    return {
        **report["restore"],
        "container": report["container"],
        **(
            {key: report[key] for key in ("compression", "decode_passes")}
            if "compression" in report
            else {}
        ),
        "bytes_read_back": report["bytes_hashed"],
        "selection_sha256": proof.split(".")[1],
    }
