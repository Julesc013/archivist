"""Accepted catalogue generations survive later attempts and interruption."""

from __future__ import annotations

from .util import require, now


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
