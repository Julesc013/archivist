"""Synthetic receipts test fail-closed release admission, never hardware support."""

from __future__ import annotations

import copy
from functools import lru_cache
import hashlib
from itertools import permutations
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from archivist import recovery
from scripts import patch_release_support as gate

SYNTHETIC_TREE = "b" * 40


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _refusal(host):
    return (
        [
            {
                "scenario": "case-collision",
                "state": "PASS",
                "stage": "source-preflight",
                "code": "SOURCE_ERRORS",
                "reason_code": "PORTABLE_COLLISION",
                "output_created": False,
                "source_payload_unchanged": True,
            }
        ]
        if host == "linux"
        else []
    )


@lru_cache(maxsize=1)
def sample_digests():
    """Retain nine small answers across tests. Drop the temporary file contents."""
    expected = {}
    for n in range(3):
        sample = hashlib.shake_256(bytes([n])).digest(3145728 + n)
        expected[f"raw{n}.dat"] = hashlib.sha256(sample).hexdigest()
        expected[f"empty{n}.dat"] = hashlib.sha256(b"").hexdigest()
        expected[f"notes{n}.txt"] = hashlib.sha256("Île,2026,\n".encode() * 1056).hexdigest()
    return tuple(expected.items())


def synthetic_orders(commit, version, host):
    """Model one complete matrix without running a recovery or claiming a native result."""
    expected = dict(sample_digests())
    rows = []
    for order in permutations(range(3)):
        steps = []
        previous = 0
        for position, actions in enumerate(
            (
                ("wait",),
                ("member", "verified", "wait"),
                ("member", "verified", "before", "after", "finish"),
            )
        ):
            size = 200000 * position
            for action in actions:
                rc = {"member": 61, "verified": 62, "before": 63, "after": 64}.get(action, 0)
                done = action == "finish"
                files = 3 * (position + 1) - int(action == "member")
                step = dict(
                    step=action,
                    volume=order[position],
                    exit=rc,
                    intact_files=files,
                    preserved_inodes=previous,
                    work_partials=position,
                    work_partial_bytes=size,
                    work_allocated_bytes=None if position else 0,
                    output_visible=action in ("after", "finish"),
                )
                previous = files
                if rc == 0:
                    count = 2 * (position + 1)
                    parts = dict(
                        files=position,
                        logical_bytes=size,
                        allocated_bytes=step["work_allocated_bytes"],
                        complete=True,
                    )
                    step.update(
                        metadata_loss=False,
                        previously_checked=(0, 2, 6)[position],
                        review=dict(enough_media=done, can_finish=done, partials=parts),
                        retained_partials=parts,
                        result=dict(
                            state="RESTORED_VERIFIED" if done else "WAITING_MEDIA",
                            published=done,
                            expected_packages=6,
                            packages=count,
                            missing_packages=6 - count,
                            missing_package_ids=[f"P{i:06d}" for i in range(count + 1, 7)],
                        ),
                    )
                steps.append(step)
        rows.append(
            dict(
                commit=commit,
                version=version,
                state="PASS",
                order=list(order),
                volumes=3,
                media_unchanged=True,
                staging_removed=True,
                empty_directories=3,
                output_partials=0,
                encodings=["zip-deflate", "7z-lzma2", "none"],
                offline_project="AP2/12",
                standalone_restores=3,
                sha256=expected,
                work_partials=2,
                work_partial_bytes=400000,
                steps=steps,
            )
        )
    return dict(
        format="ArchivistRecoveryOrders/1",
        state="PASS",
        host=host,
        product_version=version,
        source_commit=commit,
        source_head_sha=commit,
        source_tree_sha=SYNTHETIC_TREE,
        source_dirty=False,
        cleanup_complete=True,
        orders=rows,
    )


