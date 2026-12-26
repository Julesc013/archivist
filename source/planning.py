"""Directory-first planning using indexed observations; never reads source payloads."""

from __future__ import annotations
import hashlib
import json
import math
import re
import tarfile
from dataclasses import asdict, dataclass
from pathlib import Path
from . import composition, compression, group_edits, membership, preservation
from . import capacity, packing, quantities, recovery, replica_kit
from .progress import Progress
from .traversal import MAX_PATH_BYTES
from .util import MAX_AGGREGATE, canonical, digest, now, require, root_identity, uid

PACKAGE_OVERHEAD = 10240
MAX_GROUP_DEPTH = MAX_PATH_BYTES // 2
AUTO_FLEXIBILITY = 10


@dataclass(frozen=True)
class Policy:
    minimum: int = 0
    target: int = recovery.MAX_BYTES
    maximum: int = recovery.MAX_BYTES
    keep_whole: int = 0
    merge_below: int = 0
    codec: str = compression.DEFAULT
    level: int = compression.PROFILES[compression.DEFAULT]["default"]
    text_fraction: float = 0.60
    text_minimum: int = 1_000_000_000
    outer_depth: int = 4
    group_depth: int = 0
    tar_format: str = "pax"
    target_slack: int | None = None
    minimum_slack: int = 0
    cache_mix: bool = True
    locked_packages: tuple[str, ...] = ()

    def __post_init__(self):
        if isinstance(self.locked_packages, list):
            object.__setattr__(self, "locked_packages", tuple(self.locked_packages))

    def preferred_minimum(self):
        """Minimum acceptable payload, rounded up so the allowance is never exceeded."""
        return (self.minimum * (100 - self.minimum_slack) + 99) // 100

    def merge_threshold(self):
        return self.merge_below or self.preferred_minimum()

    def preferred_limit(self):
        """Byte ceiling for automatic joins. A single file may exceed it."""
        if self.target_slack is None:
            return self.maximum
        return min(self.maximum, self.target * (100 + self.target_slack) // 100)

    def whole_limit(self):
        return min(self.keep_whole or self.maximum, self.preferred_limit())

    def describe_groups(self, packages):
        preferred = self.preferred_limit()
        locked = set(self.locked_packages)
        for row in packages:
            if row["kind"] == "data":
                if locked and row["id"] in locked:
                    row["locked"] = True
                amount = row["estimated_bytes"]
                row["size_advice"] = {
                    "above_preference": amount > preferred,
                    "over_limit_bytes": max(0, amount - self.maximum),
                    "single_file": row["file_count"] == 1,
                }
        return {
            "depth": self.group_depth or "auto",
            "target_slack": self.target_slack,
            "minimum_slack": self.minimum_slack,
            "minimum_payload_bytes": self.preferred_minimum(),
            "merge_below_bytes": self.merge_threshold(),
            "preferred_bytes": preferred,
            "whole_subtree_bytes": self.whole_limit(),
            "hard_maximum": self.maximum,
        }

    def record(self):
        # Preserve the identity of frozen automatic plans, including handoffs.
        values = asdict(self)
        if self.locked_packages:
            values["locked_packages"] = list(self.locked_packages)
        else:
            del values["locked_packages"]
        if self.target_slack is None:
            del values["target_slack"]
        if not self.minimum_slack:
            del values["minimum_slack"]
        if self.cache_mix:
            del values["cache_mix"]
        if not self.group_depth:
            del values["group_depth"]
        if self.tar_format == "pax":
            del values["tar_format"]
        return values

    def headers(self, package):
        """ZIP and 7z use their own headers. Directory evidence always uses full PAX."""
        if package["kind"] == "data" and package["codec"] not in recovery.CONTAINER_METHODS:
            return self.tar_format
        return "pax"

    def validate(self):
        require(
            type(self.minimum_slack) is int and 0 <= self.minimum_slack <= 100,
            "POLICY_RANGE",
            "Minimum flexibility must be a whole percentage from 0 to 100",
        )
        require(
            self.target_slack is None
            or type(self.target_slack) is int
            and 0 <= self.target_slack <= 100,
            "POLICY_RANGE",
            "Target flexibility must be a whole percentage from 0 to 100",
        )
        require(
            isinstance(self.locked_packages, tuple)
            and all(
                isinstance(pid, str) and re.fullmatch(r"P[0-9]{6,}", pid)
                for pid in self.locked_packages
            )
            and self.locked_packages == tuple(sorted(set(self.locked_packages))),
            "POLICY_LOCKS",
            "Invalid locked package list",
        )
        require(type(self.cache_mix) is bool, "POLICY_RANGE", "The file mix cache is on or off")
        require(
            self.tar_format in ("pax",) + recovery.TAR_HEADERS,
            "TAR_FORMAT",
            "Choose pax, ustar or gnu",
        )
        require(
            all(
                type(v) is int and 0 <= v <= MAX_AGGREGATE
                for v in (
                    self.minimum,
                    self.target,
                    self.maximum,
                    self.keep_whole,
                    self.merge_below,
                    self.text_minimum,
                )
            ),
            "POLICY_SIZE",
            "Sizes must be nonnegative integers",
        )
        require(
            0 <= self.minimum <= self.target <= self.maximum
            and 16384 <= self.maximum <= recovery.MAX_BYTES,
            "POLICY_LIMIT",
            "Require minimum <= target <= maximum; maximum must be 16 KiB to 256 TiB",
        )
        require(
            isinstance(self.codec, str) and self.codec in compression.PROFILES,
            "CODEC",
            "Supported choices: " + ", ".join(compression.PROFILES),
        )
        require(
            compression.valid_level(self.codec, self.level),
            "CODEC_LEVEL",
            "Compression level outside supported range",
        )
        require(
            type(self.text_fraction) in (int, float)
            and 0 <= self.text_fraction <= 1
            and type(self.outer_depth) is int
            and 0 <= self.outer_depth <= MAX_GROUP_DEPTH
            and type(self.group_depth) is int
            and 0 <= self.group_depth <= MAX_GROUP_DEPTH,
            "POLICY_RANGE",
            "Invalid ratio or layout depth",
        )
        return self


SIZE_FIELDS = ("minimum", "target", "maximum")


def new_sizes(values):
    """Leave omitted sizes open until the selected inventory is known."""
    if (
        "target_slack" not in values
        and "minimum_slack" not in values
        and any(key not in values for key in SIZE_FIELDS)
    ):
        values.update(target_slack=AUTO_FLEXIBILITY, minimum_slack=AUTO_FLEXIBILITY)
    return values


def package_sizes(values, cost=0, files=0):
    """Balance package count against files per restore unit using only immutable facts."""
    result = dict(values)
    require(
        all(type(result[k]) is int for k in SIZE_FIELDS if k in result),
        "POLICY_SIZE",
        "Use integer byte amounts for package sizes",
    )
    hard = result.setdefault("maximum", recovery.MAX_BYTES)
    # A small workload should not spend more bytes on tails than on entries.
    # Larger inventories can afford more independent recovery units.
    groups = max(1, math.isqrt(min(files, cost // PACKAGE_OVERHEAD)))
    target = (cost + groups - 1) // groups + PACKAGE_OVERHEAD
    target = min(hard, max(target, result.get("minimum", 0)))
    target = result.setdefault("target", target)
    result.setdefault("minimum", max(0, target - PACKAGE_OVERHEAD) // 2)
    return result


def size_for_inventory(store, snapshots, policy):
    if all(key in policy for key in SIZE_FIELDS):
        return policy
    files = cost = 0
    for observation in _observations(store, snapshots):
        root = store.one(
            "SELECT total_cost,total_files FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL",
            (observation["id"],),
        )
        if root:
            cost += quantities.decode(root["total_cost"])
            files += root["total_files"] or 0
    result = package_sizes(policy, cost, files)
    Policy(**result).validate()
    return result


def package_path(namespace, package, outer_depth):
    """Relative directory shared by the page preview and staged writer."""
    anchor = package["anchor"]
    outer = anchor.split("/", outer_depth)[:outer_depth] if anchor and outer_depth else []
    return "/".join(["packages", namespace, *outer, package["id"]])


def codec_for(policy, size, text):
    if policy.codec != "auto":
        return policy.codec
    return (
        "zstd"
        if size and text >= policy.text_minimum and text / size >= policy.text_fraction
        else "none"
    )


def namespace(source, snapshot):
    name = re.sub("[^A-Za-z0-9._-]+", "-", source["label"]).strip(".-")[:30] or "source"
    return name + "-" + snapshot[-8:]


def _observations(store, snapshots):
    require(
        isinstance(snapshots, (list, tuple))
        and snapshots
        and all(isinstance(sid, str) and sid for sid in snapshots)
        and len(set(snapshots)) == len(snapshots),
        "PLAN_SOURCES",
        "Select one or more distinct inventories",
    )
    for sid in snapshots:
        scan = store.need("snapshots", sid)
        require(
            scan["state"] in ("COMPLETE", "REVIEW"),
            "SCAN_INCOMPLETE",
            "Cannot plan from an incomplete scan",
            snapshot=sid,
            state=scan["state"],
        )
        src = store.need("sources", scan["source_id"])
        yield {
            "id": sid,
            "state": scan["state"],
            "fingerprint": scan["fingerprint"],
            "namespace": namespace(src, sid),
            "source_id": scan["source_id"],
        }


def _check_revert_scope(store, plan_id, target_plan_id):
    def observations(ident):
        return {
            tuple(row)
            for row in store.db.execute(
                "SELECT snapshot_id,namespace FROM plan_sources WHERE plan_id=?", (ident,)
            )
        }

    require(
        observations(plan_id) == observations(target_plan_id),
        "REVERT_SCOPE",
        "Revert requires identical observations and restore namespaces",
    )

    # Reverting may restore locks, but must never silently discard or change one.
    current = json.loads(store.need("plans", plan_id)["policy"]).get("locked_packages", [])
    if current:
        target = set(
            json.loads(store.need("plans", target_plan_id)["policy"]).get("locked_packages", [])
        )

        def decisions(plan, pid):
            return store.one(
                "SELECT logical_id,codec,level,anchor FROM packages WHERE plan_id=? AND id=?",
                (plan, pid),
            )

        for pid in current:
            require(
                pid in target and decisions(plan_id, pid) == decisions(target_plan_id, pid),
                "PACKAGE_LOCKED",
                f"Unlock {pid} before reverting to a different group.",
                package=pid,
            )


def review_change(store, action, arguments, progress=None, *, session=None):
    """Bind a proposed workspace write to immutable evidence using only saved inventory."""
    fields = {
        "plan": {"snapshots", "label", "policy", "workspace_reserve"},
        "revise": {"plan_id", "compression", "codec_changes", "merge", "move", "lock", "split"},
        "revert": {"plan_id", "target_plan_id"},
    }
    require(
        action in fields and set(arguments) <= fields[action], "ARGUMENTS", "Unknown plan option"
    )
    args = dict(arguments)
    if action == "plan":
        args.setdefault("label", "Archive plan")
        require(isinstance(args["label"], str), "ARGUMENTS", "Plan label must be text")
        inputs = list(_observations(store, args.get("snapshots")))
        effect = "Save a new plan from recorded inventories. No source or archive will be opened."
    else:
        inputs = []
        for key in ("plan_id", "target_plan_id") if action == "revert" else ("plan_id",):
            require(isinstance(args.get(key), str) and args[key], "ARGUMENTS", "Choose a plan")
            plan = store.need("plans", args[key])
            require(
                plan["state"] in ("READY", "REVIEW", "BLOCKED"),
                "PLAN_CHANGED",
                "Cannot edit an incomplete plan",
            )
            inputs.append({name: plan[name] for name in ("id", "label", "fingerprint", "state")})
        if action == "revert":
            _check_revert_scope(store, args["plan_id"], args["target_plan_id"])
        effect = "Save a new revision in the control workspace. Keep existing plans and archives unchanged."
    control = store
    if session:
        control, reference = session
        effect = "Create a revision in memory. Job history stays in the control workspace. Save the project before closing."
    value = {
        "operation": action,
        "workspace": str(control.root),
        "workspace_identity": root_identity(control.root),
        **({"temporary_plan": reference} if session else {}),
        "collection_id": store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        "inputs": inputs,
        "arguments": dict(args, plan_id=reference) if session else args,
        "effect": effect,
    }
    if action == "revise":
        ident = args["plan_id"]
        policy = Policy(**json.loads(plan["policy"])).validate()
        group_edits.check_shape(set(args) - {"plan_id"})
        if "lock" in args:
            _, value["lock"] = group_edits.change_locks(store, ident, policy, args["lock"])
        if "split" in args:
            value["split"], _ = group_edits.split_point(store, ident, policy, args["split"])
        if "move" in args:
            rows, value["movement"] = _move_request(
                store, ident, args["move"], policy, progress or Progress()
            )
            if policy.locked_packages:
                locked = set(policy.locked_packages)
                for row in rows:
                    if row["kind"] == "directory":
                        for ids in membership.folder_batches(
                            store, row["id"], progress or Progress(), keep=row.get("keep")
                        ):
                            group_edits.editable(locked, membership.intersecting(store, ident, ids))
        recipes = {}
        if "compression" in args or "codec_changes" in args:
            require(
                "compression" not in args or isinstance(args["compression"], dict),
                "EDIT_CODEC",
                "Compression must be an object",
            )
            value["encoding"] = _encoding_review(
                store,
                ident,
                args.get("compression"),
                args.get("codec_changes"),
                value.get("movement"),
                policy,
                args.get("merge"),
                recipes,
            )
        if "merge" in args:
            value["merge"] = group_edits.merge_summary(store, ident, policy, args["merge"], recipes)
    return {**value, "approval": digest(value)}


class Planner:
    def __init__(self, store, policy, progress, label, snapshots, origin=None):
        self.s, self.policy, self.p = store, policy.validate(), progress
        self.file_limit = recovery.payload_member_limit(policy.codec)
        self.id = uid("plan")
        self.seq = 0
        self.draft = membership.Draft(store, self.id)
        store.db.execute(
            "INSERT INTO plans VALUES (?,?,?,?,?,?,?, ?,?)",
            (
                self.id,
                label,
                now(),
                canonical(policy.record()).decode(),
                "",
                origin,
                "DRAFT",
                "{}",
                "{}",
            ),
        )
        for observation in _observations(store, snapshots):
            store.db.execute(
                "INSERT INTO plan_sources VALUES (?,?,?)",
                (self.id, observation["id"], observation["namespace"]),
            )

    def new_package(self, snapshot, kind, anchor, reason, codec):
        self.seq += 1
        pid = f"P{self.seq:06d}"
        self.s.db.execute(
            "INSERT INTO packages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.id,
                pid,
                "",
                snapshot,
                kind,
                anchor,
                reason,
                codec,
                self.policy.level if compression.PROFILES[codec]["maximum"] else 0,
                0,
                PACKAGE_OVERHEAD,
                0,
                0,
                "DRAFT",
            ),
        )
        return pid

    def add_node(self, pid, node):
        self.draft.add(pid, node)

    def add_subtree(self, pid, node):
        self.draft.assign(
            pid,
            membership.SUBTREE_FILES,
            (node,),
            self.p,
        )

    def finish_split(self, pid, amount, text):
        codec, level = compression.recipe(codec_for(self.policy, amount, text), self.policy.level)
        self.s.db.execute(
            "UPDATE packages SET codec=?,level=? WHERE plan_id=? AND id=?",
            (codec, level, self.id, pid),
        )

    def split_by_count(self, node, anchor, remaining):
        # All bytes already fit. Balance each name range, keeping a one-file
        # tail out of the limit+1 case. Never materialize the range in Python.
        cursor = ""
        while remaining:
            self.p.check()
            groups = (remaining + self.file_limit - 1) // self.file_limit
            take = (remaining + groups - 1) // groups
            pid = self.new_package(
                node["snapshot_id"], "data", anchor, "READER_MEMBER_LIMIT", "none"
            )
            amount = text = 0
            while take:
                self.p.check()
                batch = min(take, 8192)
                row = self.s.one(
                    """SELECT MAX(name) last, SUM(size) bytes, SUM(text_bytes) text FROM (
                    SELECT name,size,text_bytes FROM nodes
                    WHERE parent=? AND kind='file' AND eligible=1 AND name>?
                    ORDER BY name LIMIT ?
                )""",
                    (node["id"], cursor, batch),
                )
                inserted = self.draft.assign(
                    pid,
                    """SELECT id FROM nodes WHERE parent=?
                       AND kind='file' AND eligible=1 AND name>? AND name<=?""",
                    (node["id"], cursor, row["last"]),
                    self.p,
                )
                require(
                    inserted == batch,
                    "MEMBERSHIP",
                    "Direct file range changed during planning",
                )
                amount += row["bytes"]
                text += row["text"]
                cursor = row["last"]
                remaining -= batch
                take -= batch
            self.finish_split(pid, amount, text)

    def direct(self, node, *, root):
        s = self.s
        policy = self.policy
        byte_sum = "ap2_sum" if node["wide"] else "SUM"
        row = s.one(
            f"SELECT COALESCE({byte_sum}(total_cost),0) cost, COALESCE({byte_sum}(size),0) bytes, "
            f"COALESCE({byte_sum}(text_bytes),0) text, COUNT(*) count, MIN(id) first_id, MAX(id) last_id "
            "FROM nodes WHERE parent=? AND kind='file' AND eligible=1",
            (node["id"],),
        )
        if not row["count"]:
            return
        anchor = s.path(node["id"])
        # A source root is a directory too: keep its direct files together up to
        # the same whole-directory threshold used for a selected child subtree.
        # Child-directory packages remain separate; the target guides splitting,
        # whereas maximum/keep_whole is the cohesion boundary.
        split_limit = policy.target if policy.target_slack is None else policy.preferred_limit()
        together_limit = policy.whole_limit() if root else split_limit
        if quantities.decode(row["cost"]) + PACKAGE_OVERHEAD <= together_limit:
            if row["count"] > self.file_limit:
                self.split_by_count(node, anchor, row["count"])
                return
            pid = self.new_package(
                node["snapshot_id"],
                "data",
                anchor,
                "DIRECT_FILES_TOGETHER",
                codec_for(policy, row["bytes"], row["text"]),
            )
            self.draft.assign(
                pid,
                "SELECT id FROM nodes WHERE parent=? AND kind='file' AND eligible=1",
                (node["id"],),
                self.p,
                counted=(row["count"], row["first_id"], row["last_id"]),
            )
            return
        # Only files immediately in THIS directory may be split by classification.
        classes = [
            r[0]
            for r in s.db.execute(
                "SELECT DISTINCT class FROM nodes WHERE parent=? AND kind='file' AND eligible=1 ORDER BY class",
                (node["id"],),
            )
        ]
        for cls in classes:
            pid = None
            cost = PACKAGE_OVERHEAD
            amount = 0
            member_count = 0
            text = 0
            for r in s.db.execute(
                "SELECT id,size,total_cost,text_bytes FROM nodes WHERE parent=? AND kind='file' AND eligible=1 AND class=? ORDER BY name",
                (node["id"], cls),
            ):
                self.p.check()
                if (
                    pid is None
                    or member_count >= self.file_limit
                    or (cost + r["total_cost"] > split_limit and cost > PACKAGE_OVERHEAD)
                ):
                    if pid:
                        self.finish_split(pid, amount, text)
                    pid = self.new_package(
                        node["snapshot_id"], "data", anchor, "LOOSE_FILES_SPLIT_LOCALLY", "none"
                    )
                    cost = PACKAGE_OVERHEAD
                    member_count = 0
                    amount = text = 0
                self.add_node(pid, r["id"])
                member_count += 1
                cost += r["total_cost"]
                amount += r["size"]
                text += r["text_bytes"]
            if pid:
                self.finish_split(pid, amount, text)

    def source(self, snapshot):
        policy = self.policy
        s = self.s
        root = s.one(
            "SELECT * FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL", (snapshot,)
        )
        require(root is not None, "SCAN_ROOT", "Inventory root is missing")
        # Only retain directory IDs and depths while descending wide groups.
        todo = [(root["id"], 0, isinstance(root["total_cost"], bytes))]
        visited = 0
        intact = policy.whole_limit()
        while todo:
            node_id, depth, wide = todo.pop()
            node = {"id": node_id, "snapshot_id": snapshot, "wide": wide}
            visited += 1
            self.p.check()
            self.direct(node, root=depth == 0)
            for child in s.db.execute(
                "SELECT * FROM observed_nodes WHERE parent=? AND kind='directory' AND eligible=1 ORDER BY name",
                (node["id"],),
            ):
                child = dict(child)
                if not child["total_files"]:
                    continue
                if (
                    depth + 1 < policy.group_depth
                    or quantities.decode(child["total_cost"]) + PACKAGE_OVERHEAD > intact
                    or child["total_files"] > self.file_limit
                ):
                    todo.append((child["id"], depth + 1, isinstance(child["total_cost"], bytes)))
                    continue
                codec = codec_for(policy, child["total_bytes"], child["text_bytes"])
                pid = self.new_package(
                    snapshot, "data", s.path(child["id"]), "WHOLE_DIRECTORY", codec
                )
                self.add_subtree(pid, child["id"])
            self.p.update(visited, s.path(node["id"]))
        packing.consolidate(s, self.id, snapshot, policy, self.p, PACKAGE_OVERHEAD)
        # Store directory objects once, independent of payload groups. Large directory
        # catalogues also respect the package limit; no recursive payload inclusion.
        pid = None
        member_count = 0
        cost = PACKAGE_OVERHEAD
        for d in s.db.execute(
            "SELECT id FROM observed_nodes WHERE snapshot_id=? AND kind='directory' AND eligible=1 ORDER BY id",
            (snapshot,),
        ):
            from .inventory import tar_cost

            entry_cost = tar_cost(0, len(s.path(d["id"]).encode()) + 80)
            if (
                pid is None
                or member_count >= recovery.MAX_MEMBERS
                or cost + entry_cost > policy.maximum
            ):
                pid = self.new_package(snapshot, "directories", "", "DIRECTORY_METADATA", "none")
                cost = PACKAGE_OVERHEAD
                member_count = 0
            self.add_node(pid, d["id"])
            member_count += 1
            cost += entry_cost

    def _fit_containers(self):
        """Split a new automatic proposal only, before ownership pages are packed."""
        prefixes = {
            r["snapshot_id"]: r["namespace"] + "/"
            for r in self.s.db.execute(
                "SELECT snapshot_id,namespace FROM plan_sources WHERE plan_id=?", (self.id,)
            )
        }
        # New package IDs increase monotonically. Only visit the original
        # groups, even when new IDs appear in a later page of the same query.
        original = self.seq
        limit = self.policy.preferred_limit()
        for group in _package_pages(self.s, self.id):
            if group["kind"] != "data" or int(group["id"][1:]) > original:
                continue
            pid = group["id"]
            codec = group["codec"]
            prefix = prefixes[group["snapshot_id"]]
            base, ceiling = capacity.container_limits(codec)
            header, budget = base, PACKAGE_OVERHEAD
            boundaries = []
            with membership.container_rows(self.s, self.id, pid) as rows:
                for row in rows:
                    self.p.check()
                    name = prefix + self.s.observed_path(row)
                    entry, cost = capacity.container_entry(codec, name, row["size"])
                    # An indivisible file still goes through final validation.
                    # Stop before the overflowing file, never split its bytes.
                    if budget > PACKAGE_OVERHEAD and (
                        header + entry > ceiling or budget + cost > limit
                    ):
                        reason = (
                            "CONTAINER_HEADER_LIMIT"
                            if header + entry > ceiling
                            else "CONTAINER_SIZE_LIMIT"
                        )
                        boundaries.append((row["id"], reason))
                        header, budget = base, PACKAGE_OVERHEAD
                    header += entry
                    budget += cost
            if not boundaries:
                continue
            self.s.db.execute(
                "UPDATE packages SET reason=? WHERE plan_id=? AND id=?",
                (boundaries[0][1], self.id, pid),
            )
            # Both container formats cap the initial group at 65,536 files.
            # Allocate in order but detach from the tail so each range moves once.
            targets = []
            for boundary, reason in boundaries:
                self.p.check()
                new = self.new_package(group["snapshot_id"], "data", group["anchor"], reason, codec)
                targets.append((new, boundary))
            for target, boundary in reversed(targets):
                self.p.check()
                membership.split(self.s, self.id, pid, target, boundary)

    def finish(self, provenance=None, *, commit=True):
        if self.policy.codec in recovery.CONTAINER_METHODS:
            self._fit_containers()
        return finalize(self.s, self.id, self.policy, self.p, provenance, commit=commit)


def _package_pages(store, plan_id):
    # Close each query before updating or deleting any of its rows.
    after = ""
    while True:
        page = store.rows(
            """SELECT p.*,r.owner_id AS shared_owner FROM packages p
            LEFT JOIN shared_packages r ON r.plan_id=p.plan_id AND r.package_id=p.id
            WHERE p.plan_id=? AND p.id>? ORDER BY p.id LIMIT 256""",
            (plan_id, after),
        )
        if not page:
            return
        yield from page
        after = page[-1]["id"]


def _hash_package(h, package, logical_id):
    h.update(
        canonical(
            [
                package["id"],
                logical_id,
                package["codec"],
                package["level"],
                package["anchor"],
                package["reason"],
            ]
        )
    )


def check_legacy_header(dialect, name, size, mtime_ns):
    """Ask the same library used by the writer to encode the actual namespaced header."""
    require(type(mtime_ns) is int, "MTIME_UNKNOWN", "The TAR header requires a recorded time")
    info = tarfile.TarInfo(name)
    info.mtime = mtime_ns // 1_000_000_000
    info.size = size
    try:
        info.tobuf(
            format=tarfile.USTAR_FORMAT if dialect == "ustar" else tarfile.GNU_FORMAT,
            encoding="utf-8",
            errors="strict",
        )
    except (ValueError, OverflowError) as exc:
        require(
            False,
            "TAR_LIMIT",
            "This name, size or timestamp cannot be stored in " + dialect.upper() + ". Choose PAX.",
            path=name,
            reason=str(exc),
        )


def _measure_group(
    store, plan_id, package, progress, checked_members=None, *, tar_format="pax", collect=False
):
    """Stream exactly one group. Also used before replacing inherited membership."""
    from .inventory import node_digest, tar_cost

    source = store.one(
        "SELECT namespace FROM plan_sources WHERE plan_id=? AND snapshot_id=?",
        (plan_id, package["snapshot_id"]),
    )
    require(source is not None, "MEMBERSHIP", "Package source is not part of this plan")
    prefix_size = len(source["namespace"].encode("utf-8"))
    # JSON control escapes need at most six bytes per character. Both
    # spellings are stored. Ordinary fields and framing fit in 512 bytes.
    # This is a fast path only. Longer names get an actual encoding check.
    short_name = ((recovery.MAX_LINE - 512) // 6 - len(source["namespace"]) - 1) // 2
    ph = hashlib.sha256(package["snapshot_id"].encode())
    budget = PACKAGE_OVERHEAD
    codec = package["codec"]
    container = codec in recovery.CONTAINER_METHODS
    if container:
        central, header_limit = capacity.container_limits(codec)
        member_limit = recovery.payload_member_limit(codec)
    size = files = dirs = 0
    groups = {}
    frames = store.replay_frames
    data = package["kind"] == "data"
    if not data or (frames is not None and frames.snapshot != package["snapshot_id"]):
        frames = None
    # The ID-only stream requires a sealed cache for its entire lifetime.
    if frames is not None:
        frames.check_budget()
    warm = frames is not None and frames.ready
    read = membership.replay_ids if warm else membership.ordered
    with read(store, plan_id, package["id"]) as member_rows:
        for r in member_rows:
            progress.check()
            if warm:
                # Only eligible files from this exact observation entered the
                # sealed cache. Read the current ordered assignments every time.
                node_id = r
                entry = frames.get(node_id)
                require(entry is not None, "MEMBERSHIP", "Foreign/excluded member in package")
                path, frame, length, cost, mtime, band = entry
            else:
                node_id = r["id"]
                require(
                    (data and r["kind"] == "file")
                    or (package["kind"] == "directories" and r["kind"] == "directory"),
                    "PACKAGE_KIND",
                    "Mixed payload/directory metadata membership",
                )
                require(
                    r["eligible"] == 1 and r["snapshot_id"] == package["snapshot_id"],
                    "MEMBERSHIP",
                    "Foreign/excluded member in package",
                )
                path = store.observed_path(r)
                frame = canonical([path, node_digest(r).hex()])
                length, cost, mtime = r["size"], r["total_cost"], r["mtime_ns"]
                band = None
                if data and (collect or (frames is not None and frames.files is not None)):
                    band = composition.population_key(length, r["class"], r["extension"], r["name"])
                    if frames is not None:
                        frames.remember(node_id, (path, frame, length, cost, mtime, band))
            # Up to four UTF-8 bytes per code point. Account for the final
            # namespaced path even if the source-relative name itself fits.
            if prefix_size + 1 + 4 * len(path) > recovery.MAX_MEMBER_PATH_BYTES:
                total = prefix_size + (1 + len(path.encode("utf-8")) if path else 0)
                require(
                    total <= recovery.MAX_MEMBER_PATH_BYTES,
                    "MEMBER_PATH_LIMIT",
                    "The recorded path including its source namespace exceeds the archive reader limit. "
                    "The inventory is retained. Select a shallower source or a different scope.",
                    node_id=node_id,
                    encoded_bytes=total,
                    maximum=recovery.MAX_MEMBER_PATH_BYTES,
                )
            if len(path) > short_name:
                node = (
                    store.one("SELECT * FROM observed_nodes WHERE id=?", (node_id,)) if warm else r
                )
                preservation.check_member_line(source["namespace"], path, node)
            if tar_format != "pax":
                check_legacy_header(tar_format, source["namespace"] + "/" + path, length, mtime)
            ph.update(frame)
            if collect and data:
                composition.include_key(groups, length, band)
            if container:
                entry, increment = capacity.container_entry(
                    codec, source["namespace"] + "/" + path, length
                )
                central += entry
                require(
                    data and files < member_limit and central <= header_limit,
                    "SEVEN_LIMIT" if codec in recovery.SEVEN_METHODS else "ZIP_LIMIT",
                    "The package exceeds the independent reader count or header limit. Split it or select PAX.",
                    package=package["id"],
                    header_bytes=central,
                    maximum_header_bytes=header_limit,
                    files=files + 1,
                    maximum_files=member_limit,
                )
                budget += increment
            else:
                budget += cost if data else tar_cost(0, len(path.encode()) + 80)
            size += length if data else 0
            files += int(data)
            dirs += int(not data)
            if checked_members is not None and (checked_members + files + dirs) % 1024 == 0:
                progress.update(checked_members + files + dirs, path)
    lid = ph.hexdigest()
    if groups:
        composition.remember(store, plan_id, package["id"], lid, groups)
    return lid, size, budget, files, dirs


def validate_plan(store, plan_id, progress):
    plan = store.need("plans", plan_id)
    policy = Policy(**json.loads(plan["policy"])).validate()
    result = finalize(store, plan_id, policy, progress, persist=False)
    require(
        result["fingerprint"] == plan["fingerprint"],
        "PLAN_CHANGED",
        "Saved plan decisions or membership do not match their fingerprint",
    )
    return plan, policy, result["counts"]


def finalize(
    store,
    plan_id,
    policy,
    progress,
    provenance=None,
    persist=True,
    *,
    commit=True,
    inherited_dirs=None,
):
    h = hashlib.sha256(canonical(policy.record()))
    sources = store.db.execute(
        "SELECT ps.*,s.fingerprint,s.counts FROM plan_sources ps JOIN snapshots s ON s.id=ps.snapshot_id WHERE plan_id=? ORDER BY ps.snapshot_id",
        (plan_id,),
    )
    expected_files = errors = excluded = 0
    expected_dirs = inherited_dirs or 0
    require(
        inherited_dirs is None or persist, "MEMBERSHIP", "Validation must read recorded members"
    )
    for source in sources:
        progress.check()
        counts = json.loads(source["counts"])
        expected_files += counts["eligible_files"] or 0
        if inherited_dirs is None:
            expected_dirs += store.db.execute(
                "SELECT COUNT(*) FROM observed_nodes WHERE snapshot_id=? AND kind='directory' AND eligible=1",
                (source["snapshot_id"],),
            ).fetchone()[0]
        errors += counts.get("errors", 0)
        excluded += counts.get("excluded", 0)
        h.update(canonical([source["snapshot_id"], source["fingerprint"], source["namespace"]]))
    progress.phase("Check coverage", expected_files + expected_dirs, "members")
    membership.validate_draft(store, plan_id, progress, inherited=not persist)
    if persist:
        membership.compact_draft(store, plan_id, progress)
    checked_members = 0
    count = logical = assigned_files = assigned_dirs = blocked = small = 0
    remaining_locks = set(policy.locked_packages)
    for package in _package_pages(store, plan_id):
        if not persist:
            capacity.require_readable_count(package["file_count"] + package["dir_count"])
        progress.check()
        shared = inherited_dirs is not None and package["shared_owner"] is not None
        if shared:
            # A recipe cannot change membership. Only copy-on-write groups
            # need their observations rehashed during a local edit.
            size, files, dirs, budget = (
                package[key]
                for key in ("logical_bytes", "file_count", "dir_count", "estimated_bytes")
            )
            lid = package["logical_id"]
            checked_members += files + dirs
        else:
            lid, size, budget, files, dirs = _measure_group(
                store,
                plan_id,
                package,
                progress,
                checked_members,
                tar_format=policy.headers(package),
                collect=persist and policy.cache_mix,
            )
            checked_members += files + dirs
        if not files and not dirs:
            require(persist and not shared, "PLAN_CHANGED", "Recorded package is empty")
            store.db.execute(
                "DELETE FROM packages WHERE plan_id=? AND id=?", (plan_id, package["id"])
            )
            continue
        capacity.require_readable_count(files + dirs)
        require(
            max(size, budget) <= quantities.SIGNED_MAX,
            "PACKAGE_LIMIT",
            "This group is too large for one package record. Split it into independent groups.",
            package=package["id"],
        )
        status = (
            "BLOCKED"
            if budget > policy.maximum
            else "METADATA"
            if package["kind"] == "directories"
            else "SMALL"
            if size < policy.preferred_minimum()
            else "READY"
        )
        blocked += status == "BLOCKED"
        small += status == "SMALL"
        logical += size
        assigned_files += files
        assigned_dirs += dirs
        count += 1
        if not persist or shared:
            require(
                (lid, size, budget, files, dirs, status)
                == tuple(
                    package[key]
                    for key in (
                        "logical_id",
                        "logical_bytes",
                        "estimated_bytes",
                        "file_count",
                        "dir_count",
                        "status",
                    )
                ),
                "PLAN_CHANGED",
                "Package summary differs from its recorded membership",
                package=package["id"],
            )
        if persist and not shared:
            store.db.execute(
                "UPDATE packages SET logical_id=?,logical_bytes=?,estimated_bytes=?,file_count=?,dir_count=?,status=? WHERE plan_id=? AND id=?",
                (lid, size, budget, files, dirs, status, plan_id, package["id"]),
            )
        if package["kind"] == "data":
            remaining_locks.discard(package["id"])
        _hash_package(h, package, lid)
    require(not remaining_locks, "POLICY_LOCKS", "Locked packages are missing from the plan")
    require(
        (assigned_files, assigned_dirs) == (expected_files, expected_dirs),
        "COVERAGE",
        "Package membership does not exactly cover eligible observations",
        expected=[expected_files, expected_dirs],
        assigned=[assigned_files, assigned_dirs],
    )
    progress.update(checked_members)
    counts = {
        "packages": count,
        "logical_bytes": logical,
        "files": assigned_files,
        "directories": assigned_dirs,
        "excluded_observations": excluded,
        "source_errors": errors,
        "blocked_packages": blocked,
        "small_packages": small,
        "exact_once": True,
    }
    state = "BLOCKED" if errors or blocked else "REVIEW" if excluded else "READY"
    if persist:
        store.db.execute(
            "UPDATE plans SET fingerprint=?,state=?,counts=?,provenance=? WHERE id=?",
            (
                h.hexdigest(),
                state,
                canonical(counts).decode(),
                canonical(provenance or {}).decode(),
                plan_id,
            ),
        )
    if persist and commit:
        progress.check_space()
        store.commit()
    return {
        **store.need("plans", plan_id),
        "fingerprint": h.hexdigest(),
        "state": state,
        "policy": policy.record(),
        "counts": counts,
        "provenance": provenance or {},
    }


def resolve_policy(policy, *, fresh=False, inventory=None):
    require(
        policy is None
        or isinstance(policy, dict)
        and set(policy) <= set(Policy.__dataclass_fields__) - {"locked_packages"},
        "POLICY_OPTIONS",
        "Unknown planning option",
    )
    values = dict(policy or {})
    values["codec"], values["level"] = compression.recipe(
        values.get("codec", Policy.codec), values.get("level")
    )
    if inventory is not None:
        store, snapshots = inventory
        values = size_for_inventory(store, snapshots, new_sizes(values))
    elif fresh:
        values = package_sizes(new_sizes(values))
    return Policy(**values).validate()


def create_plan(store, snapshots, progress, label="Archive plan", policy=None, *, commit=True):
    policy = resolve_policy(policy, inventory=(store, snapshots))
    try:
        planner = Planner(store, policy, progress, label, snapshots)
        progress.phase("Plan directories", None, "directories")
        for snapshot in snapshots:
            planner.source(snapshot)
        return planner.finish(commit=commit)
    except BaseException:
        store.db.rollback()
        raise


def _clone_plan(store, source_id, parent_id, progress):
    """Share immutable membership, resolving each reference directly to its owner."""
    new = uid("plan")
    original = store.need("plans", source_id)
    require(
        original["state"] in ("READY", "REVIEW", "BLOCKED"),
        "PLAN_CHANGED",
        "Cannot edit an incomplete plan",
    )
    # Check the frozen descriptor list without reading any file or member rows.
    # Execution separately replays every observed member and verifies all costs.
    h = hashlib.sha256(canonical(json.loads(original["policy"])))
    for row in store.db.execute(
        """SELECT ps.snapshot_id,s.fingerprint,ps.namespace FROM plan_sources ps
       JOIN snapshots s ON s.id=ps.snapshot_id WHERE ps.plan_id=? ORDER BY ps.snapshot_id""",
        (source_id,),
    ):
        h.update(canonical(list(row)))
    totals = dict.fromkeys(("files", "directories", "packages", "logical_bytes"), 0)
    for package in _package_pages(store, source_id):
        progress.check()
        files, dirs = package["file_count"], package["dir_count"]
        require(
            (
                (package["kind"] == "data" and files > 0 and dirs == 0)
                or (package["kind"] == "directories" and dirs > 0 and files == 0)
            )
            and 0 <= package["logical_bytes"] <= package["estimated_bytes"],
            "PLAN_CHANGED",
            "Invalid inherited package summary",
        )
        totals["files"] += files
        totals["directories"] += dirs
        totals["packages"] += 1
        totals["logical_bytes"] += package["logical_bytes"]
        _hash_package(h, package, package["logical_id"])
    recorded = json.loads(original["counts"])
    require(
        h.hexdigest() == original["fingerprint"]
        and all(recorded.get(key) == value for key, value in totals.items()),
        "PLAN_CHANGED",
        "Parent decisions changed before revision",
    )
    store.db.execute(
        "INSERT INTO plans SELECT ?,label,?,policy,?,?,?,counts,provenance FROM plans WHERE id=?",
        (new, now(), "", parent_id, "DRAFT", source_id),
    )
    store.db.execute(
        "INSERT INTO plan_sources SELECT ?,snapshot_id,namespace FROM plan_sources WHERE plan_id=?",
        (new, source_id),
    )
    store.db.execute(
        "INSERT INTO packages SELECT ?,id,logical_id,snapshot_id,kind,anchor,reason,codec,level,logical_bytes,estimated_bytes,file_count,dir_count,status FROM packages WHERE plan_id=?",
        (new, source_id),
    )
    store.db.execute(
        """INSERT INTO shared_packages SELECT ?,p.id,COALESCE(r.owner_id,p.plan_id)
        FROM packages p LEFT JOIN shared_packages r ON r.plan_id=p.plan_id AND r.package_id=p.id
        WHERE p.plan_id=?""",
        (new, source_id),
    )
    return new


def _detach(store, plan_id, pid, progress):
    """Materialise only an edited group, inside the revision transaction."""
    owner = store.one(
        "SELECT owner_id FROM shared_packages WHERE plan_id=? AND package_id=?", (plan_id, pid)
    )
    if owner is None:
        return
    package = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, pid))
    # A changed group gets a new digest. Check its old digest first so an edit
    # cannot bless a same-count substitution in the parent.
    require(
        _measure_group(store, plan_id, package, progress)
        == tuple(
            package[k]
            for k in ("logical_id", "logical_bytes", "estimated_bytes", "file_count", "dir_count")
        ),
        "PLAN_CHANGED",
        "Membership changed before revision",
        package=pid,
    )
    copied = membership.detach(store, plan_id, pid, owner["owner_id"], progress)
    require(
        copied == package["file_count"] + package["dir_count"],
        "PLAN_CHANGED",
        "Inherited membership is incomplete",
        package=pid,
    )
    store.db.execute("DELETE FROM shared_packages WHERE plan_id=? AND package_id=?", (plan_id, pid))


def _encoding_edits(store, plan_id, batch, overrides, policy):
    """Yield each payload once, including off-page selections, without expanding membership."""
    locked = set(policy.locked_packages)
    if overrides is None:
        overrides = {}
    require(isinstance(overrides, dict), "EDIT_CODEC", "Package overrides must be an object")

    def package(pid):
        require(isinstance(pid, str) and pid, "PACKAGE", "Invalid package ID")
        group_edits.editable(locked, [pid])
        row = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, pid))
        require(row is not None, "PACKAGE", "Unknown package", package=pid)
        require(row["kind"] == "data", "DIRECTORY_CODEC", "Directory metadata stays uncompressed")
        return row

    if batch is not None:
        require(
            isinstance(batch, dict) and "packages" in batch, "EDIT_CODEC", "Choose packages or all"
        )
        scope = batch["packages"]
        setting = {k: v for k, v in batch.items() if k != "packages"}
        if scope == "all":
            rows = (
                r
                for r in _package_pages(store, plan_id)
                if r["kind"] == "data" and r["id"] not in locked
            )
        else:
            require(
                isinstance(scope, list)
                and scope
                and all(isinstance(pid, str) and pid for pid in scope)
                and len(set(scope)) == len(scope),
                "PACKAGE",
                "Choose distinct payload packages",
            )
            rows = (package(pid) for pid in scope)
        matched = False
        for row in rows:
            matched = True
            if row["id"] not in overrides:
                yield row, *compression.replacement(row, setting)
        require(
            matched,
            "PACKAGE_LOCKED" if locked else "PACKAGE",
            "Plan contains no unlocked payload packages",
        )
    for pid, setting in overrides.items():
        row = package(pid)
        yield row, *compression.replacement(row, setting)


def _encoding_review(store, plan_id, batch, overrides, movement, policy, merge, recipes):
    # Bounded by the number of methods and levels, even for an all-plan edit.
    counts = {}
    changed = total = files = 0
    merging = {pid for pid in merge if isinstance(pid, str)} if isinstance(merge, list) else set()
    for row, codec, level in _encoding_edits(store, plan_id, batch, overrides, policy):
        if row["id"] in merging:
            recipes[row["id"]] = (codec, level)
        total += 1
        files += row["file_count"]
        changed += (row["codec"], row["level"]) != (codec, level)
        if movement and movement["target"] == row["id"]:
            movement.update(codec=codec, level=level)
        counts[codec, level] = counts.get((codec, level), 0) + 1
    return {
        "packages": total,
        "files": files,
        "changed": changed,
        **(
            {"locked_skipped": len(policy.locked_packages)}
            if policy.locked_packages and batch and batch.get("packages") == "all"
            else {}
        ),
        "recipes": [
            {"codec": codec, "level": level, "packages": n}
            for (codec, level), n in sorted(counts.items())
        ],
    }


def _move_request(store, plan_id, move, policy, progress):
    """Review recorded roots and their summaries without enumerating descendants."""
    require(
        isinstance(move, dict) and set(move) <= {"node_ids", "target", "keep_node_ids"},
        "MOVE",
        "Choose recorded files or folders and a destination",
    )
    ids = move.get("node_ids")
    require(
        isinstance(ids, list)
        and ids
        and all(type(i) is int and 0 < i < 2**63 for i in ids)
        and len(ids) == len(set(ids)),
        "MOVE",
        "Choose distinct recorded node IDs",
    )
    rows = []
    for ident in ids:
        progress.check()
        row = membership.member(store, plan_id, ident)
        require(
            row and row["eligible"] and row["kind"] in ("file", "directory"),
            "MOVE",
            "Selection is outside this plan",
        )
        require(
            row["kind"] == "file" or row["total_files"] > 0,
            "MOVE_EMPTY",
            "This folder has no payload files. Empty folders stay in directory metadata.",
        )
        rows.append(row)
    snapshot = rows[0]["snapshot_id"]
    require(
        all(r["snapshot_id"] == snapshot for r in rows), "MOVE_SCOPE", "Do not mix source snapshots"
    )
    folders = {r["id"] for r in rows if r["kind"] == "directory"}
    if folders and len(rows) > 1:
        group_edits.check_disjoint(store, rows, folders, progress)
    target = move.get("target")
    size = sum(quantities.decode(r["total_bytes"]) for r in rows)
    count = sum(r["total_files"] for r in rows)
    text = sum(quantities.decode(r["text_bytes"]) for r in rows)
    kept = None
    if "keep_node_ids" in move:
        kept, retained_text = group_edits.move_exceptions(
            store, plan_id, rows, move["keep_node_ids"], progress
        )
        count -= kept["files"]
        size -= kept["logical_bytes"]
        text -= retained_text
        require(count > 0, "MOVE_EMPTY", "Choose at least one file to move")
        require(0 <= text <= size, "PLAN_CHANGED", "Invalid retained folder totals")
    if target is not None:
        require(
            isinstance(target, str) and target,
            "MOVE_SCOPE",
            "Choose an existing package or null for a new package",
        )
        dest = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, target))
        require(
            dest and dest["snapshot_id"] == snapshot and dest["kind"] == "data",
            "MOVE_SCOPE",
            "Target must be a payload package from the same scan",
        )
        codec, level = dest["codec"], dest["level"]
    else:
        codec, level = compression.recipe(
            codec_for(policy, size, text),
            policy.level,
        )
    locked = set(policy.locked_packages)
    group_edits.editable(locked, [target])
    group_edits.editable(locked, (r["package_id"] for r in rows if r["kind"] == "file"))
    summary = {
        "snapshot_id": snapshot,
        "directories": len(folders),
        **({"kept": kept} if kept else {}),
        "files": count,
        "logical_bytes": size,
        "target": target,
        "codec": codec,
        "level": level,
        "examples": [store.observed_path(r) for r in rows[:5]],
    }
    return rows, summary


