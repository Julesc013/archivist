"""Capacity-aware retained staging across explicitly registered disk volumes.

Placement is deterministic and reservations survive interruption. Completed
archive sets retain the existing independent recovery and no-replace protocols.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import (
    analytics,
    artifact_locations,
    build_service,
    build_history,
    kit_publication,
    capacity,
    destinations,
    parity,
    quantities,
    preservation as preservation_profiles,
    recovery,
    staging_space,
    storage_capabilities,
    workspace_budget,
)
from .progress import Progress
from .util import (
    Problem,
    canonical,
    digest,
    no_links,
    now,
    rel_parts,
    require,
    uid,
    within,
    hash_file,
    json_read,
)


def capacity_domain(report):
    return storage_capabilities.capacity_domain(report)


def _check_roots(members):
    """Index whole paths and ancestors once, including existing native aliases."""
    roots, ancestors, objects, parents = set(), set(), set(), set()
    for member in members:
        path = Path(member["root"]).resolve()
        cache = {}
        obj = recovery.native_path_identity(path, cache)
        chain = [ident for _, ident in recovery.native_path_ancestors(path, cache)]
        require(
            path not in ancestors
            and roots.isdisjoint(path.parents)
            and obj not in parents
            and objects.isdisjoint(chain),
            "STAGING_OVERLAP",
            "Staging members must not overlap",
        )
        roots.add(path)
        ancestors.add(path)
        ancestors.update(path.parents)
        if obj is not None:
            objects.add(obj)
        parents.update(chain)


def _inspect_disk(dest, target):
    require(dest["kind"] == "disk", "STAGING_KIND", "Staging members must be disk destinations")
    report = storage_capabilities.inspect_path(target, "staging")
    require(report["read_only"] is not True, "STAGING_READ_ONLY", "Staging volume is read-only")
    require(
        "ltfs" not in str(report["filesystem"]["driver"]).lower(),
        "STAGING_KIND",
        "Staging requires a writable ordinary filesystem",
    )
    return report


def _attached_member(store, member):
    require(
        member["enabled"],
        "STAGING_UNBOUND",
        "Imported staging member needs explicit re-registration",
    )
    dest, root = destinations.check_destination(store, member["volume_id"])
    target = no_links(Path(member["root"]), missing_ok=True)
    require(
        target != root and within(target, root),
        "STAGING_MOVED",
        "Staging pool path must be explicitly reconnected after a mount change",
    )
    report = _inspect_disk(dest, target)
    require(
        capacity_domain(report) == member["capacity_domain"],
        "STAGING_CHANGED",
        "The member's capacity domain changed",
    )
    return dest, root, report


def _selected_members(members, progress=None):
    require(
        isinstance(members, list) and len(members) > 0,
        "STAGING_MEMBERS",
        "Choose at least one staging member",
    )
    seen = set()
    for member in members:
        if progress:
            progress.check()
        require(
            isinstance(member, dict) and set(member) <= {"destination_id", "subdir", "reserve"},
            "STAGING_MEMBER",
            "Unknown staging member field",
        )
        ident = member.get("destination_id")
        require(
            isinstance(ident, str) and ident not in seen,
            "STAGING_MEMBER",
            "Select distinct registered disks",
        )
        seen.add(ident)
        yield member, ident


def bind_attachments(store, members, expected=None, progress=None):
    """Freeze registered attachments for queued pool edits without probing any disk."""
    selected = {}
    for _, ident in _selected_members(members, progress):
        row = store.one(
            "SELECT id FROM volume_attachments WHERE volume_id=? AND detached IS NULL", (ident,)
        )
        require(row is not None, "STAGING_CHANGED", "Register each selected staging disk again")
        selected[ident] = row["id"]
    binding = digest(selected)
    require(
        expected is None or binding == expected,
        "STAGING_CHANGED",
        "A selected disk was reattached. Review the current pool before submitting a new edit.",
    )
    return binding


def save_pool(
    store,
    label,
    members,
    pool_id=None,
    expected_revision=None,
    *,
    progress=None,
    expected_attachments=None,
):
    """Leave the change pending for the application's operation receipt."""
    progress = progress or Progress()
    require(isinstance(label, str) and 0 < len(label) <= 256, "STAGING_POOL", "Supply a pool label")
    if expected_attachments is not None:
        bind_attachments(store, members, expected_attachments, progress)
    existing = store.one("SELECT * FROM staging_pools WHERE id=?", (pool_id,)) if pool_id else None
    if pool_id:
        require(existing is not None, "STAGING_POOL", "Unknown staging pool")
        require(
            type(expected_revision) is int and existing["revision"] == expected_revision,
            "STAGING_STALE",
            "Staging pool changed; reload before editing",
        )
    checked = []
    for member, ident in _selected_members(members, progress):
        dest, root = destinations.check_destination(store, ident)
        subdir = member.get("subdir", "Archivist-staging")
        require(isinstance(subdir, str), "STAGING_PATH", "Staging subdirectory must be relative")
        target = no_links(root.joinpath(*rel_parts(subdir)), missing_ok=True)
        require(
            target != root and within(target, root),
            "STAGING_PATH",
            "Use a subdirectory inside the registered disk",
        )
        destinations.destination_boundaries(store, target)
        reserve = member.get("reserve", 0)
        require(
            type(reserve) is int and 0 <= reserve <= quantities.MAX_AGGREGATE,
            "CAPACITY",
            "Invalid staging reserve",
        )
        report = _inspect_disk(dest, target)
        checked.append(
            {
                "volume_id": ident,
                "root": str(target),
                "capacity_domain": capacity_domain(report),
                "reserve": reserve,
            }
        )
    _check_roots(checked)
    if existing:
        current = {m["volume_id"]: m for m in checked}
        previous = {
            r["volume_id"]: r
            for r in store.rows("SELECT * FROM staging_members WHERE pool_id=?", (pool_id,))
        }
        for row in store.rows(
            "SELECT * FROM staging_reservations WHERE pool_id=? AND state IN ('RESERVED','BUILDING','FAILED')",
            (pool_id,),
        ):
            progress.check()
            replacement = current.get(row["volume_id"])
            require(
                replacement
                and replacement["root"] == previous[row["volume_id"]]["root"]
                and replacement["capacity_domain"] == previous[row["volume_id"]]["capacity_domain"],
                "STAGING_RESERVED",
                "Resolve interrupted reservations before removing or moving their staging member",
            )
    ident = pool_id or uid("pool")
    revision = existing["revision"] + 1 if existing else 1
    store.db.execute(
        "INSERT INTO staging_pools VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label,revision=excluded.revision",
        (
            ident,
            label,
            canonical({"mode": "retained", "automatic_eviction": False}).decode(),
            now(),
            revision,
        ),
    )
    store.db.execute("DELETE FROM staging_members WHERE pool_id=?", (ident,))
    store.db.executemany(
        "INSERT INTO staging_members VALUES (?,?,?,?,?,1)",
        [
            (
                ident,
                m["volume_id"],
                m["root"],
                m["capacity_domain"],
                quantities.encode(m["reserve"]),
            )
            for m in checked
        ],
    )
    pool = get_pool(store, ident)
    # Earlier media may have detached while later members were being inspected.
    # A failed recheck still rolls back the entire pending pool revision.
    for member in pool["members"]:
        progress.check()
        _attached_member(store, member)
    progress.check()
    return pool


