"""Accepted catalogue generations survive later attempts and interruption."""

from __future__ import annotations

from . import recovery
from .util import hash_file, no_links, require, now


def latest(store, build_id):
    return store.one(
        "SELECT * FROM build_generations WHERE build_id=? ORDER BY generation DESC LIMIT 1",
        (build_id,),
    )


def validate(store, index, catalogue_sha256, *, allow_extension=False):
    anchor = latest(store, index["build_id"])
    if anchor is None or anchor["catalogue_sha256"] == catalogue_sha256:
        return anchor
    # Reconcile a strict extension after a crash between publication and the
    # catalogue transaction. Paged references already have the required order.
    refs = index["packages"]
    extension = allow_extension and len(refs) > anchor["packages"]
    if extension:
        if isinstance(refs, list):
            refs = sorted(refs, key=lambda row: row["package_id"])
        accepted = store.db.execute(
            "SELECT package_id,receipt_sha256,artifact_sha256 FROM build_accepted_packages "
            "WHERE build_id=? ORDER BY package_id",
            (index["build_id"],),
        )
        row = next(accepted, None)
        matched = 0
        for ref in refs:
            if row is None:
                break
            if ref["package_id"] < row["package_id"]:
                continue
            if any(ref.get(key) != row[key] for key in row.keys()):
                break
            matched += 1
            row = next(accepted, None)
        extension = row is None and matched == anchor["packages"]
    require(
        extension,
        "BUILD_REBIND_GENERATION",
        "This set is not the latest accepted catalogue generation; an older or changed staging copy cannot replace recorded evidence",
        recorded_catalogue_sha256=anchor["catalogue_sha256"],
        observed_catalogue_sha256=catalogue_sha256,
    )
    return anchor


def record(store, root, index, catalogue_sha256):
    anchor = validate(store, index, catalogue_sha256, allow_extension=True)
    for ref in index["packages"]:
        existing = store.one(
            "SELECT * FROM build_accepted_packages WHERE build_id=? AND package_id=?",
            (index["build_id"], ref["package_id"]),
        )
        if existing:
            require(
                existing["receipt_sha256"] == ref["receipt_sha256"]
                and existing["artifact_sha256"] == ref["artifact_sha256"],
                "BUILD_REBIND_GENERATION",
                "A previously accepted artifact receipt changed",
            )
        else:
            store.db.execute(
                "INSERT INTO build_accepted_packages VALUES (?,?,?,?)",
                (
                    index["build_id"],
                    ref["package_id"],
                    ref["receipt_sha256"],
                    ref["artifact_sha256"],
                ),
            )
    if anchor is None or anchor["catalogue_sha256"] != catalogue_sha256:
        store.db.execute(
            "INSERT INTO build_generations VALUES (?,?,?,?,?,?,?)",
            (
                index["build_id"],
                1 if anchor is None else anchor["generation"] + 1,
                catalogue_sha256,
                len(index["packages"]),
                str(root),
                now(),
                "published_verified_packages",
            ),
        )
    store.commit()


def pending_receipts(
    root, plan_id, candidates, namespaces, policy, preservation, parity_percent, progress
):
    """Price already committed directories without declaring their payloads verified.

    Only look up deterministic plan paths. Bind receipt bytes to the fresh
    review and require a complete readback at execution before publication.
    """
    from .planning import package_path

    pending = {}
    if not (root / "packages").is_dir():
        return pending
    for package in candidates:
        progress.check()
        namespace = namespaces[package["snapshot_id"]]
        relative = package_path(namespace, package, policy.outer_depth)
        folder = root / relative
        if not folder.exists():
            continue
        no_links(folder)
        path = no_links(folder / "receipt.json")
        require(
            path.is_file() and path.stat().st_size <= recovery.MAX_JSON,
            "RESUME_MISMATCH",
            "Missing or oversized committed receipt",
        )
        ref = dict(
            package_id=package["id"],
            receipt=relative + "/receipt.json",
            receipt_sha256=hash_file(path, progress),
        )
        receipt, _, _ = recovery.validate_receipt(
            root, ref, progress.recovery_callback(), hash_payload=False
        )
        require(
            receipt.get("verification") == "DECODE_VERIFIED"
            and receipt.get("source_namespace") == namespace,
            "RESUME_MISMATCH",
            "Expected an independently verified package in this namespace",
        )
        require_recipe(receipt, plan_id, package, policy, preservation, parity_percent)
        pending[package["id"]] = ref["receipt_sha256"]
    return pending


def require_recipe(receipt, plan_id, package, policy, preservation, parity_percent):
    """Compare immutable plan and preservation choices before any package reuse."""
    require(
        package is not None
        and receipt.get("plan_id") == plan_id
        and receipt.get("package_id") == package["id"]
        and receipt.get("logical_package_id") == package["logical_id"]
        and receipt.get("codec") == package["codec"]
        and receipt.get("level") == package["level"]
        and receipt.get("tar_format", "pax") == policy.headers(package),
        "RESUME_MISMATCH",
        "Existing package does not match the approved recipe",
    )
    require(
        receipt.get("preservation", recovery.BASE_PROFILE) == preservation
        and receipt.get("parity_percent", 0) == parity_percent,
        "RESUME_OPTIONS",
        "Existing package has different preservation or parity options",
    )
