"""Linux, disposable storage. Run with the unpacked portable kit and kit/tests on PYTHONPATH.
Run only from a trusted Archivist build with zstd, LZMA and zlib. Each
step uses a new process and only this fixture's volumes and session.
The initial workspace, sources and staging cease to exist before restore.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from approval_helpers import approved_call, reviewed_app
from archivist import __commit__, __version__, recovery
from archivist.progress import Progress


def check(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def child():
    root = Path(sys.argv[2])
    kind = sys.argv[3]
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(root / "read-settings")
    dest = root / "Restored"
    app = reviewed_app(root / "Reader")
    args = json.loads(sys.stdin.read())
    review = app.call("preflight_collection_restore", args)
    old = recovery.publish_new
    verify = recovery.verify_package

    def publish(a, b):
        if Path(b) == dest and kind == "before":
            os._exit(63)
        old(a, b)
        if Path(b) == dest and kind == "after":
            os._exit(64)

    def checked(*a, **kw):
        value = verify(*a, **kw)
        if kw.get("_transactional_work") and kind == "verified":
            os._exit(62)
        return value

    progress = Progress()
    if kind == "member":
        work = Path(args["session"]) / "work"
        retained = set(work.glob("*.partial"))

        def stop_inside_member():
            if progress.name == "Restore" and any(
                131072 < p.stat().st_size < 3 * 1024**2
                for p in work.glob("*.partial")
                if p not in retained
            ):
                os._exit(61)

        progress.control_poll = stop_inside_member
    recovery.publish_new = publish
    recovery.verify_package = checked
    result = app.call("collection_restore", dict(args, approval=review["approval"]), progress)
    print(
        json.dumps(
            dict(
                result={
                    k: result[k]
                    for k in [
                        "state",
                        "published",
                        "packages",
                        "missing_packages",
                        "missing_package_ids",
                        "expected_packages",
                        "session",
                    ]
                },
                previously_checked=sum(bool(x.get("reused")) for x in result["results"]),
                review=dict(
                    reusable=review["capacity"]["verified_reusable_bytes"],
                    enough_media=review["coverage_complete"],
                    can_finish=review["can_complete"],
                    partials=review["capacity"]["retained_partials"],
                ),
                retained_partials=result["retained_partials"],
                metadata_loss=result.get("metadata_loss"),
            )
        )
    )


def exercise(root):
    output = root / "Restored"
    expected, media, ids, audits, history = {}, {}, {}, {}, []
    codecs = ["zip-deflate", "7z-lzma2", "zstd"]
    with TemporaryDirectory(dir=root) as staging:
        origin = Path(staging)
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(origin / "write-settings")
        app = reviewed_app(origin / "Workspace")
        snaps = []
        for n in range(3):
            src = origin / f"source{n}"
            bucket = src / "Δ data"
            bucket.mkdir(parents=True)
            (src / f"empty{n}").mkdir()
            files = {
                f"raw{n}.dat": hashlib.shake_256(bytes([n])).digest(3 * 1024**2 + n),
                f"empty{n}.dat": b"",
                f"notes{n}.txt": ("Île,2026,\n" * 1056).encode(),
            }
            for name, data in files.items():
                p = bucket / name
                p.write_bytes(data)
                expected[name] = check(p)
            snaps.append(
                approved_call(app, "scan", dict(root=str(src), backend="filesystem"))["snapshot_id"]
            )
        plan = approved_call(
            app,
            "plan",
            dict(snapshots=snaps, policy=dict(minimum=0, target=8 * 1024**2, maximum=12 * 1024**2)),
        )
        groups = app.call("packages", dict(plan_id=plan["id"]))["packages"]
        changes = {
            r["id"]: dict(codec=codecs[snaps.index(r["snapshot_id"])])
            for r in groups
            if r["kind"] == "data"
        }
        revised = approved_call(app, "revise", dict(plan_id=plan["id"], codec_changes=changes))
        groups = app.call("packages", dict(plan_id=revised["id"]))["packages"]
        for n, snap in enumerate(snaps):
            ids[n] = sorted(p["id"] for p in groups if p["snapshot_id"] == snap)
            assert any(
                p["codec"] == codecs[n] for p in groups if p["id"] in ids[n] and p["kind"] == "data"
            )
            built = approved_call(
                app,
                "build",
                dict(plan_id=revised["id"], packages=ids[n], output=str(origin / f"Stage-{n}")),
            )
            assert built["state"] == "PARTIAL_PLAN"
            volume = root / f"Bay-{n}"
            disk = approved_call(app, "destination", dict(path=str(volume), label=f"Location {n}"))
            replica = approved_call(app, "copy", dict(bundle=built["path"], destination=disk["id"]))
            assert replica["state"] == "COPY_READBACK"
            kit = Path(replica["path"])
            media[n] = kit.relative_to(volume)
            audits[n] = {str(p.relative_to(kit)): check(p) for p in kit.rglob("*") if p.is_file()}
            volume.rename(root / f"Offline-{n}")
    assert not origin.exists()
    session = None
    previous = {}
    missing = {package for volume in ids.values() for package in volume}
    # The same path receives a different medium on every turn. Interruption
    # points 61 and 62 fall inside a member and after package verification.
    # Points 63 and 64 bracket publication of the complete output.
    for n, steps in [
        (2, ["wait"]),
        (0, ["member", "verified", "wait"]),
        (1, ["member", "verified", "before", "after", "finish"]),
    ]:
        bay = root / "Mounted"
        (root / f"Offline-{n}").rename(bay)
        missing.difference_update(ids[n])
        kit = bay / media[n]
        for step in steps:
            args = dict(bundles=[str(kit)], output=str(output))
            if session:
                args["session"] = str(session)
            rc = dict(member=61, verified=62, before=63, after=64).get(step, 0)
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--test-step", str(root), step],
                text=True,
                capture_output=True,
                input=json.dumps(args),
                cwd=root,
                timeout=90,
            )
            assert proc.returncode == rc, (step, proc.returncode, proc.stderr, proc.stdout[:300])
            event = dict(volume=n, step=step, exit=rc, output_visible=output.exists())
            assert event["output_visible"] == (step in ("after", "finish"))
            if not rc:
                x = json.loads(proc.stdout)
                result = x["result"]
                d = Path(result.pop("session"))
                if session:
                    assert d == session
                session = d
                assert result["state"] == (
                    "RESTORED_VERIFIED" if step == "finish" else "WAITING_MEDIA"
                )
                assert (
                    x["review"]["enough_media"] == x["review"]["can_finish"] == (step == "finish")
                )
                assert set(result["missing_package_ids"]) == missing
                event.update(x)
            tree = output if output.exists() else session / "data"
            members = {p.name: p for p in tree.rglob("*") if p.is_file()}
            for name, inode in previous.items():
                assert (
                    members[name].stat().st_ino == inode and check(members[name]) == expected[name]
                )
            assert all(check(p) == expected[name] for name, p in members.items())
            event["preserved_inodes"] = len(previous)
            event["intact_files"] = len(members)
            lengths = [
                p.stat().st_size for p in (session / "work").glob("*.partial") if p.is_file()
            ]
            event["work_partials"] = len(lengths)
            event["work_partial_bytes"] = sum(lengths)
            if not rc:
                assert event["review"]["partials"] == event["retained_partials"]
                assert event["retained_partials"] == dict(
                    files=event["work_partials"],
                    logical_bytes=event["work_partial_bytes"],
                    complete=True,
                )
                assert not event["metadata_loss"]
            if step == "member":
                assert event["work_partials"] == history[-1]["work_partials"] + 1
                assert event["work_partial_bytes"] - history[-1]["work_partial_bytes"] > 131072
            history.append(event)
            print(
                n, step, event["intact_files"], event["work_partials"], file=sys.stderr, flush=True
            )
            previous = {k: p.stat().st_ino for k, p in members.items()}
        assert {str(p.relative_to(kit)): check(p) for p in kit.rglob("*") if p.is_file()} == audits[
            n
        ]
        bay.rename(root / f"Detached-{n}")
    assert event["work_partials"] == 2 and event["work_partial_bytes"] > 0
    assert not list(output.rglob("*.partial"))
    assert len(list(p for p in output.rglob("*") if p.is_file())) == len(expected) == 9
    assert {p.name: check(p) for p in output.rglob("*") if p.is_file()} == expected
    assert all(len([p for p in output.rglob(f"empty{n}") if p.is_dir()]) == 1 for n in range(3))
    return dict(
        commit=__commit__,
        version=__version__,
        state="PASS",
        encodings=codecs,
        steps=history,
        media_unchanged=True,
        sha256=expected,
        volumes=3,
        empty_directories=3,
        work_partials=event["work_partials"],
        work_partial_bytes=event["work_partial_bytes"],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    if len(sys.argv) > 1:
        if len(sys.argv) != 4 or sys.argv[1] != "--test-step":
            raise SystemExit("Run without arguments")
        child()
    else:
        with TemporaryDirectory() as temp:
            print(json.dumps(exercise(Path(temp).resolve()), indent=2))