def get_pool(store, ident):
    row = store.one("SELECT * FROM staging_pools WHERE id=?", (ident,))
    require(row is not None, "STAGING_POOL", "Unknown staging pool")
    row["policy"] = json.loads(row["policy"])
    row["members"] = store.rows(
        "SELECT m.*,d.label AS destination_label,d.path AS destination_path,"
        "(d.kind='disk' AND d.enabled) AS registered_disk "
        "FROM staging_members m JOIN destinations d ON d.id=m.volume_id "
        "WHERE m.pool_id=? ORDER BY m.volume_id",
        (ident,),
    )
    for member in row["members"]:
        quantities.media(member)
        # Keep platform path handling in the shared backend. A historical member
        # can outlive its old mount path; reading it never silently rebinds it.
        try:
            member["subdir"] = (
                Path(member["root"]).relative_to(Path(member["destination_path"])).as_posix()
            )
        except ValueError:
            member["subdir"] = None
        member["needs_rebind"] = member["subdir"] is None or not member["enabled"]
    return row


def pools(store, limit=100, offset=0):
    return [
        get_pool(store, r["id"])
        for r in store.rows(
            "SELECT id FROM staging_pools ORDER BY created DESC,id LIMIT ? OFFSET ?",
            (limit, offset),
        )
    ]


