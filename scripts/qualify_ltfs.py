#!/usr/bin/env python3
"""Exercise the upstream LTFS file backend through real FUSE mounts.

Creates only an owned virtual cartridge directory; never accepts a tape device.
Successful results qualify this software/backend combination, not physical media.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, ltfs_publication, recovery
from archivist.compat import platform_description
from archivist.application import Application
from scripts.qualified_operations import approved_call
from archivist.progress import Progress
from archivist.tooling import run_tool
from archivist.util import CHUNK, Problem


class PayloadProgress(Progress):
    """Cancel through the public progress contract, leaving real FUSE I/O intact."""

    def __init__(self, relative, cancel=False):
        super().__init__()
        self.relative = relative
        self.cancel_after_append = cancel
        self.appended_bytes = 0

    def advance(self, amount, path=""):
        super().advance(amount, path)
        if self.name == "Append missing copy bytes" and path == self.relative:
            self.appended_bytes += amount
            if self.cancel_after_append:
                self.cancelled.set()


def cancelled_copy(app, arguments, review, evidence):
    """Prove a real interrupted payload is prefix-checked and appended in place."""
    root, index, _ = recovery.inspect(arguments["bundle"])
    receipt, artifact, _ = recovery.validate_receipt(root, index["packages"][0])
    relative = artifact.relative_to(root).as_posix()
    expected = {"size": receipt["artifact_bytes"], "sha256": receipt["artifact_sha256"]}
    if not CHUNK < expected["size"] < 8 * 1024 * 1024:
        raise RuntimeError("Cancellation fixture must contain a bounded multi-chunk artifact")
    cancelled = PayloadProgress(relative, cancel=True)
    try:
        app.call("copy", {**arguments, "approval": review["approval"]}, progress=cancelled)
    except Problem as exc:
        if exc.code != "CANCELLED" or not cancelled.cancelled.is_set():
            raise
    else:
        raise RuntimeError("Native copy did not observe its requested cancellation")
    target = Path(review["target"])
    partial = target.joinpath(*relative.split("/"))
    before = partial.stat()
    if not 0 < before.st_size <= CHUNK or (target / "COMMIT.json").exists():
        raise RuntimeError("Cancellation did not leave an uncommitted partial payload")
    with partial.open("rb") as stream:
        prefix_sha256 = hashlib.sha256(stream.read(CHUNK + 1)).hexdigest()
    # The public application approval additionally binds temporary write
    # authority. COPY.json retains the underlying immutable copy transaction
    # approval; validate that reservation independently instead of conflating
    # the two identities.
    marker = recovery.read_json(
        target / ltfs_publication.MARKER, limit=ltfs_publication.MAX_METADATA
    )
    copy_approval = marker.get("approval")
    context = ltfs_publication.load(target, copy_approval, arguments["destination"])
    if context is None:
        raise RuntimeError("Interrupted native copy lost its ownership record")
    prefix_bytes = ltfs_publication.checked_prefix(artifact, partial, expected, Progress(), context)
    if prefix_bytes != before.st_size:
        raise RuntimeError("Owned partial bytes were not verified against the staged source")
    resumed_review = app.call("preflight_copy", arguments)
    if resumed_review["target"] != review["target"]:
        raise RuntimeError("Interrupted copy review selected a different target")
    resumed_progress = PayloadProgress(relative)
    copied = app.call(
        "copy", {**arguments, "approval": resumed_review["approval"]}, progress=resumed_progress
    )
    if ltfs_publication.load(target, copy_approval, arguments["destination"]) != context:
        raise RuntimeError("Resumed native copy changed its immutable ownership record")
    after = partial.stat()
    with partial.open("rb") as stream:
        after_prefix_sha256 = hashlib.sha256(stream.read(prefix_bytes)).hexdigest()
    if (
        after.st_ino != before.st_ino
        or after.st_size != expected["size"]
        or prefix_sha256 != after_prefix_sha256
        or resumed_progress.appended_bytes != expected["size"] - prefix_bytes
        or copied["state"] != "COPY_READBACK"
    ):
        raise RuntimeError(
            "Resumed native copy replaced its inode/prefix or rewrote verified bytes"
        )
    evidence["cancellation_resume"] = {
        "state": "PASS",
        "artifact": relative,
        "prefix_bytes": prefix_bytes,
        "artifact_bytes": expected["size"],
        "prefix_sha256": prefix_sha256,
        "resumed_bytes": resumed_progress.appended_bytes,
        "inode_before": str(before.st_ino),
        "inode_after": str(after.st_ino),
        "copy_approval": copy_approval,
        "application_approval": review["approval"],
        "resume_application_approval": resumed_review["approval"],
        "public_commit_present_before": False,
        "verification_state": copied["state"],
    }
    return copied


@contextlib.contextmanager
def preserving_cleanup(cleanup, evidence):
    """Keep the original failure while recording every secondary cleanup error."""
    try:
        yield
    except BaseException:
        try:
            cleanup()
        except Exception as exc:
            evidence.setdefault("cleanup_errors", []).append(str(exc))
        raise
    else:
        cleanup()


def is_mounted(path):
    """Read the kernel mount list without issuing getattr to a stalled FUSE mount."""
    with open("/proc/self/mountinfo", "r", encoding="utf-8", errors="replace") as stream:
        raw = stream.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise RuntimeError("Kernel mount evidence exceeds its qualification bound")
    expected = str(path).replace("\\", "\\134").replace(" ", "\\040")
    expected = expected.replace("\t", "\\011").replace("\n", "\\012")
    return any(len(line.split()) >= 5 and line.split()[4] == expected for line in raw.splitlines())


def inspect_daemon_log(path):
    """A remount which repaired a bad index cannot qualify clean finalization."""
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise RuntimeError("LTFS daemon log exceeds its qualification bound")
    if any(b"LTFS17235I" in line and b"Reason: Recovery" in line for line in raw.splitlines()):
        raise RuntimeError("LTFS had to repair the index; clean finalization was not demonstrated")
    return {"name": path.name, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


@contextlib.contextmanager
def owned_cartridge(parent, evidence):
    """Never let generic temporary-directory cleanup descend into a live mount."""
    base = Path(tempfile.mkdtemp(prefix="archivist-ltfs-", dir=parent))

    def cleanup():
        if is_mounted(base / "mounted") or evidence.get("retain_fixture"):
            evidence["retained_fixture"] = str(base)
            raise RuntimeError("Owned LTFS mount remains active; retained " + str(base))
        shutil.rmtree(base)
        evidence["cleanup_complete"] = True

    with preserving_cleanup(cleanup, evidence):
        yield base


def qualify(prefix, parent, logs, evidence=None, build_evidence=None):
    if evidence is None:
        evidence = {}
    evidence.update(
        qualification="native-ltfs-file-backend",
        product_version=__version__,
        source_commit=os.environ.get("GITHUB_SHA"),
        cleanup_complete=False,
        cleanup_errors=[],
    )
    if not sys.platform.startswith("linux"):
        raise RuntimeError("LTFS file-backend qualification requires Linux with FUSE")
    evidence.update(uid=os.getuid(), effective_uid=os.geteuid())
    prefix, logs = prefix.resolve(), logs.resolve()
    ltfs, mkltfs = prefix / "bin/ltfs", prefix / "bin/mkltfs"
    if not ltfs.is_file() or not mkltfs.is_file():
        raise RuntimeError("Build upstream LTFS into the supplied owned prefix first")
    unmount = shutil.which("fusermount") or shutil.which("fusermount3")
    if not unmount:
        raise RuntimeError("FUSE unmount helper is unavailable")
    if os.geteuid() == 0:
        raise RuntimeError(
            "Run LTFS qualification as an ordinary user; root hides permission defects"
        )
    if build_evidence is not None:
        with Path(build_evidence).open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise RuntimeError("LTFS fixture build evidence exceeds its bound")
        fixture = json.loads(raw)
        if fixture.get("format") != "ArchivistLTFSFixtureBuild/1":
            raise RuntimeError("Unsupported LTFS fixture build evidence")
        evidence["fixture_build"] = fixture
    logs.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = str(prefix / "lib") + (
        ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
    )
    checks, commands = [], []
    evidence.update(checks=checks, commands=commands)
    with owned_cartridge(parent, evidence) as temporary:
        base = Path(temporary)
        cartridge, mounted, work = base / "cartridge", base / "mounted", base / "ltfs-work"
        for path in (cartridge, mounted, work):
            path.mkdir()
        process = None
        logstream = None
        log_path = None

        def run(argv, timeout=60):
            try:
                result = run_tool(
                    [str(value) for value in argv], env=env, timeout=timeout, output_limit=65536
                )
            except Problem as exc:
                commands.append({"argv": [str(value) for value in argv], "failure": exc.record()})
                raise
            commands.append(result.record())
            (logs / "commands.json").write_text(
                json.dumps(commands, indent=2) + "\n", encoding="utf-8"
            )
            if result.returncode:
                raise RuntimeError(json.dumps(commands[-1]))
            return result.stdout.strip()

        def mount(label, read_only=False):
            nonlocal process, logstream, log_path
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
            log_path = logs / (label + ".log")
            logstream = log_path.open("xb")
            process = subprocess.Popen(argv, env=env, stdout=logstream, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if is_mounted(mounted):
                    inspect_daemon_log(log_path)
                    return
                if process.poll() is not None:
                    break
                time.sleep(0.1)
            raise RuntimeError(
                "LTFS did not mount (daemon exit "
                + str(process.poll())
                + "); inspect "
                + str(log_path)
            )

        def detach():
            nonlocal process, logstream
            failures = []
            try:
                if is_mounted(mounted):
                    try:
                        run([unmount, "-u", str(mounted)], timeout=60)
                    except Exception as exc:
                        failures.append("Unmount failed: " + str(exc))
                if process is not None:
                    try:
                        result = process.wait(timeout=60)
                        if result:
                            failures.append("LTFS finalization exited " + str(result))
                    except subprocess.TimeoutExpired:
                        failures.append("LTFS finalization did not finish")
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            try:
                                process.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                evidence["retain_fixture"] = True
                                failures.append("LTFS daemon did not stop after kill")
                    finally:
                        process = None
            finally:
                if logstream is not None:
                    logstream.close()
                    logstream = None
                    try:
                        evidence.setdefault("daemon_logs", []).append(inspect_daemon_log(log_path))
                    except Exception as exc:
                        failures.append(str(exc))
            if is_mounted(mounted):
                failures.append("Owned LTFS mount remains active; refusing recursive cleanup")
            if failures:
                raise RuntimeError("; ".join(failures))

        version = run([ltfs, "--version"]) or commands[-1]["stderr"].strip()
        with preserving_cleanup(detach, evidence):
            run([mkltfs, "-e", "file", "-d", str(cartridge)], timeout=60)
            with (cartridge / "filedebug_tc_conf.xml").open("rb") as stream:
                configuration = stream.read(65537)
            if len(configuration) > 65536:
                raise RuntimeError("Virtual cartridge configuration exceeds its bound")
            if ET.fromstring(configuration).findtext("dummy_io") != "false":
                raise RuntimeError("Virtual cartridge dummy I/O must be explicitly disabled")
            # Successful formatting must yield actual readable record files.
            # A former upstream POSIX arch_open bug returned success with mode0200.
            records = sorted(cartridge.glob("[01]_*_R"))
            if not records:
                raise RuntimeError("mkltfs returned success without virtual tape data records")
            evidence["formatted_records"] = []
            for record in records:
                with record.open("rb") as stream:
                    stream.read(1)
                evidence["formatted_records"].append(
                    {
                        "name": record.name,
                        "mode": oct(record.stat().st_mode & 0o777),
                        "size": record.stat().st_size,
                    }
                )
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
            workspace = base / "workspace"
            app = Application(
                workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
            )
            observation = approved_call(
                app, "scan", {"root": str(source), "backend": "filesystem", "hash_files": True}
            )
            plan = approved_call(
                app,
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
            destination_args = {
                "path": str(mounted),
                "label": "LTFS file backend",
                "kind": "ltfs",
                "experimental": True,
                "media_id": "VIRTUAL-LTFS-TEST",
            }
            destination_review = app.call("preflight_destination", destination_args)
            dest = app.call(
                "destination", {**destination_args, "approval": destination_review["approval"]}
            )
            args = {"bundle": built["path"], "destination": dest["id"]}
            review = app.call("preflight_copy", args)
            if review["observed_free_bytes"] <= 0:
                raise RuntimeError("Native LTFS free-space evidence is not positive")
            copied = cancelled_copy(app, args, review, evidence)
            checks.append(
                "native FUSE cancellation resumes only a verified owned prefix without replacing its inode"
            )
            if copied["state"] != "COPY_READBACK":
                raise RuntimeError("Native copy did not complete content readback")
            checks.append(
                "disk-built archives copied and content-readback verified on mounted LTFS"
            )
            retry_review = app.call("preflight_copy", args)
            retry = app.call("copy", {**args, "approval": retry_review["approval"]})
            if retry["replica_id"] != copied["replica_id"] or not retry["reused"]:
                raise RuntimeError("Idempotent copy changed the committed replica identity")
            checks.append("idempotent copy preserves replica identity and existing bytes")
            final_args = {"replica_id": copied["replica_id"]}
            final_review = app.call("preflight_replica_finalize", final_args)
            finalized = app.call(
                "replica_finalize", {**final_args, "approval": final_review["approval"]}
            )
            if finalized["state"] != "REPLICA_INDEX_FINALIZED":
                raise RuntimeError("Native LTFS index finalization was not recorded")
            evidence["index_finalization"] = finalized
            checks.append("native LTFS sync xattr completes explicit index finalization")
            detach()
            checks.append("LTFS unmount completes index finalization")
            detached = app.call("replica_detached", final_args)
            if detached["state"] != "REPLICA_DETACHED_OBSERVED":
                raise RuntimeError("Native finalized mount absence was not recorded")
            evidence["detachment_observation"] = detached
            checks.append("native mount absence is recorded independently of operator notes")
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
            evidence["post_remount_readback"] = verified.get("durability")
            if verified["state"] != "REPLICA_VERIFIED" or verified["physical_tape_qualified"]:
                raise RuntimeError(
                    "Remount verification failed or incorrectly claimed physical qualification"
                )
            if verified.get("durability", {}).get("level") != "POST_REMOUNT_READBACK":
                raise RuntimeError(
                    "Native remount did not establish the required lifecycle evidence"
                )
            checks.append("separate hash/content verification event after actual FUSE remount")
            try:
                app.call("preflight_copy", args)
            except Problem as exc:
                if exc.code not in ("READ_ONLY", "DEST_CHANGED"):
                    raise RuntimeError(
                        "Unexpected read-only preflight refusal: " + json.dumps(exc.record())
                    ) from exc
            else:
                raise RuntimeError("Read-only remount allowed copy preflight")
            checks.append("read-only or changed mount refuses a new write")
            shutil.rmtree(source)
            shutil.rmtree(app.workspace)
            output = base / "restored"
            scratch = base / "recovery-scratch"
            scratch.mkdir()
            run(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(Path(copied["path"]) / "RESTORE.py"),
                    copied["path"],
                    "--to",
                    output,
                    "--yes",
                    "--scratch",
                    scratch,
                ],
                timeout=120,
            )
            _, index, _ = recovery.inspect(copied["path"])
            namespace = index["sources"][0]["namespace"]
            if (output / namespace / "project/data.bin").read_bytes() != bytes(range(256)) * 4096:
                raise RuntimeError("Independent restore returned different source bytes")
            if not (output / namespace / "empty").is_dir():
                raise RuntimeError("Independent restore lost the empty source directory")
            checks.append("standalone clean-room restore reads the remounted virtual cartridge")
            detach()
            evidence.update(
                {
                    "state": "PASS",
                    "qualification": "native-ltfs-file-backend",
                    "checks": checks,
                    "product_version": __version__,
                    "source_commit": os.environ.get("GITHUB_SHA"),
                    "platform": platform_description(),
                    "python": sys.version,
                    "ltfs_version": version,
                    "mount": json.loads(facts),
                    "commands": commands,
                    "physical_tape_qualification": "NOT_PERFORMED",
                    "dummy_io": False,
                    "success": True,
                }
            )
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True)
    parser.add_argument("--temporary-parent", type=Path)
    parser.add_argument("--build-evidence", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = {}
    try:
        qualify(
            args.prefix,
            args.temporary_parent,
            args.output.parent / "ltfs-logs",
            result,
            args.build_evidence,
        )
    except Exception as exc:
        result.update(
            {
                "state": "FAIL",
                "qualification": "native-ltfs-file-backend",
                "error": str(exc),
                "source_commit": os.environ.get("GITHUB_SHA"),
                "product_version": __version__,
                "success": False,
            }
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["state"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