def _next_package(store, plan_id):
    last = store.one(
        "SELECT max(cast(substr(id,2) AS INTEGER)) seq FROM packages WHERE plan_id=?", (plan_id,)
    )
    return f"P{last['seq'] + 1:06d}"


def _move_members(store, plan_id, move, policy, progress):
    rows, summary = _move_request(store, plan_id, move, policy, progress)
    target = summary["target"]
    if target is None:
        target = _next_package(store, plan_id)
        store.db.execute(
            "INSERT INTO packages VALUES (?,?,?,?,?,'','MANUAL_MOVE',?,?,0,0,0,0,'DRAFT')",
            (
                plan_id,
                target,
                "",
                summary["snapshot_id"],
                "data",
                summary["codec"],
                summary["level"],
            ),
        )
    _detach(store, plan_id, target, progress)
    files = [r for r in rows if r["kind"] == "file"]
    if files:
        for pid in sorted({r["package_id"] for r in files}):
            _detach(store, plan_id, pid, progress)
        membership.move(store, plan_id, target, [r["id"] for r in files], progress)
    locked = set(policy.locked_packages)
    for folder in rows:
        if folder["kind"] != "directory":
            continue
        seen = 0
        expected = folder.get("moving_files", folder["total_files"])
        for ids in membership.folder_batches(
            store, folder["id"], progress, keep=folder.get("keep")
        ):
            for pid in membership.intersecting(store, plan_id, ids):
                group_edits.editable(locked, [pid])
                _detach(store, plan_id, pid, progress)
            membership.move(store, plan_id, target, ids, progress)
            seen += len(ids)
            require(seen <= expected, "PLAN_CHANGED", "Folder contains unexpected entries")
        require(
            seen == expected,
            "PLAN_CHANGED",
            "Folder membership differs from its recorded count",
        )
    membership.coalesce(store, plan_id, target, progress)
    store.db.execute(
        "UPDATE packages SET reason='MANUAL_MOVE' WHERE plan_id=? AND id=?", (plan_id, target)
    )
    return {**summary, "target": target}


