"""Portable, bounded plan review from the shared planning and catalogue models."""

from __future__ import annotations

from html import escape
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import analytics, capacity, planning, recovery, recovery_commands, resources
from .progress import Progress
from .store import Store
from .util import (
    Problem,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    hash_file,
    no_links,
    now,
    require,
    uid,
)


def _commands(bundle, packages, *, complete, index=None):
    root = str(Path(bundle).absolute()) if bundle else "ARCHIVE_SET"
    return recovery_commands.commands(index, root=root, packages=packages, complete=complete)


def _page_selection(store, plan_id, packages, progress):
    """Charge extra directory IDs only for the sources shown on this page."""
    visible = {row["id"] for row in packages}
    sources = {row["snapshot_id"] for row in packages}
    selected = list(visible)
    remaining = resources.window().cache
    omitted = 0
    if sources:
        for ident, source in store.db.execute(
            "SELECT id,snapshot_id FROM packages WHERE plan_id=? AND kind='directories' ORDER BY id",
            (plan_id,),
        ):
            progress.check()
            if source not in sources or ident in visible:
                continue
            # Allow space for the retained string and its copies in the
            # selection and both serialized command arrays.
            remaining -= sys.getsizeof(ident) + 3 * len(canonical(ident)) + 2 * len(b'"--package",')
            if remaining < 0:
                omitted += 1
            else:
                selected.append(ident)
    selected.sort()
    return {
        "packages": selected,
        "packages_omitted": omitted,
        "complete": not omitted,
        "includes_metadata_dependencies": not omitted,
        "scope": "Packages on this review page plus their directory metadata; other plan pages are excluded",
    }