def _members(store, pool, plan_id, progress):
    available, offline, domains = [], [], {}
    # Scan outstanding rows once, even for hundreds of paths in the same
    # pool. Each row fits SQLite, but their sum may require a wider integer.
    outstanding = dict.fromkeys((m["capacity_domain"] for m in pool["members"]), 0)
    for domain, amount in store.db.execute(
        "SELECT m.capacity_domain,r.bytes FROM staging_reservations r "
        "JOIN staging_members m ON m.pool_id=r.pool_id AND m.volume_id=r.volume_id "
        "WHERE r.state IN ('RESERVED','BUILDING','FAILED') AND (r.pool_id!=? OR r.plan_id!=?)",
        (pool["id"], plan_id),
    ):
        progress.check()
        if domain in outstanding:
            outstanding[domain] += amount
    for member in pool["members"]:
        progress.check()
        try:
            dest, root, report = _attached_member(store, member)
            domain = member["capacity_domain"]
            reserve = dest["reserve"] + member["reserve"]
            # Temporary writes compete for physical bytes, outside any
            # smaller quota the operator set on this staging directory.
            inflight = workspace_budget.disk_claims.pending(domain)
            free = max(0, report["free_bytes"] - reserve - inflight)
            if dest["capacity"] is not None:
                free = min(
                    free,
                    max(
                        0,
                        dest["capacity"]
                        - destinations.tree_size(root, progress=progress)
                        - reserve,
                    ),
                )
            domains[domain] = min(domains.get(domain, free), free)
            available.append(
                {
                    **member,
                    "available_bytes": free,
                    "binding": report["binding"],
                    "destination_identity": json.loads(dest["identity"]),
                    "attachment_id": dest["attachment_id"],
                    "max_file": storage_capabilities.effective_file_limit(dest["max_file"], report),
                    "other_reservations": outstanding[domain],
                    "pending_write_bytes": inflight,
                    "packages": set(),
                    "used": 0,
                }
            )
        except (Problem, OSError) as exc:
            if isinstance(exc, Problem) and exc.code in ("PAUSED", "CANCELLED"):
                raise
            offline.append(
                {
                    "volume_id": member["volume_id"],
                    "root": member["root"],
                    "error": exc.record() if isinstance(exc, Problem) else {"message": str(exc)},
                }
            )
    for domain, free in domains.items():
        domains[domain] = max(0, free - outstanding[domain])
    return available, offline, domains


