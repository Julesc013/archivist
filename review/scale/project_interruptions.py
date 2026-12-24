"""Run with the extracted app as cwd. Pass the path to that revision's tests directory.
All write targets and crash processes are confined to the disposable fixture.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import platform
import zipfile
import sqlite3
import shutil
from pathlib import Path

if not __debug__:
    raise SystemExit("Run without -O to enable qualification assertions")
if len(sys.argv) < 2:
    raise SystemExit(__doc__)
sys.path.insert(0, str(Path.cwd()))
sys.path.append(sys.argv[1])
from archivist import __version__, evidence, recovery
from archivist.progress import Progress
from approval_helpers import reviewed_app, approved_call

assert Path(evidence.__file__).resolve().parent == Path.cwd() / "source"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def listing(root):
    return {str(p.relative_to(root)): sha(p) if p.is_file() else None for p in root.rglob("*")}


def force():
    os._exit(87)


class Breakpoint(Progress):
    def update(self, done, path=""):
        super().update(done, path)
        if done > 0 and (
            (boundary == "backup" and path == "SQLite snapshot")
            or (boundary == "compression" and self.name == "Compress evidence")
            or (boundary == "verification" and self.name == "Check compressed project")
            or (boundary == "hash" and self.name == "Hash compressed project")
            or (boundary == "expand" and self.name == "Import evidence")
        ):
            force()


def child(root, boundary, mode):
    work = root / boundary
    app = reviewed_app(work / "control")
    with recovery.scratch_scope(work / "control"):
        if mode == "scratch":
            # Force the scratch branch without creating millions of files.
            evidence.AUTO_RAM_IMAGE_BYTES = 0
        original = evidence.publish_new

        def edge(src, dest):
            if boundary.endswith("-before"):
                force()
            original(src, dest)
            if boundary.endswith("-after"):
                force()

        evidence.publish_new = edge
        if boundary.startswith("import") or boundary == "expand":
            approved_call(
                app,
                "import",
                dict(input=str(root / "seed.ap2"), output=str(work / "imported")),
                Breakpoint(),
            )
        else:
            first = app.call(
                "ram_plan", dict(root=str(root / "input"), retain=True, policy={"codec": "none"})
            )
            assert first["database_bytes"] > 2 * 1024**2
            second = app.call(
                "ram_plan",
                dict(project=first["project"], policy={"group_depth": 5, "target_slack": 15}),
            )
            assert second["proposals"] == 2
            approved_call(
                app,
                "export",
                dict(
                    project=second["project"],
                    output=str(work / "saved.ap2"),
                    no_disk_scratch=(mode == "memory"),
                ),
                Breakpoint(),
            )
    raise ValueError("Boundary not reached")


if len(sys.argv) > 2:
    root = Path(sys.argv[2])
    boundary = sys.argv[3]
    child(root, boundary, sys.argv[4])

out = {
    "product_version": __version__,
    "system": platform.platform(),
    "python": platform.python_version(),
    "sqlite": sqlite3.sqlite_version,
    "abrupt_exit": 87,
    "scratch_threshold_overridden_only_for_small_fixture": True,
    "observations": [],
}
with tempfile.TemporaryDirectory(prefix="archivist-owned-") as d:
    root = Path(d).resolve()
    src = root / "input"
    src.mkdir()
    for j in range(10):
        sub = src / "日本語" / ("part-" + str(j)) / "inner" / "file group"
        sub.mkdir(parents=True)
        for i in range(1400):
            (sub / ("test-%s-%04d.txt" % (j, i))).write_bytes((str(i) + str(j)).encode())
    (src / "empty").mkdir()
    (src / "nothing").touch()
    truth = listing(src)
    out["files"] = sum(v is not None for v in truth.values())
    app = reviewed_app(root / "bootstrap")
    with recovery.scratch_scope(root / "bootstrap"):
        orig = app.call(
            "ram_plan", dict(root=str(src), retain=True, policy=dict(codec="none", group_depth=4))
        )
        proposal = app.call(
            "ram_plan", dict(project=orig["project"], policy=dict(group_depth=2, target_slack=10))
        )
        saved = approved_call(
            app,
            "export",
            dict(project=proposal["project"], output=str(root / "seed.ap2"), no_disk_scratch=True),
        )
        assert saved["readback"] and saved["proposals"] == 2
        with zipfile.ZipFile(root / "seed.ap2") as z:
            assert evidence.project_header(z)["format"] == "AP2Workspace/10"
        app.call("ram_discard", dict(project=proposal["project"]))
        seed = sha(root / "seed.ap2")
        out["seed_bytes"] = (root / "seed.ap2").stat().st_size
    for boundary, mode in [
        ("backup", "scratch"),
        ("compression", "memory"),
        ("verification", "memory"),
        ("hash", "memory"),
        ("export-before", "memory"),
        ("export-after", "memory"),
        ("expand", "import"),
        ("import-before", "import"),
        ("import-after", "import"),
    ]:
        w = root / boundary
        w.mkdir()
        child_result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(Path(__file__).resolve()),
                sys.argv[1],
                str(root),
                boundary,
                mode,
            ],
            timeout=120,
        )
        assert child_result.returncode == 87, (boundary, child_result.returncode)
        final = w / ("imported" if mode == "import" else "saved.ap2")
        assert final.exists() == boundary.endswith("-after")
        assert sha(root / "seed.ap2") == seed
        item = {
            "boundary": boundary,
            "mode": mode,
            "exit": child_result.returncode,
            "published": final.exists(),
            "partial_bytes": sum(
                p.stat().st_size
                if p.is_file()
                else sum(k.stat().st_size for k in p.rglob("*") if k.is_file())
                for p in w.glob(".*.partial-*")
            ),
            "scratch_bytes": sum(
                p.stat().st_size
                for p in w.rglob("*")
                if p.is_file() and any(part.startswith(".ap20-export-") for part in p.parts)
            ),
        }
        reopened = reviewed_app(w / "control")
        assert not reopened.call("ram_current")["retained"]
        item["ram_retained_after_restart"] = False
        if final.exists():
            if mode != "import":
                with zipfile.ZipFile(final) as z:
                    assert z.testzip() is None
                    assert (
                        hashlib.sha256(z.read("workspace.sqlite")).hexdigest()
                        == json.loads(z.read("FORMAT.json"))["sha256"]
                    )
                approved_call(
                    reopened, "import", dict(input=str(final), output=str(w / "imported"))
                )
            check = reviewed_app(w / "imported")
            assert len(check.call("plans")) == 2 and len(check.call("scans")) == 1
            item.update(plans=2, observations=1)
        out["observations"].append(item)
        print(item, file=sys.stderr, flush=True)
    assert listing(src) == truth
    assert sha(root / "seed.ap2") == seed
    # Import the verified earlier save after all interruptions, rebind and build.
    with recovery.scratch_scope(root / "bootstrap"):
        imported = approved_call(
            app,
            "import",
            dict(input=str(root / "seed.ap2"), output=str(root / "restored-control")),
        )
        assert imported["state"] == "IMPORTED_UNBOUND"
    other = reviewed_app(root / "restored-control")
    with recovery.scratch_scope(root / "restored-control"):
        assert len(other.call("plans")) == 2
        approved_call(other, "bind", dict(source_id=orig["scan"]["source_id"], root=str(src)))
        built = approved_call(
            other, "build", dict(plan_id=proposal["project"], output=str(root / "stage"))
        )
        namespace = other.call("packages", {"plan_id": proposal["project"]})["sources"][0][
            "namespace"
        ]
        archive = Path(built["path"])
    replica = root / "replica"
    shutil.copytree(archive, replica)
    assert listing(replica) == listing(archive)
    for p in [src, root / "restored-control", root / "bootstrap", archive, root / "seed.ap2"]:
        p.rename(root / ("offline-" + p.name))
    (root / "scratch").mkdir()
    res = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "RESTORE.py",
            ".",
            "--scratch",
            str(root / "scratch"),
            "--to",
            str(root / "recovered"),
            "--yes",
        ],
        cwd=replica,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert res.returncode == 0, res.stderr[-2000:]
    assert json.loads(res.stdout)["state"] == "RESTORED_VERIFIED"
    recovered = listing(root / "recovered" / namespace)
    assert recovered == truth
    out.update(
        replica="independent filesystem copy on same virtual host",
        source_unchanged=True,
        original_project_unchanged=True,
        restored_entries_including_directories=len(recovered),
        standalone_result="RESTORED_VERIFIED",
        all_paths_and_sha256_equal=True,
    )
out["temporary_tree_removed"] = not root.exists()
print(json.dumps(out, indent=2))