def plan_review(
    store: Store,
    plan_id: str,
    *,
    media: list[dict] | None = None,
    bundle: str | None = None,
    limit: int = 100,
    offset: int = 0,
    preservation: str = "logical-files-v1",
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Review a page of decisions and placements without source/payload reads.

    Every truncated collection states its total and omitted count. An export is
    review evidence, never an execution approval or proof of current disk fit.
    """
    page, p = analytics.Page(limit, offset), progress or Progress()
    plan = store.need("plans", plan_id)
    # Explicit plan review may read the named kit metadata. This is separate
    # from the effect-free Operation details projection and never executes it.
    index = recovery.validate_kit(bundle)["index"] if bundle else None
    require(
        index is None or index.get("plan_id") == plan_id,
        "REVIEW_ARCHIVE",
        "The selected archive does not belong to this plan",
    )
    require(
        media is None or (isinstance(media, list) and len(media) > 0),
        "REVIEW_MEDIA",
        "Choose at least one medium for allocation",
    )
    estimates = analytics.estimates(
        store, plan_id, limit=limit, offset=offset, preservation=preservation, progress=p
    )
    by_id = {row["package_id"]: row for row in estimates["rows"]}
    packages = store.rows(
        "SELECT * FROM packages WHERE plan_id=? ORDER BY id LIMIT ? OFFSET ?",
        (plan_id, page.limit, page.offset),
    )
    for package in packages:
        p.check()
        package["estimate"] = by_id[package["id"]]
    source_count = store.db.execute(
        "SELECT COUNT(*) FROM plan_sources WHERE plan_id=?", (plan_id,)
    ).fetchone()[0]
    sources = store.rows(
        "SELECT ps.snapshot_id,ps.namespace,s.id AS source_id,s.label,s.root,sn.backend,sn.state,sn.provenance "
        "FROM plan_sources ps JOIN snapshots sn ON sn.id=ps.snapshot_id JOIN sources s ON s.id=sn.source_id "
        "WHERE ps.plan_id=? ORDER BY ps.snapshot_id LIMIT ? OFFSET ?",
        (plan_id, page.limit, page.offset),
    )
    for source in sources:
        source["provenance"] = json.loads(source["provenance"])
    placements = []
    allocation_summary = None
    if media is not None:
        allocation = planning.allocate_plan(
            store, plan_id, media, bundle=bundle, preservation=preservation, progress=p
        )
        for medium in allocation["media"]:
            ids = medium["packages"]
            shown = ids[page.offset : page.offset + page.limit]
            item = {
                key: medium[key]
                for key in (
                    "id",
                    "kind",
                    "capacity",
                    "reserve",
                    "occupied",
                    "usable",
                    "used",
                    "max_file",
                    "package_bytes",
                    "recovery_kit_bytes",
                    "set_allowance_bytes",
                    "protocol_metadata_bytes",
                    "metadata_completeness",
                )
                if key in medium
            }
            item.update(
                {
                    "packages": shown,
                    "package_count": len(ids),
                    "packages_omitted": len(ids) - len(shown),
                    "selection_complete": len(ids) == len(shown),
                    "recovery_commands": _commands(
                        bundle, shown, complete=len(ids) == len(shown), index=index
                    ),
                }
            )
            placements.append(item)
        unallocated = allocation["unallocated"]
        allocation_summary = {
            "measurement": allocation["measurement"],
            "unallocated": unallocated[page.offset : page.offset + page.limit],
            "unallocated_count": len(unallocated),
            "metadata_dependencies_complete": allocation["metadata_dependencies_complete"],
            "basis": allocation["basis"],
        }
    selection = _page_selection(store, plan_id, packages, p)
    from . import staging_space

    controls = staging_space.Controls(
        store, plan_id, outer_depth=json.loads(plan["policy"]).get("outer_depth")
    )
    staging = capacity.staging_requirement(
        packages,
        control_bytes=controls.reserve(sum(controls.row(pkg) for pkg in packages)),
        preservation=preservation,
        extended_metadata_by_package={
            package["id"]: package["estimate"]["extended_total_allowance_bytes"]
            for package in packages
        },
    )
    if preservation == recovery.XATTR_PROFILE:
        staging["extended_metadata_allowance_basis"] = (
            "No source reads: 128 KiB PAX plus 256 KiB compressed-manifest allowance per member"
        )
    result = {
        "format": "ArchivistPlanReview/1",
        "created": now(),
        "plan": {
            **{
                key: plan[key]
                for key in ("id", "label", "created", "fingerprint", "parent_plan", "state")
            },
            **{key: json.loads(plan[key]) for key in ("counts", "policy", "provenance")},
        },
        "packages": packages,
        "total": estimates["total"],
        "limit": page.limit,
        "offset": page.offset,
        "packages_omitted": estimates["total"] - len(packages),
        "sources": sources,
        "source_count": source_count,
        "sources_omitted": source_count - len(sources),
        "media": placements,
        "allocation": allocation_summary,
        "page_selection": selection,
        "recovery_commands": _commands(
            bundle, selection["packages"], complete=selection["complete"], index=index
        ),
        "estimation": {
            key: estimates[key]
            for key in (
                "history_samples",
                "history_truncated",
                "sample_match",
                "uncertainty",
                "allocation_policy",
            )
        },
        "staging": staging,
        "staging_scope": "Shown package rows only, excluding additional dependency packages; completed builds retain all selected packages",
        "payload_verified": False,
        "source_currently_verified": False,
        "execution_approved": False,
        "basis": "Recorded plan decisions and sealed metadata when available. Run current preflight before execution.",
    }
    result["review_sha256"] = digest(result)
    return result


def render_html(report: dict[str, Any]) -> str:
    """One offline HTML document; all user-controlled data is escaped."""
    require(
        report.get("format") == "ArchivistPlanReview/1", "REVIEW_FORMAT", "Expected a plan review"
    )
    plan = report["plan"]

    def cell(value):
        return "<td>" + escape(str(value)) + "</td>"

    package_rows = []
    for package in report["packages"]:
        estimate = package["estimate"]
        package_rows.append(
            "<tr>"
            + "".join(
                cell(value)
                for value in (
                    package["id"],
                    package["anchor"] or "/",
                    package["reason"],
                    package["codec"],
                    package["logical_bytes"],
                    estimate["forecast_encoded_bytes"],
                    estimate["extended_metadata_allowance_bytes"],
                    estimate["basis"],
                )
            )
            + "</tr>"
        )
    media_rows = [
        "<tr>"
        + "".join(
            cell(value)
            for value in (
                medium["id"],
                medium.get("kind", "disk"),
                medium["used"],
                medium["usable"],
                medium.get("protocol_metadata_bytes", 0),
                medium["package_count"],
                ", ".join(medium["packages"]),
                medium["packages_omitted"],
            )
        )
        + "</tr>"
        for medium in report["media"]
    ]
    omitted = report["page_selection"].get("packages_omitted", 0)
    notice = (
        f"<p>This review omitted {escape(str(omitted))} directory packages to fit available memory. "
        "Review a smaller selection or retry when more memory is available.</p>"
        if omitted
        else ""
    )
    commands = escape(json.dumps(report["recovery_commands"], ensure_ascii=False, indent=2))
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'\">"
        "<title>Archivist plan review</title><style>body{font:16px sans-serif;margin:2em;max-width:90em;line-height:1.5}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid #777;padding:.4em;text-align:left;overflow-wrap:anywhere}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere}.scroll{overflow:auto;max-width:100%}body{overflow-wrap:anywhere}@media(max-width:520px){body{margin:1em}}@media print{body{margin:0;max-width:none}.scroll{overflow:visible}tr{break-inside:avoid}}</style>"
        "<h1>Archivist plan review</h1><p>"
        + escape(plan["label"])
        + "</p><p>Plan: "
        + escape(plan["id"])
        + "<br>Fingerprint: "
        + escape(plan["fingerprint"])
        + "<br>Created: "
        + escape(report["created"])
        + "</p>"
        + "<p><strong>Review only.</strong> Sources and payloads have not been read or verified. "
        "Use current preflight before a build, copy or restore.</p><p>Package page: "
        + str(report["offset"])
        + " onward; "
        + str(len(report["packages"]))
        + " shown of "
        + str(report["total"])
        + ". Omitted: "
        + str(report["packages_omitted"])
        + ".</p>"
        '<div class="scroll"><table><thead><tr><th>Package</th><th>Folder</th><th>Reason</th><th>Codec</th>'
        "<th>Logical bytes</th><th>Forecast bytes</th><th>Extra PAX allowance</th><th>Basis</th></tr></thead><tbody>"
        + "".join(package_rows)
        + '</tbody></table></div><h2>Media selections</h2><div class="scroll"><table><thead><tr><th>Medium</th>'
        "<th>Kind</th><th>Used bytes</th><th>Usable bytes</th><th>Protocol bytes</th><th>Packages</th><th>Shown selection</th><th>Omitted</th></tr></thead><tbody>"
        + "".join(media_rows)
        + "</tbody></table></div><h2>Recovery command arguments</h2>"
        + notice
        + "<pre>"
        + commands
        + "</pre><p>"
        + escape(report["estimation"]["uncertainty"])
        + "</p><p>Review digest: "
        + escape(report["review_sha256"])
        + "</p></html>\n"
    )


def export_review(
    store: Store,
    plan_id: str,
    output: str,
    *,
    media: list[dict] | None = None,
    bundle: str | None = None,
    limit: int = 100,
    offset: int = 0,
    preservation: str = "logical-files-v1",
    progress: Progress | None = None,
    format: str = "json",
) -> dict[str, Any]:
    """Publish a new review file outside source trees and the evidence workspace."""
    require(format in ("json", "html"), "REVIEW_FORMAT", "Choose json or html")
    p = progress or Progress()
    target = no_links(Path(output), missing_ok=True)
    require(
        not target.exists() and target.parent.is_dir(),
        "REVIEW_OUTPUT",
        "Choose a new file under an existing directory",
    )
    require(
        disjoint(target, store.root),
        "REVIEW_OVERLAP",
        "Review output must be outside the workspace",
    )
    for recorded in store.source_roots():
        p.check()
        require(
            disjoint(target, Path(recorded)),
            "REVIEW_OVERLAP",
            "Review output must be outside all recorded source roots",
        )
    if bundle is not None:
        require(
            disjoint(target, no_links(Path(bundle))),
            "REVIEW_OVERLAP",
            "Review output must be outside the archive set",
        )
    report = plan_review(
        store,
        plan_id,
        media=media,
        bundle=bundle,
        limit=limit,
        offset=offset,
        preservation=preservation,
        progress=p,
    )
    content = (
        (canonical(report) + b"\n") if format == "json" else render_html(report).encode("utf-8")
    )
    require(
        len(content) <= 64 * 1024 * 1024,
        "REVIEW_SIZE",
        "Review exceeds 64 MiB; reduce the page size",
    )
    partial = target.with_name(target.name + ".partial-" + uid("review"))
    try:
        p.check()
        with partial.open("xb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        p.check()
        recovery.publish_new(partial, target)
        fsync_dir(target.parent)
    except Problem as exc:
        if partial.exists():
            exc.detail["partial"] = str(partial)
        raise
    except Exception as exc:
        raise Problem(
            "REVIEW_PUBLICATION",
            "Could not publish review; completed output was not replaced",
            partial=str(partial),
            cause=str(exc),
        ) from exc
    return {
        "path": str(target),
        "format": format,
        "bytes": len(content),
        "sha256": hash_file(target),
        "review_sha256": report["review_sha256"],
        "plan_id": plan_id,
        "offset": offset,
        "limit": limit,
        "packages_omitted": report["packages_omitted"],
        "payload_verified": False,
        "execution_approved": False,
    }
