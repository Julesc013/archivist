"""One disposable exact filesystem observation and plan, with an optional checked save."""

from __future__ import annotations

from pathlib import Path
import sqlite3

from . import evidence, inventory, planning
from .store import Store
from .survey import DEFAULT_QUEUE, HEAD_BYTES
from .util import Problem, canonical, disjoint, no_links, require, root_identity

DEFAULT_LIMIT = 256 * 1024**2


def options(control, args):
    require(
        isinstance(args, dict)
        and set(args) <= {"root", "label", "policy", "ram_budget", "queue_bytes", "cross_mounts"}
        and isinstance(args.get("root"), str)
        and args["root"]
        and "\0" not in args["root"]
        and type(args.get("cross_mounts", False)) is bool,
        "RAM_OPTIONS",
        "Choose one mounted folder and valid planning options",
    )
    label = args.get("label", "Archive plan")
    require(
        isinstance(label, str) and 0 < len(label) <= 4096 and "\0" not in label,
        "PLAN_LABEL",
        "Enter a plan name",
    )
    limit = args.get("ram_budget", DEFAULT_LIMIT)
    queue = args.get("queue_bytes", DEFAULT_QUEUE)
    require(
        type(limit) is int and 1024**2 <= limit <= 8 * 1024**3,
        "RAM_LIMIT",
        "Allow 1 MiB to 8 GiB per SQLite database",
    )
    require(
        type(queue) is int and 1024 <= queue <= 1024**3,
        "RAM_LIMIT",
        "Allow 1 KiB to 1 GiB for queued paths",
    )
    policy = planning.resolve_policy(args.get("policy"))
    root = no_links(Path(args["root"]))
    require(root.is_dir(), "SOURCE_DIR", "Source must be a directory")
    require(
        control is None or disjoint(root, control.root),
        "SOURCE_WORKSPACE",
        "Choose a source outside the control workspace",
    )
    return root, limit, queue, policy


def preview(store, plan, policy):
    rows = []
    used = 0
    for record in store.db.execute(
        "SELECT kind,anchor,codec,level,file_count,dir_count,logical_bytes,estimated_bytes,reason "
        "FROM packages WHERE plan_id=? ORDER BY estimated_bytes DESC,id LIMIT 100",
        (plan["id"],),
    ):
        row = dict(record)
        used += len(canonical(row))
        if used > HEAD_BYTES:
            break
        rows.append(row)
    return {
        "grouping": policy.describe_groups(rows),
        "packages": rows,
        "truncated": plan["counts"]["packages"] > len(rows),
        "planning_bytes": store.one(
            "SELECT SUM(estimated_bytes) n FROM packages WHERE plan_id=?", (plan["id"],)
        )["n"]
        or 0,
    }


def run(control, args, progress, *, output=None, checked_source=None):
    root, limit, queue, policy = options(control, args)
    identity = root_identity(root)
    if output is not None:
        require(
            control is not None and checked_source == identity,
            "SOURCE_CHANGED",
            "Source changed after save approval",
        )
    try:
        progress.check()
        with Store.in_memory(limit) as store, progress.sqlite(store.db):
            scan = inventory.scan_filesystem(
                store,
                root,
                None,
                progress,
                cross_mounts=args.get("cross_mounts", False),
                queue_bytes=queue,
            )
            require(
                root_identity(no_links(root)) == identity,
                "SOURCE_CHANGED",
                "Source changed during the scan",
            )
            plan = planning.create_plan(
                store,
                [scan["snapshot_id"]],
                progress,
                label=args.get("label", "Archive plan"),
                policy=policy.record(),
            )
            result = {
                "format": "ArchivistTrial/1",
                "scope": "One exact in-memory scan and plan. Only a saved project can be reopened.",
                "scan": scan,
                "plan": plan,
                "state": plan["state"],
                "saved": False,
                "database_bytes": store.db.execute("PRAGMA page_size").fetchone()[0]
                * store.db.execute("PRAGMA page_count").fetchone()[0],
                "limit_per_database": limit,
                "queue_bytes": queue,
                "payload_bytes_read": 0,
                **preview(store, plan, policy),
            }
            progress.check()
            if output is not None:
                require(
                    root_identity(no_links(root)) == checked_source,
                    "SOURCE_CHANGED",
                    "Source changed before export",
                )
                result["export"] = evidence.export_workspace(
                    store, output, progress, control_root=control.root
                )
                result["saved"] = True
            return result
    except sqlite3.OperationalError as exc:
        if (
            getattr(exc, "sqlite_errorcode", None) == getattr(sqlite3, "SQLITE_FULL", 13)
            or "database or disk is full" in str(exc).lower()
        ):
            raise Problem(
                "RAM_LIMIT",
                "SQLite capacity reached. Increase the RAM allowance or use a disk workspace.",
                limit_per_database=limit,
            ) from exc
        raise