def allocate(
    store,
    pool_id,
    plan_id,
    progress,
    packages=None,
    preservation="logical-files-v1",
    parity_percent=0,
    assignments=None,
):
    from .planning import Policy

    pool = get_pool(store, pool_id)
    plan = store.need("plans", plan_id)
    policy = Policy(**json.loads(plan["policy"]))
    parity.check_options(parity_percent, require_tool=False)
    require(
        preservation in preservation_profiles.PROFILES,
        "PRESERVATION_PROFILE",
        "Unsupported preservation profile",
    )
    logical = store.rows("SELECT * FROM packages WHERE plan_id=? ORDER BY id", (plan_id,))
    by_id = {p["id"]: p for p in logical}
    if packages is not None:
        require(
            isinstance(packages, list)
            and bool(packages)
            and len(set(packages)) == len(packages)
            and set(packages) <= by_id.keys(),
            "PACKAGE",
            "Choose a nonempty distinct package selection",
        )
    requested = set(packages) if packages is not None else set(by_id)
    dependencies, metadata_ids = capacity.package_metadata_dependencies(logical)
    for ident in tuple(requested):
        requested.update(dependencies.get(ident, ()))
    footprints, largest = {}, {}
    for ident in requested:
        package = by_id[ident]
        require(
            package["status"] != "BLOCKED",
            "PACKAGE_LIMIT",
            "Revise an oversized package before staging",
        )
        bound = analytics.tar_estimate_bound(package, preservation)
        base = capacity.estimated_footprint(package)
        encoded = bound["estimated_artifact_bytes"]
        manifest = base["manifest_bytes"] + bound["extended_manifest_allowance_bytes"]
        sidecars = parity.estimate_bytes(encoded + manifest, parity_percent)
        footprints[ident] = encoded + manifest + base["receipt_bytes"] + sidecars
        largest[ident] = max(encoded, manifest, base["receipt_bytes"], sidecars)
    members, offline, domains = _members(store, pool, plan_id, progress)
    controls = staging_space.Controls(store, plan_id, outer_depth=policy.outer_depth)
    control_rows = {ident: controls.row(by_id[ident]) for ident in requested}
    native_measured = set()

    def measure_native(root, ref, receipt):
        ident = ref["package_id"]
        if preservation in preservation_profiles.NATIVE and ident in requested:
            sizes = [
                recovery.located(root, item["path"]).stat().st_size
                for item in recovery.package_objects(receipt, ref)
            ]
            footprints[ident] = sum(sizes)
            largest[ident] = max(sizes)
            native_measured.add(ident)

    for member in members:
        output = Path(member["root"]) / plan_id
        member["reusable"] = set()
        member["retained_control_bytes"] = staging_space.existing_bytes(output)
        member["control_rows_bytes"] = 0
        view = kit_publication.inspect(output, progress.recovery_callback())
        member["publication_pending"] = view["pending"]
        index = view["index"]
        if index is not None:
            refs = index["packages"]
            require(
                index["plan_id"] == plan_id and index["plan_fingerprint"] == plan["fingerprint"],
                "STAGING_PLAN",
                "Existing set belongs to another plan",
            )
            require(
                index.get("preservation", preservation_profiles.BASE) == preservation
                and index.get("parity_percent", 0) == parity_percent,
                "RESUME_OPTIONS",
                "Existing staging set has different preservation or parity options; choose a new output",
            )
            for ref in refs:
                receipt, _, _ = recovery.validate_receipt(
                    output, ref, progress.recovery_callback(), hash_payload=False
                )
                package = by_id.get(ref["package_id"])
                build_history.require_recipe(
                    receipt, plan_id, package, policy, preservation, parity_percent
                )
                measure_native(output, ref, receipt)
            member["reusable"] = {r["package_id"] for r in refs}
        # Committed packages omitted from the last checkpoint occupy disk
        # already, but still need the writer's independent readback and seal.
        member["unsealed"] = set()
        marker = output / "BUILD.json"
        if marker.is_file():
            state = json_read(no_links(marker))
            require(
                state.get("plan_fingerprint") == plan["fingerprint"],
                "STAGING_PLAN",
                "Staging build belongs to another plan",
            )
            unfinished = (by_id[i] for i in sorted(requested - member["reusable"]))
            for ref, receipt in build_history.pending_packages(
                output,
                plan_id,
                unfinished,
                controls.namespaces,
                policy,
                preservation,
                parity_percent,
                progress,
            ):
                member["unsealed"].add(ref["package_id"])
                measure_native(output, ref, receipt)
    native_review = None
    if preservation in preservation_profiles.NATIVE:
        unbuilt = [by_id[ident] for ident in sorted(requested - native_measured)]
        if unbuilt:
            native_review = preservation_profiles.estimate_for_plan(
                store, plan_id, unbuilt, progress, profile=preservation
            )
            for package in unbuilt:
                ident = package["id"]
                native_bytes = native_review["stream_bytes_by_package"][ident]
                # The existing manifest bound already covers all bounded row
                # metadata. Stream bodies have no count-only upper estimate.
                additional_parity = (
                    (native_bytes * parity_percent + 99) // 100 + (native_bytes + 999) // 1000
                    if parity_percent
                    else 0
                )
                footprints[ident] += native_bytes + additional_parity
                largest[ident] = max(largest[ident] + additional_parity, native_bytes)
    # _members already deducted other plans and pools. Keep every outstanding
    # claim in this plan charged until the matching placement actually fits.
    # Metadata can be needed on several volumes in the same capacity domain.
    pins, claims = {}, {}
    pending = dict.fromkeys(domains, 0)
    volumes = {m["volume_id"]: m["capacity_domain"] for m in pool["members"]}
    for row in store.db.execute(
        "SELECT volume_id,package_id,state,bytes FROM staging_reservations "
        "WHERE pool_id=? AND plan_id=? AND state!='RELEASED' ORDER BY created,id",
        (pool_id, plan_id),
    ):
        progress.check()
        ident, volume = row["package_id"], row["volume_id"]
        if by_id[ident]["kind"] == "data":
            pins[ident] = volume
        domain = volumes.get(volume)
        if domain in pending:
            # Observed free space already accounts for verified files. Only
            # the newest row per pair can be updated by build() below.
            amount = 0 if row["state"] == "VERIFIED" else row["bytes"]
            claims[volume, ident] = amount
            pending[domain] += amount
    allocated = set()

    def place(group, preferred=None):
        for member in members:
            if preferred and member["volume_id"] != preferred:
                continue
            additions = group - member["packages"]
            to_seal = additions - member["reusable"]
            new_objects = to_seal - member["unsealed"]
            row_cost = sum(control_rows[i] for i in to_seal)
            allowance = 0
            if to_seal or member["publication_pending"]:
                required = controls.reserve(
                    member["control_rows_bytes"] + row_cost,
                    retained=member["retained_control_bytes"],
                )
                allowance = required - member.get("write_allowance", 0)
            amount = sum(footprints[i] for i in new_objects) + allowance
            if member["max_file"] is not None and any(
                largest[i] > member["max_file"] for i in new_objects
            ):
                continue
            domain = member["capacity_domain"]
            replaced = sum(claims.get((member["volume_id"], i), 0) for i in additions)
            free = max(0, domains[domain] - pending[domain] + replaced)
            if amount > free or member["used"] + amount > member["available_bytes"]:
                continue
            pending[domain] -= replaced
            domains[domain] -= amount
            member["used"] += amount
            member["control_rows_bytes"] += row_cost
            member["write_allowance"] = member.get("write_allowance", 0) + allowance
            member["packages"].update(additions)
            allocated.update(additions)
            return True
        return False

    payloads = requested - set(metadata_ids)
    # Manual placement constrains the existing allocator. A missing or full
    # disk leaves its groups unallocated, never redirected to a sibling.
    if assignments is not None:
        require(
            isinstance(assignments, list),
            "STAGING_ASSIGNMENT",
            "Use a list of archive and disk pairs",
        )
        seen = set()
        for pair in assignments:
            require(
                isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair),
                "STAGING_ASSIGNMENT",
                "Each placement needs one archive and one staging disk",
            )
            ident, volume = pair
            require(
                ident in payloads and ident not in seen and volume in volumes,
                "STAGING_ASSIGNMENT",
                "Choose each selected data archive once and use a disk in this pool",
                package=ident,
                volume_id=volume,
            )
            require(
                ident not in pins or pins[ident] == volume,
                "STAGING_RESERVATION",
                "This archive already has a staging reservation on another disk",
                package=ident,
            )
            seen.add(ident)
            pins[ident] = volume
    # Existing interrupted placements are considered first and never moved silently.
    order = sorted(
        payloads,
        key=lambda i: (
            0 if i in pins else 1,
            -sum(footprints[p] for p in {i, *dependencies.get(i, ())}),
            i,
        ),
    )
    # One member has one set allowance. The row carrying that allowance
    # may sort after the largest payload. Try its pinned set together before
    # falling back to individual groups when only a subset still fits.
    pinned_sets = {}
    for ident in order:
        if ident in pins:
            group = pinned_sets.setdefault(pins[ident], set())
            group.add(ident)
            group.update(dependencies.get(ident, ()))
    for volume, group in pinned_sets.items():
        progress.check()
        place(group, volume)
    for ident in order:
        progress.check()
        if ident not in allocated:
            place({ident, *dependencies.get(ident, ())}, pins.get(ident))
    for ident in sorted((requested & set(metadata_ids)) - allocated):
        place({ident})
    placements = []
    for member in members:
        if member["packages"]:
            packages_on_disk = sorted(member["packages"])
            placements.append(
                {
                    **member,
                    "packages": packages_on_disk,
                    "reusable": sorted(member["reusable"]),
                    "unsealed": sorted(member["unsealed"] & member["packages"]),
                    "output": str(Path(member["root"]) / plan_id),
                    "package_estimates": {
                        ident: 0
                        if ident in member["reusable"] or ident in member["unsealed"]
                        else footprints[ident]
                        for ident in packages_on_disk
                    },
                }
            )
    return {
        "pool_id": pool_id,
        "pool_revision": pool["revision"],
        "plan_id": plan_id,
        "plan_fingerprint": plan["fingerprint"],
        "placements": placements,
        "unallocated": sorted(requested - allocated),
        "offline_members": offline,
        "remaining_by_capacity_domain": {
            key: max(0, free - pending[key]) for key, free in domains.items()
        },
        "retained_plan_reservation_bytes": sum(pending.values()),
        "preservation": preservation,
        "parity_percent": parity_percent,
        "native_metadata_review": native_review,
        "policy": pool["policy"],
        "basis": "Retained conservative package and metadata bounds; one shared free-space budget per observed filesystem. No compression credit or automatic deletion.",
    }


