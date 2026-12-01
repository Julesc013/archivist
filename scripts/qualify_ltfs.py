#!/usr/bin/env python3
"""Exercise the upstream LTFS file backend through real FUSE mounts.

Creates only an owned virtual cartridge directory; never accepts a tape device.
Successful results qualify this software/backend combination, not physical media.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, recovery
from archivist.application import Application
from archivist.util import Problem


@contextlib.contextmanager
def owned_cartridge(parent):
    """Never let generic temporary-directory cleanup descend into a live mount."""
    base = Path(tempfile.mkdtemp(prefix="archivist-ltfs-", dir=parent))
    try:
        yield base
    finally:
        if os.path.ismount(base / "mounted"):
            raise RuntimeError("Owned LTFS mount remains active; retained " + str(base))
        shutil.rmtree(base)


def qualify(prefix, parent, logs):
    if not sys.platform.startswith("linux"):
        raise RuntimeError("LTFS file-backend qualification requires Linux with FUSE")
    prefix, logs = prefix.resolve(), logs.resolve()
    ltfs, mkltfs = prefix / "bin/ltfs", prefix / "bin/mkltfs"
    if not ltfs.is_file() or not mkltfs.is_file():
        raise RuntimeError("Build upstream LTFS into the supplied owned prefix first")
    unmount = shutil.which("fusermount") or shutil.which("fusermount3")
    if not unmount:
        raise RuntimeError("FUSE unmount helper is unavailable")
    logs.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = str(prefix / "lib") + (
        ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
    )
    checks, commands = [], []
    with owned_cartridge(parent) as temporary:
        base = Path(temporary)
        cartridge, mounted, work = base / "cartridge", base / "mounted", base / "ltfs-work"
        for path in (cartridge, mounted, work):
            path.mkdir()
        process = None
        logstream = None

        def run(argv, timeout=60):
            result = subprocess.run(
                [str(value) for value in argv],
                env=env,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
            )
            commands.append(
                {
                    "argv": [str(value) for value in argv],
                    "returncode": result.returncode,
                    "stdout": result.stdout[-16384:],
                    "stderr": result.stderr[-16384:],
                }
            )
            if result.returncode:
                raise RuntimeError(json.dumps(commands[-1]))
            return result.stdout.strip()

        def mount(label, read_only=False):
            nonlocal process, logstream
            argv = [
                str(ltfs),
                "-f",
                "-o",
                "tape_backend=file",
                "-o",
                "devname=" + str(cartridge),
                "-o",
                "work_directory=" + str(work),
                "-o",
                "subtype=ltfs",
                str(mounted),
            ]
            if read_only:
                argv[1:1] = ["-o", "ro"]
            logstream = (logs / (label + ".log")).open("wb")
            process = subprocess.Popen(argv, env=env, stdout=logstream, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if os.path.ismount(mounted):
                    return
                if process.poll() is not None:
                    break
                time.sleep(0.1)
            raise RuntimeError("LTFS did not mount; inspect " + label + ".log")

        def detach():
            nonlocal process, logstream
            if os.path.ismount(mounted):
                run([unmount, "-u", str(mounted)], timeout=60)
            if process is not None:
                try:
                    result = process.wait(timeout=60)
                    if result:
                        raise RuntimeError("LTFS finalization exited " + str(result))
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=10)
                    raise RuntimeError("LTFS finalization did not finish")
                finally:
                    process = None
            if logstream is not None:
                logstream.close()
                logstream = None

        version = run([ltfs, "--version"])
        try:
            run([mkltfs, "-e", "file", "-d", str(cartridge)], timeout=60)
            checks.append("upstream file backend formats an owned virtual cartridge")
            mount("initial")
            facts = run(
                [
                    "findmnt",
                    "--json",
                    "--target",
                    str(mounted),
                    "--output",
                    "TARGET,SOURCE,FSTYPE,OPTIONS",
                ]
            )
            checks.append("real FUSE LTFS mount recognized")
            source = base / "source"
            source.mkdir()
            (source / "project").mkdir()
            (source / "project/data.bin").write_bytes(bytes(range(256)) * 4096)
            (source / "empty").mkdir()
            app = Application(base / "workspace")
            observation = app.call(
                "scan", {"root": str(source), "backend": "filesystem", "hash_files": True}
            )
            plan = app.call(
                "plan",
                {
                    "snapshots": [observation["snapshot_id"]],
                    "policy": {
                        "minimum": 0,
                        "target": 4000000,
                        "maximum": 8000000,
                        "codec": "none",
                    },
                },
            )
            args = {"plan_id": plan["id"], "output": str(base / "bundle")}
            review = app.call("preflight_build", args)
            built = app.call("build", {**args, "approval": review["approval"]})
            dest = app.call(
                "destination",
                {
                    "path": str(mounted),
                    "label": "LTFS file backend",
                    "kind": "ltfs",
                    "experimental": True,
                    "media_id": "VIRTUAL-LTFS-TEST",
                },
            )
            args = {"bundle": built["path"], "destination": dest["id"]}
            review = app.call("preflight_copy", args)
            assert review["observed_free_bytes"] > 0
            copied = app.call("copy", {**args, "approval": review["approval"]})
            assert copied["state"] == "COPY_READBACK"
            checks.append(
                "disk-built archives copied and content-readback verified on mounted LTFS"
            )
            retry = app.call("copy", {**args, "approval": review["approval"]})
            assert retry["replica_id"] == copied["replica_id"] and retry["reused"]
            checks.append("idempotent copy preserves replica identity and existing bytes")
            detach()
            checks.append("LTFS unmount completes index finalization")
            mount("remounted", read_only=True)
            checks.append("same virtual cartridge remounted read-only")
            verify_args = {
                "replica_id": copied["replica_id"],
                "kind": "after_remount",
                "note": "Automated upstream LTFS file-backend unmount/remount; no physical hardware",
            }
            verify_review = app.call("preflight_replica_verify", verify_args)
            verified = app.call(
                "replica_verify", {**verify_args, "approval": verify_review["approval"]}
            )
            assert (
                verified["state"] == "REPLICA_VERIFIED" and not verified["physical_tape_qualified"]
            )
            checks.append("separate hash/content verification event after actual FUSE remount")
            try:
                app.call("preflight_copy", args)
            except Problem as exc:
                assert exc.code in ("READ_ONLY", "DEST_CHANGED"), exc.record()
            else:
                raise AssertionError("Read-only remount allowed copy preflight")
            checks.append("read-only or changed mount refuses a new write")
            shutil.rmtree(source)
            shutil.rmtree(app.workspace)
            output = base / "restored"
            run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(Path(copied["path"]) / "RESTORE.py"),
                    copied["path"],
                    "--to",
                    output,
                ],
                timeout=120,
            )
            _, index, _ = recovery.inspect(copied["path"])
            namespace = index["sources"][0]["namespace"]
            assert (output / namespace / "project/data.bin").read_bytes() == bytes(
                range(256)
            ) * 4096
            assert (output / namespace / "empty").is_dir()
            checks.append("standalone clean-room restore reads the remounted virtual cartridge")
            detach()
            return {
                "state": "PASS",
                "qualification": "native-ltfs-file-backend",
                "checks": checks,
                "product_version": __version__,
                "source_commit": os.environ.get("GITHUB_SHA"),
                "platform": platform.platform(),
                "python": sys.version,
                "ltfs_version": version,
                "mount": json.loads(facts),
                "commands": commands,
                "physical_tape_qualification": "NOT_PERFORMED",
                "dummy_io": False,
            }
        finally:
            try:
                detach()
            finally:
                if os.path.ismount(mounted):
                    raise RuntimeError(
                        "Owned LTFS mount remains active; refusing recursive cleanup"
                    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True)
    parser.add_argument("--temporary-parent", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = qualify(args.prefix, args.temporary_parent, args.output.parent / "ltfs-logs")
    except Exception as exc:
        result = {
            "state": "FAIL",
            "qualification": "native-ltfs-file-backend",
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