def apply_revision(store, action, args, progress, *, commit=True):
    """One execution path for reviewed edits and replay on the active catalogue."""
    if action == "revert":
        return revert_plan(store, args["plan_id"], args["target_plan_id"], progress, commit=commit)
    require(action == "revise", "ARGUMENTS", "Unknown revision action")
    return revise_plan(
        store,
        args["plan_id"],
        progress,
        codec_changes=args.get("codec_changes"),
        batch=args.get("compression"),
        merge=args.get("merge"),
        split=args.get("split"),
        lock=args.get("lock"),
        move=args.get("move"),
        commit=commit,
    )


def revise_plan(
    store,
    plan_id,
    progress,
    codec_changes=None,
    merge=None,
    move=None,
    batch=None,
    split=None,
    lock=None,
    *,
    commit=True,
):
    """Create a new immutable revision. Never mutate a saved plan used by a build."""
    old = store.need("plans", plan_id)
    policy = Policy(**json.loads(old["policy"])).validate()
    group_edits.check_shape(
        {
            k
            for k, v in (
                ("lock", lock),
                ("split", split),
                ("merge", merge),
                ("move", move),
                ("compression", batch),
                ("codec_changes", codec_changes),
            )
            if v is not None
        }
    )
    try:
        new = _clone_plan(store, plan_id, plan_id, progress)
        if lock is not None:
            policy, _ = group_edits.change_locks(store, new, policy, lock)
            store.db.execute(
                "UPDATE plans SET policy=? WHERE id=?", (canonical(policy.record()).decode(), new)
            )
        for row, codec, level in _encoding_edits(store, new, batch, codec_changes, policy):
            progress.check()
            pid = row["id"]
            if codec != row["codec"] and (
                codec in recovery.CONTAINER_METHODS or row["codec"] in recovery.CONTAINER_METHODS
            ):
                # Reprice the changed container against its original immutable
                # member stream. No copying or rewriting of inherited ranges.
                changed = {**dict(row), "codec": codec}
                lid, size, budget, files, dirs = _measure_group(
                    store, new, changed, progress, tar_format=policy.headers(changed)
                )
                require(
                    (lid, size, files, dirs)
                    == tuple(
                        row[k] for k in ("logical_id", "logical_bytes", "file_count", "dir_count")
                    ),
                    "PLAN_CHANGED",
                    "Membership changed before container edit",
                )
                store.db.execute(
                    "UPDATE packages SET estimated_bytes=? WHERE plan_id=? AND id=?",
                    (budget, new, pid),
                )
            # Encoding changes do not change why files were grouped together.
            store.db.execute(
                "UPDATE packages SET codec=?,level=? WHERE plan_id=? AND id=?",
                (codec, level, new, pid),
            )
        if merge is not None:
            summary = group_edits.merge_summary(store, new, policy, merge)
            target = summary["target"]
            for pid in merge:
                _detach(store, new, pid, progress)
            for pid in merge[1:]:
                membership.transfer(store, new, pid, target)
                store.db.execute("DELETE FROM packages WHERE plan_id=? AND id=?", (new, pid))
            membership.coalesce(store, new, target, progress)
            store.db.execute(
                "UPDATE packages SET reason='MANUAL_MERGE',anchor='' WHERE plan_id=? AND id=?",
                (new, target),
            )
        if split is not None:
            summary, boundary = group_edits.split_point(store, new, policy, split)
            source = summary["package_id"]
            _detach(store, new, source, progress)
            target = _next_package(store, new)
            store.db.execute(
                """INSERT INTO packages SELECT plan_id,?,'',snapshot_id,kind,anchor,'MANUAL_SPLIT',
                codec,level,0,0,0,0,'DRAFT' FROM packages WHERE plan_id=? AND id=?""",
                (target, new, source),
            )
            membership.split(store, new, source, target, boundary)
            store.db.execute(
                "UPDATE packages SET reason='MANUAL_SPLIT' WHERE plan_id=? AND id=?", (new, source)
            )
        moved = _move_members(store, new, move, policy, progress) if move is not None else None
        return finalize(
            store,
            new,
            policy,
            progress,
            {
                "revision_of": plan_id,
                "manual_edit": True,
                **({"movement": moved} if moved else {}),
                **({"lock": lock} if lock else {}),
                **({"split": dict(split, target=target)} if split else {}),
                **({"merge": merge} if merge else {}),
                "codec_changes": codec_changes or {},
                **({"compression": batch} if batch is not None else {}),
            },
            inherited_dirs=json.loads(old["counts"])["directories"],
            commit=commit,
        )
    except BaseException:
        store.db.rollback()
        raise