def preflight(
    store,
    pool_id,
    plan_id,
    progress,
    packages=None,
    accept_exclusions=False,
    preservation="logical-files-v1",
    parity_percent=0,
    assignments=None,
):
    from .artifacts import preflight_build

    report = allocate(
        store, pool_id, plan_id, progress, packages, preservation, parity_percent, assignments
    )
    require(
        not report["unallocated"],
        "STAGING_CAPACITY",
        "The selected packages do not fit the currently attached staging pool",
        unallocated=report["unallocated"],
        offline=report["offline_members"],
        retained_plan_reservation_bytes=report["retained_plan_reservation_bytes"],
    )
    for placement in report["placements"]:
        remaining = sorted(set(placement["packages"]) - set(placement["reusable"]))
        if placement["publication_pending"] and not remaining:
            remaining = placement["packages"]
        placement["build_packages"] = remaining
        if remaining:
            placement["build_review"] = preflight_build(
                store,
                plan_id,
                placement["output"],
                progress,
                remaining,
                accept_exclusions,
                preservation=preservation,
                parity_percent=parity_percent,
            )
        else:
            # Independent archive verification needs the staging medium, not an
            # original source that was intentionally disconnected after building.
            binding = {
                "operation": "verify_existing",
                "root": placement["output"],
                "packages": placement["packages"],
                "catalogue_sha256": hash_file(Path(placement["output"]) / "ARCHIVE.json", progress),
            }
            placement["build_review"] = {**binding, "approval": digest(binding)}
    binding = {
        key: report[key]
        for key in (
            "pool_id",
            "pool_revision",
            "plan_id",
            "plan_fingerprint",
            "preservation",
            "parity_percent",
        )
    }
    binding["placements"] = [
        {
            key: row[key]
            for key in (
                "volume_id",
                "root",
                "output",
                "packages",
                "binding",
                "destination_identity",
                "attachment_id",
            )
        }
        for row in report["placements"]
    ]
    binding["build_approvals"] = [row["build_review"]["approval"] for row in report["placements"]]
    if assignments:
        binding["assignments"] = sorted(assignments)
    binding["accept_exclusions"] = bool(accept_exclusions)
    report["approval"] = digest(binding)
    return report