def write_cross_host_evidence(inputs, commit, version):
    """Write explicitly synthetic, nonexecutable admission fixtures for release tests."""
    inputs = Path(inputs)
    hosts = ("linux", "win32", "darwin")
    corpora, creations, reports = [], {}, {}
    for host in hosts:
        base = inputs / ("extension-cross-host-corpus-" + host)
        base.mkdir(parents=True, exist_ok=True)
        archive = base / ("cross-host-" + host + ".zip")
        body = ("Synthetic hash-bound corpus placeholder: " + host).encode()
        archive.write_bytes(body)
        digest = hashlib.sha256(body).hexdigest()
        provenance = {
            "source_commit": commit,
            "source_head_sha": commit,
            "source_tree_sha": SYNTHETIC_TREE,
            "product_version": version,
            "source_dirty": False,
            "development_only": False,
            "state": "PASS",
            "cleanup_complete": True,
            "source_unchanged_during_run": True,
            "fixture_budget_bytes": 256 * 1024 * 1024,
            "host": host,
        }
        creation = {
            **provenance,
            "format": "ArchivistCrossHostCreation/2",
            "archive": archive.name,
            "archive_sha256": digest,
            "bytes": len(body),
            "entries": 3,
        }
        _write(base / ("cross-host-" + host + ".json"), creation)
        creations[host] = creation
        corpora.append(
            {
                "host": host,
                "sha256": digest,
                "bytes": len(body),
                "source_commit": commit,
                "source_tree_sha": SYNTHETIC_TREE,
                "source_dirty": False,
                "development_only": False,
                "source_refusals": _refusal(host),
            }
        )
    for target in hosts:
        report = {
            **creations[target],
            "format": "ArchivistCrossHostQualification/2",
            "hardware_qualified": False,
            "expected_hosts": list(hosts),
            "qualification_boundary": "Synthetic admission test; no native hardware or filesystem qualification is claimed.",
            "corpora": copy.deepcopy(corpora),
            "cells": [],
        }
        for source in hosts:
            for scenario in ("ordinary", "mixed", "xattrs" if source == "linux" else "native"):
                native = scenario == "native"
                for policy in ("native", "portable", "discard") if native else ("native",):
                    profile = (
                        ("apple-forks-v1" if source == "darwin" else "windows-ads-v1")
                        if native
                        else (
                            "logical-files-v1"
                            if scenario in ("ordinary", "mixed")
                            else "posix-user-xattrs-v1"
                        )
                    )
                    row = {
                        "source_host": source,
                        "target_host": target,
                        "scenario": scenario,
                        "data_codecs": ["7z-copy", "7z-lzma2", "none", "zip-deflate", "zip-store"]
                        if scenario == "mixed"
                        else ["none"],
                        "profile": profile,
                        "policy": policy,
                        "state": "PASS",
                        "returncode": 0,
                    }
                    if native and policy == "native" and source != target:
                        reason = (
                            "Apple forks require native macOS APIs"
                            if source == "darwin"
                            else "Windows ADS require native Windows APIs"
                        )
                        row.update(
                            returncode=1,
                            outcome="EXPLICIT_NATIVE_REFUSAL",
                            output_created=False,
                            reason=reason + "; choose portable or discard recovery explicitly",
                        )
                    else:
                        row.update(
                            outcome="RESTORED_VERIFIED",
                            xattrs_discarded=scenario == "xattrs" and target != "linux",
                            metadata_policy={
                                "native": "NATIVE",
                                "portable": "PORTABLE_EXPORT",
                                "discard": "DISCARDED",
                            }[policy]
                            if native
                            else "NOT_REQUESTED",
                            oracle={
                                "ordinary_files": 3
                                if native
                                else (7 if scenario == "mixed" else 5),
                                "directories": 2 if native else (6 if scenario == "mixed" else 3),
                                "native_streams": (1 if source == "darwin" else 6)
                                if native and policy != "discard"
                                else 0,
                                "selected_attributes": 3
                                if source == "darwin" and native and policy != "discard"
                                else 0,
                                "policy": "portable"
                                if native and policy == "portable"
                                else "native",
                            },
                            ordinary_metadata={
                                "state": "VERIFIED",
                                "fields_checked": 6
                                if native
                                else (14 if scenario == "mixed" else 10),
                                "mismatches": [],
                                "boundary": "Ordinary times and mode bits only; directory times, ACLs and ownership are not qualified.",
                            },
                        )
                    if scenario in ("ordinary", "mixed"):
                        mixed = scenario == "mixed"
                        row["selection"] = {
                            "scope": "PARTIAL_PLAN",
                            "state": "RESTORED_VERIFIED",
                            "exact_tree": True,
                            "requested": 6 if mixed else 3,
                            "ordinary_files": 5 if mixed else 2,
                            "directories": 6 if mixed else 3,
                            "logical_bytes": 184120 if mixed else 19,
                        }
                    report["cells"].append(row)
        _write(inputs / ("extension-cross-host-" + target) / "cross-host.json", report)
        _write(
            inputs / ("extension-cross-host-" + target) / "recovery-orders.json",
            synthetic_orders(commit, version, target),
        )
        reports[target] = report
    return {"creations": creations, "reports": reports}


