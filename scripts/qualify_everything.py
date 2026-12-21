#!/usr/bin/env python3
"""Qualify live Everything IPC using only an isolated folder-indexed fixture."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, recovery
from archivist.compat import platform_description
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.store import Store
from archivist.util import Problem


def qualify(everything, es):
    if os.name != "nt":
        raise RuntimeError("Live Everything qualification requires Windows")
    checks = []
    instance = "archivist-ci-" + uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix="archivist-everything-") as temporary:
        base = Path(temporary)
        source = base / "source"
        source.mkdir()
        contents = {
            "sentinel.txt": b"isolated folder index",
            "Project A/notes.txt": b"project A" * 37,
            "Project B/Données.txt": "UTF-8 café".encode("utf-8"),
            "Project A/zero.bin": b"",
        }
        for name, data in contents.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (source / "Empty directory").mkdir()
        config = base / "Everything.ini"
        config.write_text(
            "[Everything]\napp_data=0\nrun_as_admin=0\nindex_as_admin=0\n"
            "allow_everything_service=0\nallow_plugins=0\n",
            encoding="utf-8",
        )
        argv = [
            str(everything),
            "-instance",
            instance,
            "-config",
            str(config),
            "-db",
            str(base / "index.db"),
            "-startup",
            "-no-auto-index",
            "-folders",
            str(source),
        ]
        process = subprocess.Popen(
            argv, cwd=base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            deadline = time.monotonic() + 120
            version = None
            while time.monotonic() < deadline:
                answer = subprocess.run(
                    [str(es), "-instance", instance, "-timeout", "1000", "-get-everything-version"],
                    capture_output=True,
                    timeout=5,
                    text=True,
                    errors="replace",
                )
                if answer.returncode == 0 and answer.stdout.strip().startswith("1.5."):
                    version = answer.stdout.strip()
                    listing = subprocess.run(
                        [
                            str(es),
                            "-instance",
                            instance,
                            "-timeout",
                            "1000",
                            "-path",
                            str(source),
                            "sentinel.txt",
                        ],
                        capture_output=True,
                        timeout=5,
                        text=True,
                        errors="replace",
                    )
                    if listing.returncode == 0 and "sentinel.txt" in listing.stdout:
                        break
                time.sleep(0.25)
            else:
                raise RuntimeError("Isolated Everything instance did not index the fixture")
            checks.append("live named instance and explicit folder index")
            workspace = base / "workspace"
            app = Application(
                workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
            )
            scan = approved_call(
                app,
                "scan",
                {
                    "root": str(source),
                    "backend": "everything",
                    "es": str(es),
                    "instance": instance,
                    "timeout": 120,
                },
            )
            assert scan["counts"]["eligible_files"] == len(contents), scan
            with Store(
                app.workspace,
                workspace_approval=Application.review_workspace(app.workspace)["approval"],
            ) as store:
                observation = store.need("snapshots", scan["snapshot_id"])
                provenance = json.loads(observation["provenance"])
                assert provenance.get("live_ipc") is True, provenance
                observed = {
                    store.path(row["id"]): row["size"]
                    for row in store.rows(
                        "SELECT id,size FROM observed_nodes WHERE snapshot_id=? AND kind='file' AND eligible=1",
                        (scan["snapshot_id"],),
                    )
                }
            assert observed == {name: len(data) for name, data in contents.items()}, observed
            checks.append("ES EFU export exact paths, Unicode, zero lengths and counts")
            plan = approved_call(
                app,
                "plan",
                {
                    "snapshots": [scan["snapshot_id"]],
                    "policy": {
                        "minimum": 0,
                        "target": 1000000,
                        "maximum": 2000000,
                        "codec": "gzip",
                    },
                },
            )
            args = {"plan_id": plan["id"], "output": str(base / "bundle")}
            review = app.call("preflight_build", args)
            built = app.call("build", {**args, "approval": review["approval"]})
            checks.append("live indexed observation builds and verifies against actual source")
            try:
                approved_call(
                    app,
                    "scan",
                    {
                        "root": str(source),
                        "backend": "everything",
                        "es": str(es),
                        "instance": instance + "-absent",
                        "timeout": 2,
                    },
                )
            except Problem as exc:
                assert exc.code in ("EVERYTHING_TIMEOUT", "EVERYTHING_FAILED"), exc.record()
            else:
                raise AssertionError("Unavailable instance was silently accepted")
            checks.append("absent instance fails without filesystem fallback")
            subprocess.run(
                [str(es), "-instance", instance, "-exit"], capture_output=True, timeout=10
            )
            if process.poll() is None:
                process.wait(timeout=10)
            shutil.rmtree(source)
            shutil.rmtree(app.workspace)
            restored = base / "restored"
            scratch = base / "recovery-scratch"
            scratch.mkdir()
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(Path(built["path"]) / "RESTORE.py"),
                    built["path"],
                    "--to",
                    str(restored),
                    "--yes",
                    "--scratch",
                    str(scratch),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            assert result.returncode == 0, result.stderr
            _, index, _ = recovery.inspect(built["path"])
            namespace = index["sources"][0]["namespace"]
            for name, expected in contents.items():
                assert (restored / namespace / name).read_bytes() == expected, name
            assert (restored / namespace / "Empty directory").is_dir()
            checks.append("clean-room restore after source, database and live index shutdown")
            return {
                "state": "PASS",
                "qualification": "native-live-everything",
                "version": version,
                "product_version": __version__,
                "source_commit": os.environ.get("GITHUB_SHA"),
                "platform": platform_description(),
                "python": sys.version,
                "checks": checks,
                "index_scope": "explicit isolated folder; no NTFS service or administrator indexing",
                "executables": {
                    str(path.name): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in (everything, es)
                },
            }
        finally:
            try:
                subprocess.run(
                    [str(es), "-instance", instance, "-exit"], capture_output=True, timeout=10
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = qualify(
            (args.tools / "Everything.exe").resolve(), (args.tools / "es.exe").resolve()
        )
    except Exception as exc:
        result = {
            "state": "FAIL",
            "qualification": "native-live-everything",
            "error": str(exc),
            "source_commit": os.environ.get("GITHUB_SHA"),
            "product_version": __version__,
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["state"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