def _transition_set(store, row, progress, before, after):
    """Record one whole set or leave all its durable claims at the last checkpoint."""
    stamp = now()
    for ident in row["reservation_ids"]:
        progress.check()
        updated = store.db.execute(
            "UPDATE staging_reservations SET state=?,updated=? WHERE id=? AND state=?",
            (after, stamp, ident, before),
        )
        require(
            updated.rowcount == 1,
            "STAGING_RESERVED",
            "The staging reservation changed during the build",
        )
    progress.check()
    store.commit()


def build(
    store,
    pool_id,
    plan_id,
    progress,
    approval,
    packages=None,
    accept_exclusions=False,
    preservation="logical-files-v1",
    parity_percent=0,
    assignments=None,
):
    report = preflight(
        store,
        pool_id,
        plan_id,
        progress,
        packages,
        accept_exclusions,
        preservation,
        parity_percent,
        assignments,
    )
    require(
        approval == report["approval"],
        "APPROVAL",
        "Staging build requires the current pool and source review",
        required=report["approval"],
    )
    stamp = now()
    selected_reservations = []
    for row in report["placements"]:
        row["reservation_ids"] = []
        for position, ident in enumerate(row["packages"]):
            progress.check()
            old = store.one(
                "SELECT id FROM staging_reservations WHERE pool_id=? AND plan_id=? AND volume_id=? AND package_id=? AND state!='RELEASED' ORDER BY created DESC,id DESC LIMIT 1",
                (pool_id, plan_id, row["volume_id"], ident),
            )
            detail = canonical(
                {
                    "root": row["output"],
                    "pool_revision": report["pool_revision"],
                    "approval": approval,
                }
            ).decode()
            amount = row["package_estimates"][ident] + (
                row.get("write_allowance", 0) if position == 0 else 0
            )
            # Reuse the recorded placement, never the release authority. A
            # queued command or old tab may still hold the previous claim ID.
            reservation_id = uid("reserve")
            if old:
                store.db.execute(
                    "UPDATE staging_reservations SET id=?,state='RESERVED',bytes=?,"
                    "created=?,updated=?,detail=? WHERE id=?",
                    (reservation_id, amount, stamp, stamp, detail, old["id"]),
                )
            else:
                store.db.execute(
                    "INSERT INTO staging_reservations VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        reservation_id,
                        pool_id,
                        row["volume_id"],
                        plan_id,
                        ident,
                        amount,
                        "RESERVED",
                        stamp,
                        stamp,
                        detail,
                    ),
                )
            row["reservation_ids"].append(reservation_id)
            selected_reservations.append(reservation_id)
    progress.check()
    store.commit()
    results = []
    try:
        for row in report["placements"]:
            progress.check()
            dest, _, attached = _attached_member(store, row)
            require(
                attached["binding"] == row["binding"]
                and dest["attachment_id"] == row["attachment_id"]
                and json.loads(dest["identity"]) == row["destination_identity"],
                "STAGING_CHANGED",
                "The selected staging path changed after review",
            )
            _transition_set(store, row, progress, "RESERVED", "BUILDING")
            if row["build_packages"]:
                result = build_service.build(
                    store,
                    progress,
                    plan_id=plan_id,
                    output=row["output"],
                    packages=row["build_packages"],
                    approval=row["build_review"]["approval"],
                    accept_exclusions=accept_exclusions,
                    preservation=preservation,
                    parity_percent=parity_percent,
                )
            else:
                result = {
                    "path": row["output"],
                    "state": "VERIFIED_EXISTING",
                    "packages": len(row["packages"]),
                }
            reusable = sorted(set(row["reusable"]) & set(row["packages"]))
            if reusable:
                generation = result if row["build_packages"] else row["build_review"]
                artifact_locations.verify_existing(
                    store,
                    row["output"],
                    reusable,
                    progress,
                    generation["catalogue_sha256"],
                    volume_id=row["volume_id"],
                )
            _attached_member(store, row)
            _transition_set(store, row, progress, "BUILDING", "VERIFIED")
            results.append(result)
        return {
            "pool_id": pool_id,
            "plan_id": plan_id,
            "state": "VERIFIED",
            "sets": results,
            "retained": True,
            "source_deleted": False,
            "destination_replica_verified": False,
        }
    except BaseException as exc:
        try:
            # Never commit half a set's pending updates together with a failure.
            # Completed sets have their own durable checkpoints.
            store.db.rollback()
            store.db.executemany(
                "UPDATE staging_reservations SET state='FAILED',updated=? WHERE id=? AND state IN ('RESERVED','BUILDING')",
                ((now(), ident) for ident in selected_reservations),
            )
            store.commit()
        except Exception as cleanup:
            exc.reservation_cleanup_error = str(cleanup)
        raise