def revert_plan(store, plan_id, target_plan_id, progress, *, commit=True):
    """Create a new child of the current plan containing a prior plan's decisions."""
    store.need("plans", plan_id)
    target = store.need("plans", target_plan_id)

    _check_revert_scope(store, plan_id, target_plan_id)
    try:
        new = _clone_plan(store, target_plan_id, plan_id, progress)
        return finalize(
            store,
            new,
            Policy(**json.loads(target["policy"])),
            progress,
            {
                "revision_of": plan_id,
                "reverted_to": target_plan_id,
                "manual_edit": True,
            },
            inherited_dirs=json.loads(target["counts"])["directories"],
            commit=commit,
        )
    except BaseException:
        store.db.rollback()
        raise


def _allocation_size(package):
    if "allocation_bytes" in package:
        value = package["allocation_bytes"]
    elif "actual_bytes" in package:
        value = package["actual_bytes"]
    else:
        value = package["estimated_bytes"]
    require(type(value) is int and value >= 0, "CAPACITY", "Invalid package byte count")
    return value


def allocate(
    packages,
    media,
    set_allowance_bytes=0,
    *,
    recovery_kit_bytes=0,
    set_largest_file_bytes=0,
    paged_kit=None,
    dependencies=None,
    metadata_package_ids=(),
    progress=None,
):
    """Place complete payload groups, sharing metadata within each medium.

    Logical packages remain unchanged. Metadata can have several physical
    placements, each charged at its measured or estimated stored-object size.
    A group is added atomically only when all of its objects and kit fit.
    """
    from .ltfs_publication import MAX_METADATA, MAX_OBJECTS, metadata_budget

    require(
        media and len({m["id"] for m in media}) == len(media),
        "MEDIA",
        "Choose distinct destination labels",
    )
    require(
        type(set_allowance_bytes) is int and set_allowance_bytes >= 0,
        "CAPACITY",
        "Invalid archive-set allowance",
    )
    require(
        all(
            type(value) is int and value >= 0
            for value in (recovery_kit_bytes, set_largest_file_bytes)
        ),
        "CAPACITY",
        "Invalid recovery-kit byte counts",
    )
    by_id = {package["id"]: package for package in packages}
    require(len(by_id) == len(packages), "PACKAGES", "Package IDs must be unique")
    dependencies = {} if dependencies is None else dependencies
    metadata_ids = set(metadata_package_ids)
    require(
        isinstance(dependencies, dict) and metadata_ids <= by_id.keys(),
        "METADATA_DEPENDENCIES",
        "Unknown metadata package",
    )
    for ident, required in dependencies.items():
        require(
            ident in by_id
            and ident not in metadata_ids
            and isinstance(required, (list, tuple))
            and len(required) == len(set(required))
            and set(required) <= metadata_ids,
            "METADATA_DEPENDENCIES",
            "Dependencies must name distinct directory-metadata packages",
        )
    sizes = {ident: _allocation_size(package) for ident, package in by_id.items()}
    object_counts = {
        ident: package.get("stored_object_count", 3) for ident, package in by_id.items()
    }
    require(
        all(type(count) is int and count > 0 for count in object_counts.values()),
        "CAPACITY",
        "Invalid stored-object count",
    )
    largest_files = {
        ident: package.get("largest_file_bytes", sizes[ident]) for ident, package in by_id.items()
    }
    require(
        all(type(size) is int and size >= 0 for size in largest_files.values()),
        "CAPACITY",
        "Invalid maximum object size",
    )
    bins = []
    for m in media:
        kind = m.get("kind", "disk")
        require(kind in ("disk", "ltfs"), "MEDIA_KIND", "Media kind must be disk or ltfs")
        cap = m.get("capacity")
        reserve = m.get("reserve", 0)
        occupied = m.get("occupied", 0)
        maxfile = m.get("max_file")
        if maxfile is None:
            maxfile = cap
        require(
            all(type(v) is int and v >= 0 for v in (cap, reserve, occupied, maxfile))
            and cap > 0
            and reserve + occupied <= cap,
            "CAPACITY",
            "Invalid destination capacity/reserve/occupancy",
        )
        bins.append(
            {
                **m,
                "kind": kind,
                "max_file": maxfile,
                "usable": cap - reserve - occupied,
                "used": 0,
                "package_bytes": 0,
                "recovery_kit_bytes": 0,
                "set_allowance_bytes": 0,
                "protocol_metadata_bytes": 0,
                "packages": [],
            }
        )
    placed = set()
    selections = [set() for _ in bins]

    # Only count new objects on this medium. A failed placement must not
    # charge the next group or consume shared directory metadata twice.
    retained_counts = [0] * len(bins)
    kit_rows = [replica_kit.Rows() for _ in bins]

    def place(group):
        for i, (medium, selected) in enumerate(zip(bins, selections)):
            if progress is not None:
                progress.check()
            additions = group - selected
            additional = sum(sizes[ident] for ident in additions)
            kit_bytes, kit_largest = recovery_kit_bytes, set_largest_file_bytes
            rows = kit_rows[i]
            if paged_kit:
                frames = paged_kit["frames"].get(medium["kind"])
                if frames is None:
                    continue
                for ident in additions:
                    if rows is None or "kit_row" not in by_id[ident]:
                        # Unbuilt packages retain the conservative set estimate.
                        rows = None
                        break
                    rows = rows.add(by_id[ident]["kit_row"])
                if rows is not None:
                    scope = (
                        "COMPLETE_PLAN"
                        if rows.count == paged_kit["planned_packages"]
                        else "PARTIAL_PLAN"
                    )
                    costs = rows.footprint(frames[scope])
                    kit_bytes = costs["recovery_kit_bytes"]
                    kit_largest = costs["largest_file_bytes"]
            required = additional + kit_bytes - medium["recovery_kit_bytes"]
            if not selected:
                required += set_allowance_bytes
            protocol = 0
            if medium["kind"] == "ltfs":
                next_count = retained_counts[i] + sum(object_counts[ident] for ident in additions)
                if next_count + 7 > MAX_OBJECTS:
                    continue
                protocol = metadata_budget(next_count + 7)
                required += protocol - medium["protocol_metadata_bytes"]
            largest = max([kit_largest] + [largest_files[ident] for ident in additions])
            if medium["kind"] == "ltfs":
                largest = max(largest, MAX_METADATA)
            if largest > medium["max_file"] or medium["used"] + required > medium["usable"]:
                continue
            if not selected:
                medium["set_allowance_bytes"] = set_allowance_bytes
            medium["recovery_kit_bytes"] = kit_bytes
            kit_rows[i] = rows
            if medium["kind"] == "ltfs":
                retained_counts[i] = next_count
            selected.update(additions)
            placed.update(additions)
            medium["used"] += required
            medium["package_bytes"] += additional
            medium["protocol_metadata_bytes"] = protocol
            return True
        return False

    groups = {
        ident: {ident, *dependencies.get(ident, ())} for ident in by_id if ident not in metadata_ids
    }
    for ident in sorted(
        groups, key=lambda ident: (-sum(sizes[item] for item in groups[ident]), ident)
    ):
        place(groups[ident])
    # Empty-directory-only sources, and metadata not covered by a successful
    # payload placement, still receive an explicit independent placement.
    for ident in sorted(metadata_ids - placed, key=lambda ident: (-sizes[ident], ident)):
        place({ident})
    copy_counts = {
        ident: sum(ident in selected for selected in selections) for ident in metadata_ids
    }
    seen_metadata = set()
    for medium, selected in zip(bins, selections):
        directory_ids = selected & metadata_ids
        medium["packages"] = sorted(selected)
        medium["payload_package_ids"] = sorted(selected - metadata_ids)
        medium["directory_metadata_package_ids"] = sorted(directory_ids)
        medium["directory_metadata_bytes"] = sum(sizes[ident] for ident in directory_ids)
        medium["replicated_metadata_package_ids"] = sorted(
            ident for ident in directory_ids if copy_counts[ident] > 1
        )
        medium["additional_metadata_copy_bytes"] = sum(
            sizes[ident] for ident in directory_ids & seen_metadata
        )
        seen_metadata.update(directory_ids)
    return {
        "media": bins,
        "unallocated": sorted(set(by_id) - placed),
        "basis": "First-fit decreasing payload groups with complete directory-metadata dependencies; measured objects when available, otherwise TAR and metadata estimates. No predicted compression credit.",
        "globally_optimal": False,
        "physical_replication": {
            "metadata_package_copy_counts": {
                ident: copy_counts[ident] for ident in sorted(copy_counts)
            },
            "additional_metadata_copies": sum(max(0, count - 1) for count in copy_counts.values()),
            "additional_metadata_bytes": sum(
                sizes[ident] * max(0, count - 1) for ident, count in copy_counts.items()
            ),
            "physical_package_copies": sum(len(selected) for selected in selections),
            "allocated_logical_packages": len(placed),
            "basis": "Every physical metadata copy is charged; logical plan memberships remain exact-once",
        },
    }


