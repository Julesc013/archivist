"""Disposable storage. The three-filesystem control requires Linux. Run with the unpacked portable kit and kit/tests on PYTHONPATH.
Run only from a trusted Archivist build with zstd, LZMA and zlib. Each
step uses a new process and only this fixture's volumes and session.
The initial workspace, sources and staging cease to exist before restore.
"""

import argparse
from contextlib import ExitStack
import hashlib
from itertools import permutations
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


def restore_selected(root, kit, packages, expected, empty):
    """Check an isolated reader with only the current medium attached."""
    with TemporaryDirectory(dir=root) as temp:
        scratch = Path(temp) / "scratch"
        scratch.mkdir()
        output = Path(temp) / "selected"
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "RESTORE.py",
                ".",
                "--scratch",
                str(scratch),
                "--to",
                str(output),
                "--yes",
                *(arg for package in packages for arg in ("--package", package)),
            ],
            cwd=kit,
            text=True,
            capture_output=True,
            timeout=90,
        )
        assert result.returncode == 0, (result.stderr[-900:], result.stdout[-600:])
        assert json.loads(result.stdout)["state"] == "RESTORED_VERIFIED"
        assert {
            str(p.relative_to(output)): check(p) for p in output.rglob("*") if p.is_file()
        } == expected
        assert (output / empty).is_dir() and not list((output / empty).iterdir())