def reservations(store, pool_id=None, *, limit=100, offset=0):
    where, values = (" WHERE pool_id=?", (pool_id,)) if pool_id else ("", ())
    rows = store.rows(
        "SELECT * FROM staging_reservations" + where + " ORDER BY created DESC,id LIMIT ? OFFSET ?",
        values + (limit, offset),
    )
    for row in rows:
        row["detail"] = json.loads(row["detail"])
    return rows


def release_reservations(store, reservation_ids, *, progress=None):
    """Release all claims together with the operation receipt or none."""
    progress = progress or Progress()
    require(
        isinstance(reservation_ids, list)
        and reservation_ids
        and all(isinstance(ident, str) for ident in reservation_ids)
        and len(set(reservation_ids)) == len(reservation_ids),
        "STAGING_RESERVATION",
        "Choose distinct reservation IDs",
    )
    for ident in reservation_ids:
        progress.check()
        row = store.one("SELECT * FROM staging_reservations WHERE id=?", (ident,))
        require(
            row is not None,
            "STAGING_RESERVATION",
            "This claim has changed or expired. Refresh staging reservations before releasing it",
        )
        require(
            row["state"] in ("RESERVED", "FAILED", "VERIFIED", "RELEASED"),
            "STAGING_RESERVATION",
            "A running reservation cannot be released",
        )
    for ident in reservation_ids:
        progress.check()
        store.db.execute(
            "UPDATE staging_reservations SET state='RELEASED',updated=? WHERE id=?", (now(), ident)
        )
    progress.check()
    return {
        "released": reservation_ids,
        "files_deleted": False,
        "meaning": "Only space claims and placement pins were released. Existing archive sets remain owned and must not be overwritten.",
    }
