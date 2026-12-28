"""Exercise the extracted kit with disposable, separately mounted Linux filesystems.

Run python3 -IB review/scale/portable_media.py EXTRACTED_KIT. Requires bwrap
and unprivileged user namespaces. No existing volume is a test target.
Each swap starts a fresh process with only the specified test media visible.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROLES = {
    "turns": ("system", "source", "staging", "first", "buffer", "second", "restore"),
    "fleet": ("system", "photos", "docs", "stage1", "stage2", "vault1", "vault2", "restore"),
    "shuttle": ("system", "source", "staging", "first", "second", "restore"),
}
DRIVER = str(Path(__file__).resolve())
BUFFER_BYTES = 10 << 20


def child(kit, mode, base):
    return [sys.executable, "-IB", DRIVER, str(kit), mode, str(base)]


def isolated(kit, base, mode, views=None, writable=()):
    command = [
        "bwrap",
        "--unshare-user",
        "--ro-bind",
        "/",
        "/",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        str(64 << 20),
        "--tmpfs",
        str(base),
    ]
    if views is None:
        for role in ROLES[mode]:
            root = str(base / role)
            command += ["--dir", root, "--size", str(256 << 20), "--tmpfs", root]
    else:
        for view, role in views.items():
            command += [
                "--bind" if view in writable else "--ro-bind",
                str(base / role),
                str(base / view),
            ]
    if mode.startswith("cycle:"):
        # One anonymous filesystem per cycle. Nothing in the application
        # removes a copy. The mount disappears with this test namespace.
        command += ["--size", str(BUFFER_BYTES), "--tmpfs", str(base / "buffer")]
    command += ["--", *child(kit, mode, base)]
    result = subprocess.run(
        command,
        env=dict(os.environ, TMPDIR=str(base), ARCHIVIST_CONFIG_HOME=str(base / "system/cfg")),
        timeout=240,
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError(mode + ": " + result.stderr.decode(errors="replace")[-3500:])
    return json.loads(result.stdout)


def tree(root, prefix=()):
    """Use relative names as well as contents. Include empty directories."""
    rows = []
    for item in root.rglob("*"):
        assert not item.is_symlink()
        relative = Path(*prefix, item.relative_to(root)).as_posix()
        if item.is_dir():
            rows.append([relative + "/", 0, ""])
            continue
        digest = hashlib.sha256()
        with item.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        rows.append([relative, item.stat().st_size, digest.hexdigest()])
    return sorted(rows)


def payload(rows):
    return [row for row in rows if not row[0].endswith("/")]


def swap(kit, base):
    def run(phase, writable, **views):
        return isolated(kit, base, phase, views, writable)

    source, buffer = base / "source", base / "buffer"
    folder = source / "docs"
    folder.mkdir()
    (folder / "empty").mkdir()
    (folder / "blank.txt").touch()
    (folder / "café.bin").write_bytes(hashlib.shake_128(b"payload").digest(2**20 + 13))
    (folder / "notes.txt").write_text("Changing disks at the same path.\n" * 4000)
    original_source = tree(source)
    a = run(
        "first",
        ["system", "staging", "slot"],
        source="source",
        system="system",
        staging="staging",
        slot="first",
    )
    assert tree(source) == original_source
    original = tree(base / "first")
    b = run("buffer", ["system", "buffer"], system="system", slot="first", buffer="buffer")
    assert tree(base / "first") == original
    retained = tree(buffer)
    c = run("second", ["system", "slot"], system="system", slot="second", buffer="buffer")
    assert tree(buffer) == retained
    assert a["slot_device"] == b["slot_device"] != c["slot_device"]
    assert a["copy"] != c["copy"] and a["catalogue"] == b["catalogue"] == c["catalogue"]
    d = run("read", ["restore"], slot="second", restore="restore")
    name = "docs-" + a["snapshot"][-8:]
    expected = [[name + "/", 0, ""]] + tree(folder, (name,))
    assert d["entries"] == sorted(expected), (expected, d)
    assert all(row["state"] == "COPY_READBACK" for row in (a, b, c))
    return dict(
        commit=a["commit"],
        steps=[a, b, c, d],
        source_unchanged=True,
        first_unchanged=True,
        buffer_unchanged=True,
        matched_entries=len(expected),
    )


def shuttle(kit, base):
    """Fit one data package with its directory metadata into each temporary buffer."""
    source = base / "source/docs"
    source.mkdir()
    (source / "empty").mkdir()
    for i in range(3):
        (source / f"{i}.bin").write_bytes(hashlib.shake_128(bytes([i])).digest(4 << 20))
    before = tree(source)
    first = isolated(
        kit,
        base,
        "packages",
        dict(source="source", system="system", staging="staging", slot="first"),
        ("system", "staging", "slot"),
    )
    assert tree(source) == before and len(first["data"]) == 3
    original = tree(base / "first")
    cycles = []
    for package in first["data"]:
        result = isolated(
            kit,
            base,
            "cycle:" + package + ":" + first["copy"],
            dict(system="system", first="first", second="second", restore="restore"),
            ("system", "second", "restore"),
        )
        assert tree(source) == before and tree(base / "first") == original
        cycles.append(result)
    # Copies of directory metadata may overlap. Every file must occur exactly
    # once and the union must include the source's empty directory.
    namespace = "docs-" + first["snapshot"][-8:]
    expected = [[namespace + "/", 0, ""]] + tree(source, (namespace,))
    read = isolated(kit, base, "read-all", dict(slot="second", restore="restore"), ("restore",))
    assert read["sets"] == len(cycles)
    assert sorted(payload(read["entries"])) == sorted(payload(expected))
    assert {tuple(e) for e in read["entries"]} == {tuple(e) for e in expected}
    return dict(
        commit=first["commit"],
        buffer_bytes=BUFFER_BYTES,
        cycles=cycles,
        files=len(payload(expected)),
        source_unchanged=True,
        first_unchanged=True,
    )


def cycle(kit, base, package, source_id):
    """Expose only one of the two disks to the writer, swapping it at the same path."""
    assert not (base / "staging").exists() and not (base / "source").exists()
    stats = os.statvfs(base / "buffer")
    assert stats.f_blocks * stats.f_frsize == BUFFER_BYTES
    filled = isolated(
        kit,
        base,
        "fill:" + package + ":" + source_id,
        dict(system="system", slot="first", buffer="buffer"),
        ("system", "buffer"),
    )
    kept = tree(base / "buffer")
    written = isolated(
        kit,
        base,
        "drain:" + filled["copy"],
        dict(system="system", slot="second", buffer="buffer"),
        ("system", "slot"),
    )
    assert tree(base / "buffer") == kept
    assert filled["slot_device"] != written["slot_device"]
    assert filled["catalogue"] == written["catalogue"]
    assert filled["state"] == written["state"] == "COPY_READBACK"
    # Recover the new set before the ephemeral buffer is released.
    read = isolated(
        kit,
        base,
        "read:" + written["catalogue"],
        dict(slot="second", restore="restore"),
        ("restore",),
    )
    assert read["sets"] == 1 and len(payload(read["entries"])) == 1
    return dict(
        package=package,
        required=filled["required"],
        full_refused=filled["refused"],
        catalogue=written["catalogue"],
        readbacks=2,
        standalone="RESTORED_VERIFIED",
    )


def standalone(root, scratch, dest):
    result = subprocess.run(
        [
            sys.executable,
            "-ISB",
            "RESTORE.py",
            ".",
            "--scratch",
            str(scratch),
            "--to",
            str(dest),
            "--yes",
        ],
        cwd=root,
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-800:]
    assert json.loads(result.stdout)["state"] == "RESTORED_VERIFIED"
    assert not list(scratch.iterdir())
    return tree(dest)


def turn(kit, base, mode):
    system, source, staging, bay, buffer, restored = [
        base / k for k in ("system", "source", "staging", "slot", "buffer", "restore")
    ]
    assert bay.is_mount()
    if mode in ("read", "read-all") or mode.startswith("read:"):
        assert not any(p.exists() for p in [staging, source, buffer, system, base / "first"])
        scratch = restored / "scratch"
        scratch.mkdir(exist_ok=True)
        entries, sets = [], 0
        for reader in bay.rglob("RESTORE.py"):
            digest = hashlib.sha256((reader.parent / "ARCHIVE.json").read_bytes()).hexdigest()
            if mode.startswith("read:") and digest != mode.split(":")[1]:
                continue
            output = restored / (("combined-" if mode == "read-all" else "single-") + digest[:16])
            entries.extend(standalone(reader.parent, scratch, output))
            sets += 1
        assert sets > 0 and (mode == "read-all" or sets == 1)
        return dict(
            phase=mode, sets=sets, entries=entries, state="RESTORED_VERIFIED", retained_scratch=0
        )

    from archivist import __commit__
    from archivist.util import Problem
    from approval_helpers import approved_call, reviewed_app

    app = reviewed_app(system / "control")

    def run(action, **kw):
        return approved_call(app, action, kw)

    def disk(where, label):
        return run("destination", path=str(where / "media"), label=label, media_id=label)["id"]

    extra = {}
    if mode in ("first", "packages"):
        snap = run(
            "scan", root=str(source / "docs"), hash_files=True, backend="filesystem", label="docs"
        )
        policy = {"codec": "gzip", "level": 3}
        if mode == "packages":
            policy = dict(codec="none", minimum=0, target=4 << 20, maximum=5 << 20)
        plan = run("plan", snapshots=[snap["snapshot_id"]], policy=policy)
        if mode == "packages":
            rows = app.call("packages", {"plan_id": plan["id"]})["packages"]
            extra["data"] = [r["id"] for r in rows if r["kind"] == "data"]
        stage = run("build", plan_id=plan["id"], output=str(staging / "set"))
        copy = run("copy", bundle=stage["path"], destination=disk(bay, "FIRST"))
    elif mode.startswith("fill:"):
        from archivist import recovery

        assert not staging.exists() and not source.exists()
        _, package, source_id = mode.split(":")
        first = next(r for r in app.call("replicas") if r["id"] == source_id)
        assert bay in Path(first["path"]).parents and first["readback_recorded"]
        args = dict(
            bundle=first["path"], source_replica_id=first["id"], destination=disk(buffer, "BUFFER")
        )
        try:
            app.call("preflight_copy", args)
            raise AssertionError("Whole set fit a smaller buffer")
        except Problem as error:
            assert error.code == "DEST_SPACE", error
            extra["refused"] = error.code
        _, index, _ = recovery.inspect(first["path"])
        _, metadata = recovery.directory_dependencies(index)
        args["packages"] = [package, *metadata]
        review = app.call("preflight_copy", args)
        assert review["metadata_completeness"] == "complete"
        assert 0 < review["estimated_additional_bytes"] <= BUFFER_BYTES
        extra["required"] = review["estimated_additional_bytes"]
        copy = run("copy", **args)
    elif mode.startswith("drain:"):
        assert not staging.exists() and not source.exists()
        temp = next(r for r in app.call("replicas") if r["id"] == mode.split(":")[1])
        copy = run(
            "copy",
            bundle=temp["path"],
            source_replica_id=temp["id"],
            destination=disk(bay, "SECOND"),
        )
    elif mode == "buffer":
        assert not staging.exists() and not source.exists()
        first = app.call("replicas")[0]
        copy = run(
            "copy",
            bundle=first["path"],
            source_replica_id=first["id"],
            destination=disk(buffer, "BUFFER"),
        )
    elif mode == "second":
        assert not staging.exists() and not source.exists()
        (first,) = [r for r in app.call("replicas") if bay in Path(r["path"]).parents]
        (temp,) = [r for r in app.call("replicas") if buffer in Path(r["path"]).parents]
        target = disk(bay, "SECOND")
        original_path = Path(first["path"])
        assert original_path.parent == bay / "media" / "AP20-archives"
        refusal = []
        for placeholder in (False, True):
            if placeholder:
                original_path.mkdir(parents=True)
            try:
                app.call(
                    "preflight_copy",
                    dict(bundle=first["path"], source_replica_id=first["id"], destination=target),
                )
                raise AssertionError("A different disk satisfied the original source")
            except Problem as error:
                refusal.append(error.code)
            if placeholder:
                original_path.rmdir()
                original_path.parent.rmdir()
            assert not (bay / "media" / "AP20-archives").exists()
        assert refusal == ["MISSING_PATH", "REPLICA_MEDIA_CHANGED"], refusal
        copy = run("copy", bundle=temp["path"], source_replica_id=temp["id"], destination=target)
    else:
        raise AssertionError(mode)
    return dict(
        phase=mode,
        commit=__commit__,
        slot_device=bay.stat().st_dev,
        copy=copy["replica_id"],
        catalogue=copy["verification"]["catalogue_sha256"],
        state=copy["state"],
        snapshot=snap["snapshot_id"] if mode in ("first", "packages") else None,
        **extra,
        previous_source_refused=refusal if mode == "second" else None,
    )


def split(kit, base, mode):
    from archivist import __commit__, batches
    from approval_helpers import approved_call, reviewed_app
    from archivist.store import Store

    work = base / "system" / "work"
    app = reviewed_app(work)
    if mode == "stop":
        original = batches.destinations.copy

        def after_first_commit(*args, **kwargs):
            original(*args, **kwargs)
            os._exit(91)

        batches.destinations.copy = after_first_commit
        app.call("batch_copy", json.loads((base / "approved.json").read_bytes()))
        raise AssertionError("No completed copy")
    assert mode == "fleet"

    def cli(*args):
        child = subprocess.run(
            [
                sys.executable,
                "-B",
                str(kit / "archivist.py"),
                "--workspace",
                str(work),
                "--quiet",
                "--yes",
                "--json",
                *map(str, args),
            ],
            cwd=base,
            capture_output=True,
            timeout=60,
        )
        assert not child.returncode, (args, child.stderr[-480:], child.stdout[-320:])
        return json.loads(child.stdout)

    def register(role, capacity=None):
        return approved_call(
            app, "destination", dict(path=str(base / role / "media"), label=role, capacity=capacity)
        )["id"]

    out = dict(commit=__commit__)
    original_files, scans, sources = [], [], []
    for role in ("photos", "docs"):
        folder = base / role / "import"
        folder.mkdir()
        (folder / "empty").mkdir()
        (folder / "café.bin").write_bytes(hashlib.shake_128(role.encode()).digest(131071))
        (folder / "zero").touch()
        scan = approved_call(app, "scan", dict(root=str(folder), label=role, hash_files=True))
        namespace = role + "-" + scan["snapshot_id"][-8:]
        original_files += [[namespace + "/", 0, ""]] + tree(folder, (namespace,))
        scans.append(scan["snapshot_id"])
        sources.append(folder)
        folder.rename(folder.with_name("offline"))
    first = approved_call(app, "plan", dict(snapshots=scans, policy=dict(codec="none")))
    data = [
        r for r in app.call("packages", {"plan_id": first["id"]})["packages"] if r["kind"] == "data"
    ]
    assert len(data) == 2
    plan = approved_call(
        app,
        "revise",
        dict(plan_id=first["id"], codec_changes={data[0]["id"]: dict(codec="gzip", level=4)}),
    )
    assert plan["fingerprint"] != first["fingerprint"] and plan["counts"]["exact_once"]
    old = app.call("packages", dict(plan_id=first["id"]))
    assert old["plan"]["fingerprint"] == first["fingerprint"]
    assert all(r["codec"] == "none" for r in old["packages"] if r["kind"] == "data")
    out["offline_edit"] = True

    stages = [register("stage1"), register("stage2")]
    pool = app.call(
        "staging_pool_save",
        dict(label="Two staging disks", members=[dict(destination_id=d) for d in stages]),
    )
    request = dict(
        pool_id=pool["id"],
        plan_id=plan["id"],
        assignments=[[r["id"], d] for r, d in zip(data, stages)],
    )
    for src in sources:
        src.with_name("offline").rename(src)
    built = approved_call(app, "staging_build", request)
    assert len(built["sets"]) == 2 and built["state"] == "VERIFIED"
    out["staged_sets"] = 2
    for src in sources:
        src.rename(src.with_name("offline"))
    targets = [register("vault1"), register("vault2")]
    media = [dict(destination_id=d) for d in targets]
    fit_args = dict(plan_id=plan["id"], media=media)
    unbounded = app.call("collection_allocate", fit_args)
    first_disk = unbounded["media"][0]["copy_groups"]
    assert len(first_disk) == 2
    # Give the first medium enough room for exactly the larger measured set.
    cap = max(g["required_bytes"] for g in first_disk)
    assert register("vault1", cap) == targets[0]
    offline = base / "stage2" / "media"
    offline.rename(offline.with_name("out"))
    incomplete = app.call("freeze_allocation", dict(fit_args, collection=True))
    assert incomplete["unallocated_count"] and not incomplete["batch_copies"]
    offline.with_name("out").rename(offline)
    out["refused_partial_proposal"] = True
    labels = base / "media.json"
    labels.write_text(json.dumps(media))
    fit = cli("allocate-collection", plan["id"], "--media", labels, "--freeze-selections")
    assert [m["destination_id"] for m in fit["media"]] == targets
    assert [len(m["copy_groups"]) for m in fit["media"]] == [1, 1]
    assert not fit["unallocated_count"]
    out["allocation_bytes"] = [m["used"] for m in fit["media"]]
    proposal = base / "fit.json"
    proposal.write_text(json.dumps(fit))
    batch = cli("batch", "plan", "--copies", proposal)
    intent = dict(manifest=batch["manifest"])
    assert not app.call("replicas")
    review = app.call("preflight_batch_copy", intent)
    assert review["ready"] == 2
    (base / "approved.json").write_text(json.dumps(dict(intent, approval=review["approval"])))
    proc = subprocess.run(child(kit, "stop", base), timeout=60)
    assert proc.returncode == 91, proc.returncode
    batch_args = dict(batch_id=batch["batch_id"])
    stopped = app.call("batch", batch_args)
    assert stopped["needs_reconciliation"]
    with Store(work) as store:
        original = store.rows("SELECT * FROM replicas")
    assert len(original) == 1
    kept = Path(original[0]["path"])
    identity = (kept.stat().st_ino, tree(kept))
    resumed = cli("batch", "copy", "--batch-id", batch["batch_id"])
    assert resumed["state"] == "COMPLETE"
    ids = [item["result"]["replica_id"] for item in resumed["items"]]
    assert len(set(ids)) == 2 and original[0]["id"] in ids
    assert (kept.stat().st_ino, tree(kept)) == identity
    copies = app.call("replicas")
    assert len(copies) == 2 and all(r["readback_recorded"] for r in copies)
    out["replicas_after_stop"] = 1
    out["replicas_after_resume"] = len(copies)
    out["first_copy_unchanged"] = True
    paths = [r["path"] for r in copies]
    for name in ("stage1", "stage2"):
        (base / name / "media").rename(base / name / "absent")
    work.rename(work.with_name("absent"))
    scratch = base / "scratch"
    scratch.mkdir()
    restored = []
    for i, root in enumerate(paths):
        output = base / "restore" / ("individual" + str(i))
        restored += payload(standalone(root, scratch, output))
    assert sorted(restored) == sorted(payload(original_files))
    out["standalone_files_matched"] = len(restored)
    fresh = reviewed_app(base / "system" / "new")
    allfiles = base / "restore" / "together"
    args = dict(output=str(allfiles), bundles=paths[::-1])
    assert not fresh.call("preflight_collection_restore", dict(args, bundles=paths[:1]))[
        "can_complete"
    ]
    full = approved_call(fresh, "collection_restore", args)
    assert full["state"] == "RESTORED_VERIFIED" and full["scope"] == "COMPLETE_PLAN"
    assert tree(allfiles) == sorted(original_files)
    assert sum(1 for p in allfiles.rglob("empty") if p.is_dir()) == 2
    out.update(combined_recovery=full["state"], empty_directories=2)
    return out


def main():
    if not __debug__ or len(sys.argv) not in (2, 4):
        raise SystemExit("Run python3 -IB portable_media.py EXTRACTED_KIT")
    kit = Path(sys.argv[1]).resolve(strict=True)
    if not (kit / "archivist.py").is_file():
        raise SystemExit("Expected a directory containing archivist.py")
    if len(sys.argv) == 2:
        reports = {}
        for scenario in ROLES:
            with tempfile.TemporaryDirectory(prefix="archivist-volumes-") as tmp:
                reports[scenario] = isolated(kit, Path(tmp), scenario)
            assert not Path(tmp).exists()
        assert len({report["commit"] for report in reports.values()}) == 1
        return dict(python=sys.version, state="PASS", removed=True, **reports)

    mode, base = sys.argv[2], Path(sys.argv[3])
    assert base.name.startswith("archivist-volumes-") and base.is_mount()
    assert os.statvfs("/").f_flag & os.ST_RDONLY
    sys.path[:0] = [str(kit), str(kit / "tests")]
    if mode in ROLES:
        roots = [base / role for role in ROLES[mode]]
        assert all(root.is_mount() and not list(root.iterdir()) for root in roots)
        assert len({root.stat().st_dev for root in roots}) == len(roots)
        if mode == "fleet":
            report = split(kit, base, mode)
        else:
            report = (swap if mode == "turns" else shuttle)(kit, base)
        return dict(distinct_volumes=len(roots), **report)
    if mode.startswith("cycle:"):
        return cycle(kit, base, *mode.split(":")[1:])
    if mode == "stop":
        return split(kit, base, mode)
    return turn(kit, base, mode)


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
