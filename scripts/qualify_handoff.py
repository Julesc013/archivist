#!/usr/bin/env python3
"""Exact-source native portable control-file qualification.

Fixtures are deterministic ordinary files in owned temporary directories.
No existing device or operator data is accepted. This tests real host software,
not physical disk independence or a client laptop.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import handoff, storage_capabilities
from archivist.application import Application
from scripts import project_replay
from scripts.qualified_operations import approved_call
from archivist.util import canonical, hash_file, json_read, require
from scripts.qualify_cross_host import HOSTS, host, source_record, _source_unchanged

# Keep the original Windows artifact name as well as explicitly named other
# producer artifacts. The release preparer requires every ordered host pair.
ARTIFACTS = {
    "win32": "extension-handoff-windows",
    "linux": "extension-handoff-linux",
    "darwin": "extension-handoff-darwin",
}


def fixture(root, label):
    files = {}
    for i in range(60):
        name = "Folder %03d/資料.bin" % i
        data = hashlib.sha256((label + str(i)).encode()).digest() * 625
        target = root / name
        target.parent.mkdir(parents=True)
        target.write_bytes(data)
        files[name] = hashlib.sha256(data).hexdigest()
    (root / "Empty folder").mkdir()
    return files


def approved(app, action, values):
    review = app.call("preflight_" + action, values)
    return app.call(action, {**values, "approval": review["approval"]})


def write_report(path, report):
    path.write_bytes(canonical(report) + b"\n")


def produce(output, local=False, dirty=False):
    provenance = source_record()
    require(
        dirty or not provenance["source_dirty"],
        "QUALIFICATION_SOURCE",
        "Use a clean exact checkout",
    )
    require(host() in HOSTS, "QUALIFICATION_HOST", "Unsupported native producer host")
    output = Path(output).absolute()
    output.mkdir(parents=True)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="archivist-handoff-producer-") as temp:
        base = Path(temp).resolve()
        work = base / "producer-control"
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        scans = []
        for label in ("One", "Two"):
            root = base / ("Original " + label)
            root.mkdir()
            fixture(root, label)
            scan = approved_call(
                app,
                "scan",
                {"root": str(root), "label": label, "backend": "filesystem", "hash_files": True},
            )
            scans.append(scan["snapshot_id"])
        plan = approved_call(
            app,
            "plan",
            {
                "snapshots": scans,
                "policy": {"minimum": 0, "target": 35000, "maximum": 38000, "codec": "none"},
            },
        )
        path = output / "plan.handoff.jsonl"
        exported = approved(app, "handoff_export", {"plan_id": plan["id"], "output": str(path)})
        require(
            exported["counts"]["packages"] > 100 and exported["counts"]["files"] == 120,
            "QUALIFICATION_SCOPE",
            "Fixture did not cross the review page boundary",
        )
        report = {
            **provenance,
            "state": "PASS",
            "qualification": "local-rehearsal" if local else "native-" + host() + "-producer",
            "handoff_sha256": exported["sha256"],
            "project": project_replay.preserve(app, plan, output),
            "file_sha256": hash_file(path),
            "counts": exported["counts"],
            "source_hosts": [sys.platform],
            "source_storage": [
                storage_capabilities.inspect_path(base / ("Original " + name), "source")[
                    "filesystem"
                ]
                for name in ("One", "Two")
            ],
            "physical_media": "NOT_PERFORMED",
            "control_bytes": path.stat().st_size,
            "producer_seconds": time.perf_counter() - started,
        }
    require(not base.exists(), "QUALIFICATION_CLEANUP", "Owned producer fixture remained")
    _source_unchanged(provenance)
    report["cleanup"] = "PASS"
    report["source_unchanged_during_run"] = True
    write_report(output / "producer.json", report)
    return report


def cli_process(*args, timeout=240):
    return subprocess.run(
        [sys.executable, str(ROOT / "archivist.py"), "--json", "--quiet", "--yes", *map(str, args)],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def cli(*args):
    proc = cli_process(*args)
    require(
        proc.returncode == 0,
        "QUALIFICATION_CLI",
        "CLI procedure failed",
        stderr=proc.stderr[-4000:],
    )
    return json.loads(proc.stdout)


def receive(inputs, output, local=False, dirty=False, producer_host="win32"):
    provenance = source_record()
    require(
        dirty or not provenance["source_dirty"],
        "QUALIFICATION_SOURCE",
        "Use a clean exact checkout",
    )
    require(
        host() in HOSTS and producer_host in HOSTS,
        "QUALIFICATION_HOST",
        "Unsupported native host pair",
    )
    inputs = Path(inputs).absolute()
    producer = json_read(inputs / "producer.json")
    path = inputs / "plan.handoff.jsonl"
    require(
        producer["state"] == "PASS"
        and producer["source_commit"] == provenance["source_commit"]
        and producer["product_version"] == provenance["product_version"]
        and producer["source_tree_sha"] == provenance["source_tree_sha"]
        and (
            local
            or producer["host"] == producer_host
            and producer["qualification"] == "native-" + producer_host + "-producer"
            and not producer["source_dirty"]
        )
        and hash_file(path) == producer["file_sha256"],
        "QUALIFICATION_INPUT",
        "Producer evidence differs",
    )
    replayed = project_replay.replay(inputs, producer["project"], cli)
    inspected = handoff.inspect(path)
    require(
        inspected["sha256"] == producer["handoff_sha256"]
        and inspected["counts"] == producer["counts"]
        and inspected["header"]["producer_host"] == producer["host"],
        "QUALIFICATION_INPUT",
        "Complete portable membership differs from producer",
    )
    with tempfile.TemporaryDirectory(prefix="archivist-handoff-receiver-") as temp:
        base = Path(temp).resolve()
        roots, oracle = {}, {}
        for source in inspected["header"]["sources"]:
            label = source["label"]
            root = base / ("Received " + label)
            root.mkdir()
            oracle[source["namespace"]] = fixture(root, label)
            roots[source["snapshot_id"]] = root
        bindings = {
            "format": handoff.BINDINGS,
            "sources": [
                {"snapshot_id": key, "root": str(root)} for key, root in sorted(roots.items())
            ],
            "protection": [],
        }
        binding_file = base / "bindings.json"
        write_report(binding_file, bindings)
        workspace = base / "control"
        bundle = base / "retained-stage"
        build_file = base / "build.intent.json"
        first_source = next(iter(roots.values()))
        forbidden = first_source / "control-must-not-exist"
        refused = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--json",
                "--quiet",
                "--yes",
                "--workspace",
                str(forbidden),
                "handoff",
                "bind",
                str(path),
                "--bindings",
                str(binding_file),
                "--expected-digest",
                inspected["sha256"],
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        require(
            refused.returncode != 0
            and "HANDOFF_PROTECTION" in refused.stderr
            and not forbidden.exists(),
            "QUALIFICATION_PROTECTION",
            "Source-overlap prebootstrap refusal was not observed",
        )
        # Use independently owned fixtures and record exact failure classes.
        # Incomplete inputs must not publish a plan or create the requested
        # stage or execution file. These negative cases never run a build.
        original_path = first_source / "Folder 000" / "資料.bin"
        original_bytes = original_path.read_bytes()

        def refused_binding(label, code, *, before_bootstrap=False):
            control = base / ("refusal-" + label)
            stage = base / ("stage-" + label)
            intent = base / ("intent-" + label + ".json")
            proc = cli_process(
                "--workspace",
                control,
                "handoff",
                "bind",
                path,
                "--bindings",
                binding_file,
                "--expected-digest",
                inspected["sha256"],
                "--staging",
                stage,
                "--output",
                intent,
                "--accept-metadata-differences",
            )
            require(
                proc.returncode != 0
                and code in proc.stderr
                and not stage.exists()
                and not intent.exists(),
                "QUALIFICATION_REFUSAL",
                "Expected deliberate reconciliation refusal before output: " + label,
                stderr=proc.stderr[-2000:],
            )
            if before_bootstrap:
                require(
                    not control.exists(),
                    "QUALIFICATION_REFUSAL",
                    "Unavailable root must refuse before control bootstrap",
                )
            else:
                require(
                    cli("--workspace", control, "list", "plans") == [],
                    "QUALIFICATION_REFUSAL",
                    "Failed reconciliation published a plan",
                )
            return code

        original_path.write_bytes(bytes([original_bytes[0] ^ 1]) + original_bytes[1:])
        changed = refused_binding("content", "HANDOFF_CONTENT_CHANGED")
        original_path.write_bytes(original_bytes)
        moved = original_path.with_name("Moved.bin")
        original_path.rename(moved)
        membership = refused_binding("membership", "HANDOFF_CHANGED")
        moved.rename(original_path)
        offline = first_source.with_name("Offline fixture")
        first_source.rename(offline)
        unavailable = refused_binding("offline", "MISSING_PATH", before_bootstrap=True)
        offline.rename(first_source)
        reconciliation_started = time.perf_counter()
        result = cli(
            "--workspace",
            workspace,
            "handoff",
            "bind",
            path,
            "--bindings",
            binding_file,
            "--expected-digest",
            inspected["sha256"],
            "--staging",
            bundle,
            "--output",
            build_file,
            "--accept-metadata-differences",
        )
        require(
            result["state"] == "RECONCILED"
            and not bundle.exists()
            and build_file.is_file()
            and result["selection"]["package_count"] == inspected["counts"]["selected_packages"],
            "QUALIFICATION_SCOPE",
            "Local reconciliation did not retain the full selection",
        )
        reconciliation_seconds = time.perf_counter() - reconciliation_started
        build_started = time.perf_counter()
        cli("invoke", "--intent-file", build_file)
        build_seconds = time.perf_counter() - build_started
        copy_started = time.perf_counter()
        registration = cli(
            "--workspace", workspace, "dest", base / "copy-destination", "--label", "Fixture copy"
        )
        copy_file = base / "copy.intent.json"
        copy_args = {
            "bundle": str(bundle),
            "destination": registration["id"],
            "expected_plan_id": result["plan_id"],
        }
        cli(
            "--workspace",
            workspace,
            "export-intent",
            "copy",
            "--arguments-json",
            json.dumps(copy_args),
            "--output",
            copy_file,
        )
        copied = cli("invoke", "--intent-file", copy_file)
        copy_seconds = time.perf_counter() - copy_started
        replica = Path(copied["path"])
        require(replica.is_dir(), "QUALIFICATION_COPY", "Copy path was not published")
        require(
            hash_file(replica / "RESTORE.py") == hash_file(ROOT / "source" / "recovery.py"),
            "QUALIFICATION_READER",
            "Unexpected standalone reader bytes",
        )
        storage = storage_capabilities.inspect_path(bundle, "staging")["filesystem"]
        # Only our owned temporary fixtures are removed. The reader receives no
        # source/control/staging path and runs in isolated interpreter mode.
        for original in [*roots.values(), workspace, bundle]:
            shutil.rmtree(original)
            require(not original.exists(), "QUALIFICATION_CLEANUP", "Clean-room input remains")
        scratch, output_root = base / "restore-scratch", base / "restored"
        scratch.mkdir()
        restore_started = time.perf_counter()
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(replica / "RESTORE.py"),
                str(replica),
                "--scratch",
                str(scratch),
                "--to",
                str(output_root),
                "--yes",
            ],
            capture_output=True,
            text=True,
            timeout=240,
        )
        require(
            proc.returncode == 0,
            "QUALIFICATION_RESTORE",
            "Independent restore failed",
            stderr=proc.stderr[-4000:],
        )
        restore_seconds = time.perf_counter() - restore_started
        actual = {
            item.relative_to(output_root).as_posix(): hash_file(item)
            for item in output_root.rglob("*")
            if item.is_file()
        }
        expected = {
            namespace + "/" + name: sha
            for namespace, records in oracle.items()
            for name, sha in records.items()
        }
        require(
            actual == expected
            and all((output_root / namespace / "Empty folder").is_dir() for namespace in oracle),
            "QUALIFICATION_ORACLE",
            "Independent source-byte or empty-directory comparison failed",
        )
        report = {
            **provenance,
            "state": "PASS",
            "qualification": "local-rehearsal"
            if local
            else "native-" + producer_host + "-to-" + host(),
            "producer_host": producer["host"],
            "handoff_sha256": inspected["sha256"],
            "producer_file_sha256": producer["file_sha256"],
            "project_replay": replayed,
            "counts": inspected["counts"],
            "local_selection_packages": result["selection"]["package_count"],
            "files_compared": len(actual),
            "expected_content_digest": hashlib.sha256(canonical(expected)).hexdigest(),
            "actual_content_digest": hashlib.sha256(canonical(actual)).hexdigest(),
            "empty_directories": len(oracle),
            "independent_restore": "PASS",
            "source_workspace_staging_absent": True,
            "overlap_refusal_before_bootstrap": True,
            "refusals": {
                "changed_content": changed,
                "changed_membership": membership,
                "offline_source": unavailable,
                "no_plan_or_output_published": True,
                "offline_before_bootstrap": True,
            },
            "build_and_copy_intent_files": "PASS",
            "metadata_differences": result["differences"],
            "seconds": {
                "reconcile": reconciliation_seconds,
                "build": build_seconds,
                "register_and_copy": copy_seconds,
                "standalone_restore": restore_seconds,
            },
            "measurement_boundary": "Owned ordinary-file fixtures; no physical media throughput claim",
            "staging_filesystem": storage,
            "protected_volume_independence": "NOT_PERFORMED",
            "actual_client": "NOT_PERFORMED",
            "physical_media": "NOT_PERFORMED",
        }
    require(not base.exists(), "QUALIFICATION_CLEANUP", "Owned receiver fixture remained")
    _source_unchanged(provenance)
    report["cleanup"] = "PASS"
    report["source_unchanged_during_run"] = True
    output = Path(output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    write_report(output, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("produce", "receive", "replay-project"))
    parser.add_argument("--output", required=True)
    parser.add_argument("--inputs")
    parser.add_argument("--producer-host", choices=HOSTS, default="win32")
    parser.add_argument(
        "--allow-local", action="store_true", help="Only a nonqualifying local rehearsal"
    )
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    if args.mode != "produce" and not args.inputs:
        parser.error("--inputs is required for this operation")
    if args.mode == "produce":
        value = produce(args.output, args.allow_local, args.allow_dirty)
    elif args.mode == "receive":
        value = receive(
            args.inputs, args.output, args.allow_local, args.allow_dirty, args.producer_host
        )
    else:
        producer = json_read(Path(args.inputs) / "producer.json")
        value = {
            **source_record(),
            "producer_commit": producer["source_commit"],
            "producer_version": producer["product_version"],
            "project_replay": project_replay.replay(args.inputs, producer["project"], cli),
        }
        with Path(args.output).open("x", encoding="utf-8") as output:
            json.dump(value, output, indent=2)
            output.write("\n")
    print(json.dumps(value, indent=2))
