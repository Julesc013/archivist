#!/usr/bin/env python3
"""Exact-source Windows-to-Linux portable control-file qualification.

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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import handoff, storage_capabilities
from archivist.application import Application
from archivist.util import canonical, hash_file, json_read, require
from scripts.qualify_cross_host import source_record, _source_unchanged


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
    require(local or sys.platform == "win32", "QUALIFICATION_HOST", "Producer must run on Windows")
    output = Path(output).absolute()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="archivist-handoff-producer-") as temp:
        base = Path(temp).resolve()
        work = base / "producer-control"
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        scans = []
        for label in ("One", "Two"):
            root = base / ("Original " + label)
            root.mkdir()
            fixture(root, label)
            scan = app.call(
                "scan",
                {"root": str(root), "label": label, "backend": "filesystem", "hash_files": True},
            )
            scans.append(scan["snapshot_id"])
        plan = app.call(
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
            "qualification": "local-rehearsal" if local else "native-windows-producer",
            "handoff_sha256": exported["sha256"],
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
        }
    require(not base.exists(), "QUALIFICATION_CLEANUP", "Owned producer fixture remained")
    _source_unchanged(provenance)
    report["cleanup"] = "PASS"
    write_report(output / "producer.json", report)
    return report


def cli(*args):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "archivist.py"), "--json", "--quiet", "--yes", *map(str, args)],
        capture_output=True,
        text=True,
        timeout=240,
    )
    require(
        proc.returncode == 0,
        "QUALIFICATION_CLI",
        "CLI procedure failed",
        stderr=proc.stderr[-4000:],
    )
    return json.loads(proc.stdout)


def receive(inputs, output, local=False, dirty=False):
    provenance = source_record()
    require(
        dirty or not provenance["source_dirty"],
        "QUALIFICATION_SOURCE",
        "Use a clean exact checkout",
    )
    require(local or sys.platform == "linux", "QUALIFICATION_HOST", "Receiver must run on Linux")
    inputs = Path(inputs).absolute()
    producer = json_read(inputs / "producer.json")
    path = inputs / "plan.handoff.jsonl"
    require(
        producer["state"] == "PASS"
        and producer["source_commit"] == provenance["source_commit"]
        and producer["product_version"] == provenance["product_version"]
        and producer["source_tree_sha"] == provenance["source_tree_sha"]
        and (local or producer["host"] == "win32" and not producer["source_dirty"])
        and hash_file(path) == producer["file_sha256"],
        "QUALIFICATION_INPUT",
        "Producer evidence differs",
    )
    inspected = handoff.inspect(path)
    require(
        inspected["sha256"] == producer["handoff_sha256"]
        and inspected["counts"] == producer["counts"],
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
        cli("invoke", "--intent-file", build_file)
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
            "qualification": "local-rehearsal" if local else "native-windows-to-linux",
            "producer_host": producer["host"],
            "handoff_sha256": inspected["sha256"],
            "producer_file_sha256": producer["file_sha256"],
            "counts": inspected["counts"],
            "local_selection_packages": result["selection"]["package_count"],
            "files_compared": len(actual),
            "expected_content_digest": hashlib.sha256(canonical(expected)).hexdigest(),
            "actual_content_digest": hashlib.sha256(canonical(actual)).hexdigest(),
            "empty_directories": len(oracle),
            "independent_restore": "PASS",
            "source_workspace_staging_absent": True,
            "overlap_refusal_before_bootstrap": True,
            "build_and_copy_intent_files": "PASS",
            "metadata_differences": result["differences"],
            "staging_filesystem": storage,
            "protected_volume_independence": "NOT_PERFORMED",
            "actual_client": "NOT_PERFORMED",
            "physical_media": "NOT_PERFORMED",
        }
    require(not base.exists(), "QUALIFICATION_CLEANUP", "Owned receiver fixture remained")
    _source_unchanged(provenance)
    report["cleanup"] = "PASS"
    output = Path(output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    write_report(output, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("produce", "receive"))
    parser.add_argument("--output", required=True)
    parser.add_argument("--inputs")
    parser.add_argument(
        "--allow-local", action="store_true", help="Only a nonqualifying local rehearsal"
    )
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    value = (
        produce(args.output, args.allow_local, args.allow_dirty)
        if args.mode == "produce"
        else receive(args.inputs, args.output, args.allow_local, args.allow_dirty)
    )
    print(json.dumps(value, indent=2))
