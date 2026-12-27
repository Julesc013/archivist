"""Exercise a pinned three-filesystem stage before collection_turns.py copies the sets."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from approval_helpers import approved_call, reviewed_app
from archivist import build_service
from archivist.util import Problem


def cut_on_second():
    workspace = Path(sys.argv[2])
    app = reviewed_app(workspace)
    args = json.loads(sys.stdin.read())
    host = build_service.build
    calls = 0

    def stop(*a, **kw):
        nonlocal calls
        calls += 1
        if calls == 2:
            os._exit(74)
        return host(*a, **kw)

    build_service.build = stop
    approved_call(app, "staging_build", args)
    raise AssertionError("Second placement not reached")


def evidence(base):
    return {
        str(p.relative_to(base)): [p.stat().st_ino, hashlib.sha256(p.read_bytes()).hexdigest()]
        for p in base.rglob("*")
        if p.is_file()
    }


def stage(app, work, stages, plan, groups):
    ports = []
    for n, base in enumerate(stages):
        ports.append(approved_call(app, "destination", dict(path=str(base), label=f"stage-{n}")))
    pool = app.call(
        "staging_pool_save",
        dict(
            label="Three filesystems",
            members=[dict(destination_id=d["id"]) for d in ports],
        ),
    )
    payloads = [g["id"] for g in groups if g["kind"] == "data"]
    args = dict(pool_id=pool["id"], plan_id=plan)
    quotes = [app.call("staging_allocate", dict(args, packages=[p])) for p in payloads]
    assert len(payloads) == len(quotes) == 3 and all(
        len(q["remaining_by_capacity_domain"]) == 3 for q in quotes
    )
    limit = max(q["placements"][0]["used"] for q in quotes) + 8192
    for p in ports:
        approved_call(app, "destination", dict(path=p["path"], label=p["label"], capacity=limit))
    review = app.call("preflight_staging_build", args)
    placements = review["placements"]
    assert len(placements) == 3
    assert {row["volume_id"] for row in placements} == {port["id"] for port in ports}
    roots = [Path(p["output"]) for p in placements]
    rc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(Path(__file__).resolve()),
            "--cut",
            str(work / "Workspace"),
        ],
        input=json.dumps(args),
        text=True,
        timeout=120,
    )
    assert rc.returncode == 74
    app = reviewed_app(work / "Workspace")
    held = app.call("staging_reservations")
    states = {r["volume_id"]: r["state"] for r in held}
    assert [states[p["volume_id"]] for p in placements] == [
        "VERIFIED",
        "BUILDING",
        "RESERVED",
    ]
    old = evidence(roots[0])
    assert old and not roots[1].exists() and not roots[2].exists()
    hid = Path(next(p["path"] for p in ports if p["id"] == placements[1]["volume_id"]))
    spare = hid.with_name("spare")
    approved_call(app, "destination", dict(path=str(spare), label="Other medium"))
    (spare / "different").write_bytes(b"private original")
    prior_spare = evidence(spare)
    offline = hid.with_name("removed")
    hid.rename(offline)
    try:
        refused = []
        for step in (
            "missing",
            "different folder at original path",
            "registered replacement",
        ):
            if step.startswith("different"):
                hid.mkdir()
                (hid / "sentinel").write_text("untouched")
            if step == "registered replacement":
                assert (hid / "sentinel").read_text() == "untouched" and list(hid.iterdir()) == [
                    hid / "sentinel"
                ]
                hid.rename(hid.with_name("no-marker"))
                spare.rename(hid)
            alloc = app.call("staging_allocate", args)
            assert len(alloc["offline_members"]) == 1 and set(placements[1]["packages"]) & set(
                alloc["unallocated"]
            )
            try:
                app.call("staging_build", dict(args, approval=review["approval"]))
            except Problem as exc:
                assert exc.code in ("STAGING_CAPACITY", "APPROVAL"), exc.code
                refused.append(
                    dict(
                        cause=step,
                        refusal=exc.code,
                        unallocated=alloc["unallocated"],
                        observation=alloc["offline_members"][0]["error"].get("code"),
                    )
                )
            else:
                raise AssertionError("approval reused")
            assert held == app.call("staging_reservations")
        assert refused[-1]["observation"] == "DEST_CHANGED"
        third = next(p for p in placements[2]["packages"] if p in payloads)
        valid = approved_call(app, "staging_build", dict(args, packages=[third]))
        assert valid["state"] == "VERIFIED"
        same = [
            r
            for r in app.call("staging_reservations")
            if r["volume_id"] == placements[1]["volume_id"]
        ]
        assert same == [r for r in held if r["volume_id"] == placements[1]["volume_id"]]
        assert evidence(hid) == prior_spare
        last = evidence(roots[2])
        assert last
        hid.rename(spare)
    finally:
        if not hid.exists():
            offline.rename(hid)
    assert evidence(spare) == prior_spare
    fresh = app.call("preflight_staging_build", args)
    assert [p["packages"] for p in fresh["placements"]] == [p["packages"] for p in placements]
    assert [p["build_packages"] for p in fresh["placements"]] == [
        [],
        placements[1]["packages"],
        [],
    ]
    done = app.call("staging_build", dict(args, approval=fresh["approval"]))
    now = app.call("staging_reservations")
    assert all(r["state"] == "VERIFIED" for r in now)

    # A retry preserves placement, but renews each claim. An old tab must
    # not release a new claim, even as part of an otherwise valid request.
    def layout(rows):
        return sorted(
            (r["pool_id"], r["plan_id"], r["volume_id"], r["package_id"], r["detail"]["root"])
            for r in rows
        )

    assert layout(now) == layout(held)
    assert {r["id"] for r in now}.isdisjoint(r["id"] for r in held)
    stale = next(r["id"] for r in held if r["state"] == "VERIFIED")
    try:
        app.call("staging_release", {"reservation_ids": [now[0]["id"], stale]})
    except Problem as exc:
        assert exc.code == "STAGING_RESERVATION", exc.code
    else:
        raise AssertionError("Old reservation ID released a renewed placement")
    assert app.call("staging_reservations") == now
    assert done["state"] == "VERIFIED" and evidence(roots[0]) == old and evidence(roots[2]) == last
    out = dict(
        devices=[p.stat().st_dev for p in roots],
        swap_device=hid.stat().st_dev,
        transfers=[],
        domains=len(quotes[0]["remaining_by_capacity_domain"]),
        configured_capacity_per_volume=limit,
        claims=len(held),
        process_exit=74,
        initial=["VERIFIED", "BUILDING", "RESERVED"],
        refusals=refused,
        other_volume_completed_offline=True,
        unrelated_files_unchanged=True,
        retained_placements=True,
        renewed_reservation_ids=True,
        stale_release_refused=True,
        unchanged_verified_objects=len(old) + len(last),
        final=done["state"],
    )
    return roots, placements, out


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] != "--cut":
        raise SystemExit("Run collection_turns.py --three-filesystems with assertions enabled")
    cut_on_second()