def allocation_packages(store, plan_id, bundle=None, progress=None, *, preservation=None):
    """Return stored-object footprints, using a validated saved build when available.

    Missing build media is explicitly reported as estimates. A present but invalid
    build never silently falls back: integrity failures must remain visible.
    """
    from . import intent_files, recovery
    from .analytics import tar_estimate_bound

    progress = progress or Progress()
    progress.check()
    require(
        preservation is None
        or preservation
        in (recovery.BASE_PROFILE, recovery.XATTR_PROFILE) + recovery.NATIVE_PROFILES,
        "PRESERVATION",
        "Unknown preservation profile",
    )
    selected_profile = preservation or recovery.BASE_PROFILE
    plan = store.need("plans", plan_id)
    policy = Policy(**json.loads(plan["policy"]))
    packages = store.rows("SELECT * FROM packages WHERE plan_id=? ORDER BY id", (plan_id,))
    measurement = {"basis": "estimated", "reason": "No completed build is available"}
    explicit = bundle is not None
    if not explicit:
        build = store.one(
            "SELECT * FROM builds WHERE plan_id=? AND state IN ('COMPLETE','PARTIAL_PLAN') ORDER BY updated DESC,id DESC LIMIT 1",
            (plan_id,),
        )
        if build:
            bundle = build["path"]
            measurement = {
                "basis": "estimated",
                "reason": "Saved build is unavailable",
                "bundle": str(bundle),
            }
    receipts = {}
    mismatched_profiles = []
    if bundle is not None and (explicit or (Path(bundle) / "ARCHIVE.json").is_file()):
        with intent_files.checked_archive(bundle, None) as selected_archive:
            root, kit, refs = recovery.inspect_kit(bundle, progress=progress.recovery_callback())
        index = kit["index"]
        paged = index.get("catalogue_layout") == recovery.PAGED_CATALOGUE
        built_profile = index.get("preservation", recovery.BASE_PROFILE)
        if preservation is None:
            selected_profile = built_profile
        require(
            not explicit or selected_profile == built_profile,
            "ALLOCATION_PROFILE",
            "The selected build uses a different preservation profile; select its profile or omit --preservation to allocate its actual objects",
        )
        require(
            index.get("plan_id") == plan_id
            and index.get("plan_fingerprint") == plan["fingerprint"],
            "ALLOCATION_PLAN",
            "Measured archive set belongs to a different plan",
        )
        by_id = {package["id"]: package for package in packages}
        for ref in refs:
            progress.check()
            receipt, artifact, manifest = recovery.validate_receipt(
                root, ref, progress=progress.recovery_callback(), hash_payload=False
            )
            package = by_id.get(receipt["package_id"])
            require(
                package is not None
                and receipt["logical_package_id"] == package["logical_id"]
                and receipt["codec"] == package["codec"]
                and receipt["level"] == package["level"]
                and receipt.get("tar_format", "pax") == policy.headers(package),
                "ALLOCATION_PACKAGE",
                "Measured artifact does not match the saved package",
            )
            if receipt.get("preservation", recovery.BASE_PROFILE) != selected_profile:
                mismatched_profiles.append(package["id"])
                continue
            if paged:
                package["kit_row"] = replica_kit.package_sizes(ref, receipt)
            receipt_path = recovery.located(root, ref["receipt"])
            sidecar_sizes = []
            for item in recovery.package_objects(receipt):
                if item["role"].startswith("par2-"):
                    progress.check()
                    actual = recovery.located(root, item["path"]).stat().st_size
                    require(
                        actual == item["bytes"],
                        "ALLOCATION_SIDECAR",
                        "Recovery sidecar length differs from its receipt",
                    )
                    sidecar_sizes.append(actual)
            receipts[package["id"]] = capacity.package_footprint(
                artifact.stat().st_size,
                manifest.stat().st_size,
                receipt_path.stat().st_size,
                sidecar_bytes=sum(sidecar_sizes),
                largest_sidecar_bytes=max(sidecar_sizes, default=0),
                native_stream_bytes=receipt.get("native_streams", {}).get("bytes", 0),
            )
            package["stored_object_count"] = (
                3 + len(sidecar_sizes) + int("native_streams" in receipt)
            )
        measurement = {
            "basis": "measured"
            if len(receipts) == len(packages)
            else "mixed"
            if receipts
            else "estimated",
            "bundle": str(root),
            "archive_selection": selected_archive,
            "measured_packages": len(receipts),
            "estimated_packages": len(packages) - len(receipts),
            "validation": "Sealed kit and recorded payload/sidecar lengths; payload and sidecar hashes are rechecked during copy",
            "recovery_kit": capacity.recovery_kit_footprint(root),
        }
        if paged:
            measurement["recovery_kit"]["paged"] = replica_kit.placement_frames(root, index, kit)
        if mismatched_profiles:
            measurement["ignored_profile_mismatch_packages"] = mismatched_profiles
            measurement["reason"] = (
                "Saved artifacts with another preservation profile were excluded from measured sizes"
            )
    measurement["preservation"] = selected_profile
    measurement["unbuilt_parity"] = (
        "Unbuilt estimates exclude optional PAR2 sidecars; build preflight budgets requested parity, and completed builds use actual sidecar lengths"
    )
    native_review = None
    if selected_profile in recovery.NATIVE_PROFILES:
        from . import preservation as preservation_profiles

        unbuilt = [package for package in packages if package["id"] not in receipts]
        if unbuilt:
            native_review = preservation_profiles.estimate_for_plan(
                store, plan_id, unbuilt, progress, profile=selected_profile
            )
            measurement["native_metadata_review"] = native_review
    for package in packages:
        footprint = receipts.get(package["id"])
        if footprint is None:
            base = capacity.estimated_footprint(package)
            bound = tar_estimate_bound(package, selected_profile)
            native_bytes = (
                native_review["stream_bytes_by_package"][package["id"]] if native_review else 0
            )
            footprint = capacity.package_footprint(
                bound["estimated_artifact_bytes"],
                base["manifest_bytes"] + bound["extended_manifest_allowance_bytes"],
                base["receipt_bytes"],
                basis="estimated",
                native_stream_bytes=native_bytes,
            )
            footprint.update(bound)
            if native_review:
                footprint["native_stream_bytes_known"] = True
                footprint["native_stream_size_basis"] = (
                    "Current source metadata-only observation; rechecked before build"
                )
            footprint["preservation"] = selected_profile
        package["footprint"] = footprint
        package.setdefault(
            "stored_object_count", 3 + int(selected_profile in recovery.NATIVE_PROFILES)
        )
        package["allocation_bytes"] = footprint["package_bytes"]
        package["largest_file_bytes"] = max(
            footprint[key]
            for key in (
                "artifact_bytes",
                "manifest_bytes",
                "receipt_bytes",
                "largest_sidecar_bytes",
                "native_stream_bytes",
            )
        )
    return packages, measurement