def write_adversarial_evidence(inputs, commit, version):
    """Write a synthetic complete campaign schema; it never counts as a measured run."""
    source = {"commit": commit, "tree": SYNTHETIC_TREE, "clean": True}
    passed = {
        "ran": 13,
        "success": True,
        "failures": [],
        "errors": [],
        "skipped": [],
        "returncode": 0,
        "seconds": 2.0,
        "scratch_peak_observed_bytes": 1000,
        "tests": [value[1] for value in gate.MUTANTS.values()] + list(gate.GUARD_CASES),
    }
    original = b"archival original: seeded parser/preview campaign must not touch this\n"
    row = {
        "format": gate.FORMAT,
        "version": version,
        "state": "PASS",
        "source": source,
        "source_sha": commit,
        "source_after": copy.deepcopy(source),
        "source_unchanged_during_run": True,
        "development_only": False,
        "platform": "linux",
        "physical_hardware": "NOT_PERFORMED",
        "owned_scratch_removed": True,
        "scratch_identity_checked": True,
        "limits": dict(gate.CAMPAIGN_LIMITS),
        "seconds": 10.0,
        "scratch_final_observed_bytes": 1000,
        "scratch_files": 10,
        "source_copy": {"bytes": 1000, "files": 5},
        "baseline": passed,
        "selected_mutants": list(gate.MUTANTS),
        "all_critical_mutants_selected": True,
        "mutants": [],
        "grammar": {
            "seed": 2422026,
            "cases": 128,
            "corpus_sha256": "c" * 64,
            "corpus_normalization": "Synthetic role-normalized grammar receipt for admission tests only.",
            "unopened_paths_remain_absent": True,
            "records": [],
            "sentinel": {
                "bytes": len(original),
                "sha256": hashlib.sha256(original).hexdigest(),
                "mtime_ns": 1700000000000000000,
                "inode": 12345,
                "unchanged": True,
            },
        },
    }
    for name, (path, test, digest) in gate.MUTANTS.items():
        row["mutants"].append(
            {
                "id": name,
                "path": path,
                "site_sha256": digest,
                "oracle": "Synthetic behavioral oracle",
                "marker": gate.ORACLE_MARKERS[name],
                "state": "KILLED",
                "result": {
                    "ran": 1,
                    "success": False,
                    "skipped": [],
                    "returncode": 0,
                    "seconds": 1.0,
                    "scratch_peak_observed_bytes": 1000,
                    "errors": [],
                    "failures": [
                        {
                            "test": test,
                            "traceback": "AssertionError: synthetic guard violated "
                            + gate.ORACLE_MARKERS[name],
                            "assertion": "synthetic guard violated " + gate.ORACLE_MARKERS[name],
                        }
                    ],
                },
            }
        )
    modes = tuple(gate.GRAMMAR_MODES)
    for index in range(128):
        mode = modes[index % len(modes)]
        row["grammar"]["records"].append(
            {
                "index": index,
                "mode": mode,
                "expected_acceptance": mode == "valid",
                "observed_acceptance": mode == "valid",
                "refusal": gate.GRAMMAR_MODES[mode],
            }
        )
    _write(Path(inputs) / "extension-adversarial/adversarial.json", row)
    return row


class PatchReleaseEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="archivist-patch-evidence-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.commit, self.version = "a" * 40, "2.4.2"

    def test_order_receipts_must_cover_all_media_restarts_and_publication(self):
        for host in gate.HOSTS:
            path = self.root / ("extension-cross-host-" + host) / "recovery-orders.json"
            original = synthetic_orders(self.commit, self.version, host)
            _write(path, original)

        def check():
            return gate.recovery_order_evidence(
                self.root, self.commit, self.version, SYNTHETIC_TREE
            )

        self.assertEqual(check()["independent_restores"], 54)
        for change in (
            lambda d: d["orders"].pop(),
            lambda d: d["orders"][2].update(order=[0, 1, 2]),
            lambda d: d.update(source_tree_sha="a" * 40),
            lambda d: d["orders"][0]["steps"][6].update(output_visible=True),
            lambda d: d["orders"][1]["steps"][4].update(exit=0),
            lambda d: d["orders"][0]["steps"][8]["result"].update(missing_packages=1),
            lambda d: d["orders"][4]["steps"][7].update(preserved_inodes=0),
            lambda d: d["orders"][2]["steps"][0].update(exit=False),
            lambda d: d["orders"][3].update(media_unchanged=False),
            lambda d: d["orders"][5].update(sha256={}),
            lambda d: d["orders"][5].update(output_partials=1),
            lambda d: d["orders"][2].update(work_partial_bytes=0),
            lambda d: d["orders"][3]["steps"][8].update(work_allocated_bytes=0),
        ):
            broken = copy.deepcopy(original)
            change(broken)
            _write(path, broken)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check()

    @unittest.skipIf(os.name == "nt", "Models POSIX root aliases without touching host paths")
    def test_evidence_admits_verified_macos_alias_and_still_refuses_user_links(self):
        artifact, filename = "extension-adversarial", "adversarial.json"
        canonical = Path("/private/var/folders/evidence") / artifact / filename
        requested = Path("/var/folders/evidence") / artifact / filename
        directory = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0, st_dev=1, st_ino=2)
        link = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=0, st_dev=1, st_ino=3)
        path_lstat, native_lstat = Path.lstat, os.lstat
        outside = self.root.lstat()
        for changed in (None, "untrusted-alias", "artifact-link", "file-link"):
            entries = {
                str(path): directory
                for leaf in (canonical, requested)
                for path in (leaf, *leaf.parents)
            }
            entries["/var"] = link
            if changed == "untrusted-alias":
                entries["/var"] = SimpleNamespace(
                    st_mode=stat.S_IFLNK | 0o777, st_uid=1000, st_dev=1, st_ino=3
                )
            elif changed == "artifact-link":
                entries[str(canonical.parent)] = link
            elif changed == "file-link":
                entries[str(canonical)] = link

            def observe_path(path, *args, **kwargs):
                if not args and not kwargs and str(path) in entries:
                    return entries[str(path)]
                return path_lstat(path, *args, **kwargs)

            def observe_native(path, *args, **kwargs):
                if not args and not kwargs and isinstance(path, (str, bytes, os.PathLike)):
                    key = os.fsdecode(path)
                    if key in entries:
                        return entries[key]
                return native_lstat(path, *args, **kwargs)

            with self.subTest(changed=changed), mock.patch.object(
                recovery, "sys", SimpleNamespace(platform="darwin")
            ), mock.patch.object(Path, "lstat", observe_path), mock.patch.object(
                # Python 3.14 is_symlink uses os.path.islink/os.lstat directly.
                # Keep both observers on this fixture; forward other calls.
                os,
                "lstat",
                observe_native,
            ), mock.patch.object(
                recovery.os, "readlink", return_value="private/var"
            ), mock.patch.object(
                Path, "rglob", lambda path, name: iter([path / name])
            ), mock.patch.object(Path, "is_file", return_value=True):
                self.assertEqual(self.root.lstat(), outside)
                self.assertEqual(os.lstat(self.root, dir_fd=None), outside)
                self.assertEqual(os.stat(self.root, follow_symlinks=False), outside)
                if changed is None:
                    self.assertEqual(
                        gate._single("/var/folders/evidence", artifact, filename), canonical
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "links|ordinary local files"):
                        gate._single("/var/folders/evidence", artifact, filename)

    def test_complete_cross_host_inventory_binds_all_nine_pairs_and_thirty_nine_cells(self):
        write_cross_host_evidence(self.root, self.commit, self.version)
        result = gate.cross_host_evidence(self.root, self.commit, self.version)
        self.assertEqual(
            (
                result["source_target_pairs"],
                result["cells"],
                result["restorations"],
                result["native_refusals"],
            ),
            (9, 39, 35, 4),
        )
        self.assertEqual(len(result["corpora"]), 3)
        self.assertEqual(len(result["reports"]), 3)
        self.assertEqual(result["degraded_metadata"], [])

    def test_metadata_loss_is_retained_with_limits_and_cannot_masquerade_as_verified(self):
        rows = write_cross_host_evidence(self.root, self.commit, self.version)
        report = rows["reports"]["win32"]
        metadata = report["cells"][0]["ordinary_metadata"]
        metadata.update(
            state="DEGRADED",
            mismatches=[
                {"path": "plain.txt", "field": "mode", "expected": "420", "observed": "438"}
            ],
        )
        path = self.root / "extension-cross-host-win32/cross-host.json"
        _write(path, report)
        result = gate.cross_host_evidence(self.root, self.commit, self.version)
        self.assertEqual(len(result["degraded_metadata"]), 1)
        self.assertEqual(result["degraded_metadata"][0]["mismatches"], metadata["mismatches"])
        for field, value in (("state", "VERIFIED"), ("boundary", ""), ("fields_checked", 0)):
            bad = copy.deepcopy(report)
            bad["cells"][0]["ordinary_metadata"][field] = value
            _write(path, bad)
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate.cross_host_evidence(self.root, self.commit, self.version)

    def test_mixed_report_requires_both_seven_methods_and_all_real_fixture_counts(self):
        rows = write_cross_host_evidence(self.root, self.commit, self.version)
        report = rows["reports"]["linux"]
        mixed = next(cell for cell in report["cells"] if cell["scenario"] == "mixed")
        old = ["none", "zip-deflate", "zip-store"]
        for methods in (old, ["7z-copy", *old], ["7z-lzma2", *old]):
            with self.subTest(methods=methods), self.assertRaises(ValueError):
                gate._cross_cell({**mixed, "data_codecs": methods}, "linux")
        for section, field, old_count in (
            ("oracle", "ordinary_files", 5),
            ("oracle", "directories", 4),
            ("ordinary_metadata", "fields_checked", 10),
            ("selection", "scope", "COMPLETE_PLAN"),
            ("selection", "ordinary_files", 7),
            ("selection", "exact_tree", False),
            ("selection", "logical_bytes", 184119),
        ):
            stale = copy.deepcopy(mixed)
            stale[section][field] = old_count
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate._cross_cell(stale, "linux")

    def test_missing_duplicate_wrong_commit_dirty_or_partial_cross_host_reports_refuse(self):
        rows = write_cross_host_evidence(self.root, self.commit, self.version)
        path = self.root / "extension-cross-host-linux/cross-host.json"
        original = rows["reports"]["linux"]
        mutations = (
            lambda r: r.update(source_commit="d" * 40),
            lambda r: r.update(product_version="0.0.0"),
            lambda r: r.update(source_dirty=True),
            lambda r: r.update(development_only=True),
            lambda r: r.update(source_unchanged_during_run=False),
            lambda r: r.update(cleanup_complete=False),
            lambda r: r.update(hardware_qualified=True),
            lambda r: r.update(expected_hosts=["linux"]),
            lambda r: r["cells"].pop(),
            lambda r: next(c for c in r["cells"] if c["scenario"] == "mixed").update(
                data_codecs=["none", "zip-store"]
            ),
            lambda r: next(c for c in r["cells"] if c["scenario"] == "mixed")["oracle"].update(
                directories=3
            ),
            lambda r: next(c for c in r["cells"] if c["scenario"] == "ordinary").update(
                data_codecs=["zip-deflate"]
            ),
            lambda r: r["cells"].__setitem__(1, r["cells"][0]),
            lambda r: r["cells"][0]["oracle"].update(ordinary_files=0),
            lambda r: r["cells"][0].update(returncode=True),
            lambda r: r["corpora"][0].update(source_refusals=[]),
            lambda r: r["corpora"][1].update(sha256="0" * 64),
            lambda r: r["corpora"][1].update(source_tree_sha="d" * 40),
            lambda r: next(
                c for c in r["cells"] if c["outcome"] == "EXPLICIT_NATIVE_REFUSAL"
            ).update(reason="unsupported checksum"),
        )
        for index, mutation in enumerate(mutations):
            value = copy.deepcopy(original)
            mutation(value)
            _write(path, value)
            with self.subTest(index=index), self.assertRaises(ValueError):
                gate.cross_host_evidence(self.root, self.commit, self.version)
        path.unlink()
        with self.assertRaises(ValueError):
            gate.cross_host_evidence(self.root, self.commit, self.version)
        _write(path, original)
        _write(path.parent / "duplicate/cross-host.json", original)
        with self.assertRaises(ValueError):
            gate.cross_host_evidence(self.root, self.commit, self.version)

    def test_changed_corpus_is_rejected_even_if_only_its_creation_receipt_is_resealed(self):
        rows = write_cross_host_evidence(self.root, self.commit, self.version)
        base = self.root / "extension-cross-host-corpus-linux"
        archive = base / "cross-host-linux.zip"
        archive.write_bytes(archive.read_bytes() + b"changed")
        with self.assertRaises(ValueError):
            gate.cross_host_evidence(self.root, self.commit, self.version)
        receipt = rows["creations"]["linux"]
        receipt.update(
            bytes=archive.stat().st_size,
            archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        )
        _write(base / "cross-host-linux.json", receipt)
        with self.assertRaises(ValueError):
            gate.cross_host_evidence(self.root, self.commit, self.version)

    def test_complete_adversarial_receipt_requires_actual_baselines_and_all_mutants(self):
        write_adversarial_evidence(self.root, self.commit, self.version)
        result = gate.adversarial_evidence(self.root, self.commit, self.version)
        self.assertEqual(result["state"], "PASS")
        self.assertEqual(
            (result["cases"], result["baseline_tests"], len(result["mutants"])), (128, 13, 7)
        )
        self.assertTrue(result["cleanup_complete"])

    def test_adversarial_green_summary_cannot_hide_missing_or_failed_oracles(self):
        original = write_adversarial_evidence(self.root, self.commit, self.version)
        path = self.root / "extension-adversarial/adversarial.json"
        mutations = (
            lambda r: r["source"].update(clean=False),
            lambda r: r.update(source_unchanged_during_run=False),
            lambda r: r["source_after"].update(commit="d" * 40),
            lambda r: r.update(development_only=True),
            lambda r: r.update(owned_scratch_removed=False),
            lambda r: r.update(scratch_identity_checked=False),
            lambda r: r.update(seconds=301),
            lambda r: r["limits"].update(child_seconds=999),
            lambda r: r["source_copy"].update(bytes=True),
            lambda r: r["baseline"].update(ran=12),
            lambda r: r["baseline"].update(skipped=["oracle"]),
            lambda r: r["baseline"]["tests"].pop(),
            lambda r: r["selected_mutants"].pop(),
            lambda r: r["mutants"].pop(),
            lambda r: r["mutants"][0].update(state="SURVIVED"),
            lambda r: r["mutants"][0].update(site_sha256="0" * 64),
            lambda r: r["mutants"][0]["result"].update(failures=[]),
            lambda r: r["mutants"][0]["result"]["failures"][0].update(
                assertion="Unrelated assertion failed"
            ),
            lambda r: r["mutants"][0]["result"].update(
                errors=[{"test": "setup", "traceback": "RuntimeError: setup failed"}]
            ),
            lambda r: r["mutants"][0]["result"].update(returncode=1),
            lambda r: r["mutants"][0]["result"]["failures"][0].update(
                traceback="ImportError: collection broke"
            ),
            lambda r: r["mutants"][0]["result"]["failures"][0].update(test="unrelated.test"),
            lambda r: r["grammar"].update(cases=127),
            lambda r: r["grammar"]["records"].pop(),
            lambda r: r["grammar"]["records"][1].update(observed_acceptance=True),
            lambda r: r["grammar"]["records"][1].update(refusal="WRONG"),
            lambda r: r["grammar"]["sentinel"].update(unchanged=False),
            lambda r: r["grammar"].update(unopened_paths_remain_absent=False),
        )
        for index, mutation in enumerate(mutations):
            row = copy.deepcopy(original)
            mutation(row)
            _write(path, row)
            with self.subTest(index=index), self.assertRaises(ValueError):
                gate.adversarial_evidence(self.root, self.commit, self.version)

    def test_duplicate_nonfinite_oversized_and_ambiguous_evidence_cannot_admit_release(self):
        row = write_adversarial_evidence(self.root, self.commit, self.version)
        path = self.root / "extension-adversarial/adversarial.json"
        for raw in ('{"state":"FAIL","state":"PASS"}', '{"seconds":NaN}', "[]"):
            path.write_text(raw, encoding="utf-8")
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                gate.adversarial_evidence(self.root, self.commit, self.version)
        _write(path, row)
        with mock.patch.object(gate, "REPORT_BUDGET", 10), self.assertRaises(ValueError):
            gate.adversarial_evidence(self.root, self.commit, self.version)
        _write(path.parent / "duplicate/adversarial.json", row)
        with self.assertRaises(ValueError):
            gate.adversarial_evidence(self.root, self.commit, self.version)


if __name__ == "__main__":
    unittest.main()