def exercise(root, bases, turn, *, tar_codec="zstd"):
    output = root / "Restored"
    expected, media, ids, audits, history = {}, {}, {}, {}, []
    codecs = ["zip-deflate", "7z-lzma2", tar_codec]
    order = list(permutations(range(3)))[turn]
    stage_record = None
    with ExitStack() as writer:
        origin = Path(writer.enter_context(TemporaryDirectory(dir=root)))
        stages = [Path(writer.enter_context(TemporaryDirectory(dir=b))) / "Stage" for b in bases]
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(origin / "write-settings")
        app = reviewed_app(origin / "Planning")
        snaps, sources, paths, empty = [], [], {}, {}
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
            scan = approved_call(app, "scan", dict(root=str(src), backend="filesystem"))
            snaps.append(scan["snapshot_id"])
            sources.append((scan["source_id"], src, origin / f"offline{n}"))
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
        for _, src, offline in sources:
            src.rename(offline)
        revised = approved_call(app, "revise", dict(plan_id=plan["id"], codec_changes=changes))
        saved = origin / "offline.ap2"
        receipt = approved_call(app, "export", dict(output=str(saved)))
        assert receipt["readback"]
        copy = origin / "Workspace"
        imported = approved_call(app, "import", dict(input=str(saved), output=str(copy)))
        assert imported["state"] == "IMPORTED_UNBOUND"
        app = reviewed_app(copy)
        plans = {row["id"]: row["fingerprint"] for row in app.call("plans")}
        assert plans == {row["id"]: row["fingerprint"] for row in (plan, revised)}
        for source_id, src, offline in sources:
            offline.rename(src)
            approved_call(app, "bind", dict(source_id=source_id, root=str(src)))
        listing = app.call("packages", dict(plan_id=revised["id"]))
        groups = listing["packages"]
        for n, (_, src, _) in enumerate(sources):
            namespace = next(
                x["namespace"] for x in listing["sources"] if x["snapshot_id"] == snaps[n]
            )
            paths[n] = {
                str(Path(namespace) / p.relative_to(src)): expected[p.name]
                for p in src.rglob("*")
                if p.is_file()
            }
            empty[n] = Path(namespace) / f"empty{n}"
        if stages:
            from staging_turns import stage

            bundles, placements, stage_record = stage(app, origin, stages, revised["id"], groups)
            app = reviewed_app(origin / "Workspace")
        for n, snap in enumerate(snaps):
            ids[n] = sorted(p["id"] for p in groups if p["snapshot_id"] == snap)
            assert any(
                p["codec"] == codecs[n] for p in groups if p["id"] in ids[n] and p["kind"] == "data"
            )
            if stages:
                bundle = next(
                    b for p, b in zip(placements, bundles) if sorted(p["packages"]) == ids[n]
                )
                start = next(i for i, b in enumerate(bases) if b in bundle.parents)
                volume = bases[(start + 1 + turn % 2) % 3] / f"Bay-{n}"
                assert volume.parent.stat().st_dev != bundle.stat().st_dev
                stage_record["transfers"].append(
                    dict(
                        codec=codecs[n],
                        source=bundle.stat().st_dev,
                        target=volume.parent.stat().st_dev,
                    )
                )
            else:
                built = approved_call(
                    app,
                    "build",
                    dict(plan_id=revised["id"], packages=ids[n], output=str(origin / f"Stage-{n}")),
                )
                assert built["state"] == "PARTIAL_PLAN"
                bundle = Path(built["path"])
                volume = root / f"Bay-{n}"
            disk = approved_call(app, "destination", dict(path=str(volume), label=f"Location {n}"))
            replica = approved_call(app, "copy", dict(bundle=str(bundle), destination=disk["id"]))
            assert replica["state"] == "COPY_READBACK"
            kit = Path(replica["path"])
            media[n] = (volume.parent, kit.relative_to(volume))
            audits[n] = {str(p.relative_to(kit)): check(p) for p in kit.rglob("*") if p.is_file()}
            volume.rename(volume.parent / f"Offline-{n}")
    assert not origin.exists() and not any(p.exists() for p in stages)
    session = None
    previous = {}
    missing = {package for volume in ids.values() for package in volume}
    # Each turn presents exactly one medium to the reader. Interruption
    # points 61 and 62 fall inside a member and after package verification.
    # Points 63 and 64 bracket publication of the complete output.
    for n, steps in [
        (order[0], ["wait"]),
        (order[1], ["member", "verified", "wait"]),
        (order[2], ["member", "verified", "before", "after", "finish"]),
    ]:
        parent, relative = media[n]
        bay = parent / "Mounted"
        (parent / f"Offline-{n}").rename(bay)
        missing.difference_update(ids[n])
        kit = bay / relative
        restore_selected(root, kit, ids[n], paths[n], empty[n])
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
            fragments = [p.stat() for p in (session / "work").glob("*.partial") if p.is_file()]
            blocks = [getattr(item, "st_blocks", None) for item in fragments]
            event["work_partials"] = len(fragments)
            event["work_partial_bytes"] = sum(item.st_size for item in fragments)
            event["work_allocated_bytes"] = None if None in blocks else sum(blocks) * 512
            if not rc:
                assert event["review"]["partials"] == event["retained_partials"]
                assert event["retained_partials"] == dict(
                    files=event["work_partials"],
                    logical_bytes=event["work_partial_bytes"],
                    allocated_bytes=event["work_allocated_bytes"],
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
        bay.rename(parent / f"Detached-{n}")
    assert event["work_partials"] == 2 and event["work_partial_bytes"] > 0
    assert not list(output.rglob("*.partial"))
    assert len(list(p for p in output.rglob("*") if p.is_file())) == len(expected) == 9
    assert {p.name: check(p) for p in output.rglob("*") if p.is_file()} == expected
    assert {str(p.relative_to(output)): check(p) for p in output.rglob("*") if p.is_file()} == {
        name: value for group in paths.values() for name, value in group.items()
    }
    assert all(
        (output / path).is_dir() and not list((output / path).iterdir()) for path in empty.values()
    )
    return dict(
        commit=__commit__,
        version=__version__,
        state="PASS",
        encodings=codecs,
        steps=history,
        media_unchanged=True,
        offline_project=receipt["format"],
        standalone_restores=len(media),
        staging_removed=not origin.exists() and not any(p.exists() for p in stages),
        output_partials=len(list(output.rglob("*.partial"))),
        sha256=expected,
        volumes=3,
        order=order,
        staging=stage_record,
        empty_directories=3,
        work_partials=event["work_partials"],
        work_partial_bytes=event["work_partial_bytes"],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    if len(sys.argv) == 4 and sys.argv[1] == "--test-step":
        child()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument(
            "--three-filesystems",
            action="store_true",
            help="Stage across separate devices at cwd, /tmp and /dev/shm, then rotate copies",
        )
        parser.add_argument(
            "--order",
            type=int,
            choices=range(6),
            default=4,
            help="Choose one of the six permutations for recovery",
        )
        args = parser.parse_args()
        with ExitStack() as stack:
            bases = []
            if args.three_filesystems:
                bases = [
                    Path(stack.enter_context(TemporaryDirectory(dir=mount))).resolve()
                    for mount in (Path.cwd(), Path("/tmp"), Path("/dev/shm"))
                ]
                if len({b.stat().st_dev for b in bases}) != 3:
                    raise SystemExit("Require distinct filesystems at cwd, /tmp and /dev/shm")
            root = Path(
                stack.enter_context(TemporaryDirectory(dir=bases[0] if bases else None))
            ).resolve()
            print(json.dumps(exercise(root, bases, args.order), indent=2))