def allocate_plan(
    store, plan_id, media, *, bundle=None, preservation=None, progress=None, package_ids=None
):
    from .analytics import estimates

    progress = progress or Progress()
    packages, measurement = allocation_packages(
        store, plan_id, bundle, progress, preservation=preservation
    )
    from .selections import filter_packages

    packages = filter_packages(packages, package_ids)
    kit = measurement.get("recovery_kit", {})
    dependencies, metadata_ids = capacity.package_metadata_dependencies(packages)
    result = allocate(
        packages,
        media,
        capacity.COPY_SET_ALLOWANCE_BYTES,
        recovery_kit_bytes=kit.get("recovery_kit_bytes", 0),
        set_largest_file_bytes=kit.get("largest_file_bytes", 0),
        paged_kit=kit.get("paged"),
        dependencies=dependencies,
        metadata_package_ids=metadata_ids,
        progress=progress,
    )
    result["measurement"] = measurement
    result["package_footprints"] = [
        {"package_id": package["id"], **package["footprint"]} for package in packages
    ]
    for medium in result["media"]:
        medium.update(
            capacity.metadata_plan_selection(
                medium["packages"], dependencies, known_metadata_ids=metadata_ids
            )
        )
    result["metadata_dependencies_complete"] = not result["unallocated"] and all(
        medium["metadata_completeness"] == "complete" for medium in result["media"]
    )
    result["basis"] += (
        " Each medium's packages list is a concrete copy selection with its required directory metadata."
        " Repeated physical metadata copies are included in used bytes and the replication report."
    )
    result["compression_forecast"] = estimates(
        store,
        plan_id,
        limit=min(1000, max(1, len(packages))),
        preservation=measurement["preservation"],
        progress=progress,
    )
    return result
