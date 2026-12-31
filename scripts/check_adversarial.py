#!/usr/bin/env python3
"""Bounded seeded input campaign and selected critical-guard mutation gate.

Only the private copied source tree is mutated. Each test writes exclusively to
owned temporary fixtures; no arbitrary device or production path is accepted.
This gate complements the full regression/native matrix, not a proof of absence
of bugs or a replacement for physical hardware qualification.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, operation_explanation as explanation
from archivist.util import Problem, canonical

from scripts.mutation_evidence import FORMAT, classify_result

MAX_SCRATCH = 2 * 1024**3
MAX_COPY = 64 * 1024**2
MAX_LOG = 1024**2
MAX_FILES = 20000
CAMPAIGN_TIMEOUT = 300
CHILD_TIMEOUT = 45
DEFAULT_SEED = 2422026
DEFAULT_CASES = 128

# An exact one-site edit is intentional. Source drift makes the campaign fail
# UNRESOLVED instead of mutating a different site or claiming a survivor killed.
MUTANTS = (
    {
        "id": "approval-admission",
        "marker": "[oracle:approval-admission]",
        "path": "source/operations.py",
        "before": "    if approval_action(action):\n",
        "after": "    if False:  # deliberately remove admission guard in disposable copy\n",
        "test": "test_operation_contract_v24.OperationContractTests.test_approval_argument_policy_is_independent_of_operation_execution",
        "oracle": "Missing approval refuses before direct/queued acceptance; no durable job appears.",
    },
    {
        "id": "protected-source-volume",
        "marker": "[oracle:protected-source-volume]",
        "path": "source/source_media.py",
        "before": '        if conflict is not None:\n            raise Problem(\n                "SOURCE_MEDIA_PROTECTED",',
        "after": '        if False:\n            raise Problem(\n                "SOURCE_MEDIA_PROTECTED",',
        "test": "test_source_media_policy.SourceMediaPolicyTests.test_every_write_role_refuses_a_sibling_on_the_source_volume",
        "oracle": "Every writable role refuses the modeled protected volume and preserves original sentinel bytes.",
    },
    {
        "id": "nested-source-policy",
        "marker": "[oracle:nested-source-policy]",
        "path": "source/write_access.py",
        "before": '        media_policies = list(previous["source_media_policies"]) if previous is not None else []',
        "after": "        media_policies = []  # deliberately discard inherited protection",
        "test": "test_source_media_policy.SourceMediaPolicyTests.test_nested_grant_cannot_discard_a_parent_protected_volume",
        "oracle": "A nested grant cannot discard the parent protected medium or change the original sentinel.",
    },
    {
        "id": "destination-readback-checksum",
        "marker": "[oracle:destination-readback-checksum]",
        "path": "source/recovery.py",
        "before": "                length == size and h.hexdigest() == expected,",
        "after": "                length == size,  # deliberately omit destination checksum",
        "test": "test_restore_readback.RestoreReadbackTests.test_destination_mutation_at_flush_is_refused_and_partial_retained",
        "oracle": "Independent corruption at flush is detected before final output publication; source archive remains verifiable.",
    },
    {
        "id": "explicit-false-option",
        "marker": "[oracle:explicit-false-option]",
        "path": "source/settings.py",
        "before": "        if key in target and target[key] is not None:",
        "after": "        if key in target and target[key]:  # deliberately substitute defaults for false/zero",
        "test": "test_operation_explanation_v242.PassiveExplanationTests.test_false_zero_empty_and_cached_origins_use_shared_resolution",
        "oracle": "Explicit false/zero/empty values remain explicit despite different saved defaults.",
    },
    {
        "id": "share-path-redaction",
        "marker": "[oracle:share-path-redaction]",
        "path": "source/operation_explanation.py",
        "before": '                "value": hide(row["value"]),',
        "after": '                "value": row["value"],  # deliberately leak exact local values',
        "test": "test_operation_explanation_v242.PassiveExplanationTests.test_source_and_control_equal_paths_keep_same_redacted_alias",
        "oracle": "A unique private-path marker never appears in copied summary/JSON; equality remains anonymous.",
    },
    {
        "id": "passive-description-stat",
        "marker": "Passive description attempted os.stat",
        "path": "source/operation_explanation.py",
        "before": "    _typed_arguments(action, supplied)\n",
        "after": "    os.stat(supplied.get('root', '.'))  # deliberately add operational I/O\n    _typed_arguments(action, supplied)\n",
        "test": "test_operation_explanation_v242.PassiveExplanationTests.test_app_explanation_entry_does_not_enter_workspace_or_scratch_scope",
        "oracle": "Passive description cannot stat/open storage, enter authority/scratch scopes or submit a job.",
    },
)

GUARD_CASES = (
    "test_recovery_v2.RecoveryV2Tests.test_concatenated_tar_rejected_inside_and_beyond_parser_buffer",
    "test_recovery_v2.RecoveryV2Tests.test_missing_or_single_end_marker_refused",
    "test_recovery_v2.RecoveryV2Tests.test_invalid_late_tar_header_is_not_treated_as_end",
    "test_recovery_v2.RecoveryV2Tests.test_tar_metadata_must_match_manifest",
    "test_history_maintenance.HistoryMaintenanceTests.test_changed_export_after_publish_never_deletes_history",
    "test_retention_v23.RetentionTests.test_unknown_staging_object_is_never_adopted_or_deleted",
)

CHILD_RUNNER = r"""
import io,json,sys,unittest
from pathlib import Path
sys.dont_write_bytecode=True
sys.path[:0]=[str(Path.cwd()/'tests'),str(Path.cwd())]
names=json.loads(sys.argv[1])
suite=unittest.defaultTestLoader.loadTestsFromNames(names)
output=io.StringIO()
class EvidenceResult(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.assertion_messages=[]
    def addFailure(self,test,err):
        super().addFailure(test,err)
        self.assertion_messages.append(str(err[1]))
    def addSubTest(self,test,subtest,err):
        super().addSubTest(test,subtest,err)
        if err is not None and issubclass(err[0],test.failureException):
            self.assertion_messages.append(str(err[1]))
result=unittest.TextTestRunner(stream=output,verbosity=0,resultclass=EvidenceResult).run(suite)
record={'ran':result.testsRun,'success':result.wasSuccessful(),
 'failures':[{'test':test.id(),'traceback':trace[-12000:], 'assertion':message} for (test,trace),message in zip(result.failures,result.assertion_messages)],
 'errors':[{'test':test.id(),'traceback':trace[-12000:]} for test,trace in result.errors],
 'skipped':[{'test':test.id(),'reason':reason} for test,reason in result.skipped]}
print(json.dumps(record,ensure_ascii=True,sort_keys=True))
"""


def _source():
    def git(*args):
        completed = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10
        )
        if completed.returncode:
            raise RuntimeError("Source identity could not be read")
        return completed.stdout.strip()

    return {
        "commit": git("rev-parse", "HEAD"),
        "tree": git("rev-parse", "HEAD^{tree}"),
        "clean": not bool(git("status", "--porcelain")),
    }


def _tree_size(path, *, live=False):
    """Measure observed bytes without confusing transient child cleanup with a fault."""
    total = count = 0

    def walk_error(error):
        if not (live and isinstance(error, FileNotFoundError)):
            raise error

    for directory, names, files in os.walk(str(path), followlinks=False, onerror=walk_error):
        names[:] = [name for name in names if not Path(directory, name).is_symlink()]
        for name in files:
            item = Path(directory, name)
            try:
                size = item.lstat().st_size
            except FileNotFoundError:
                if live:
                    # SQLite journals and private test directories can vanish
                    # between enumeration and this sampled size observation.
                    continue
                raise
            total += size
            count += 1
            if count > MAX_FILES or total > MAX_SCRATCH:
                raise RuntimeError("Adversarial scratch/file-count budget exceeded")
    return total, count


@contextmanager
def _owned_scratch(parent):
    """Never recursively delete a substituted scratch directory or link."""
    path = Path(tempfile.mkdtemp(prefix="archivist-adversarial-owned-", dir=parent)).resolve()
    identity = path.lstat()
    try:
        yield path
    finally:
        current = path.lstat()
        if not stat.S_ISDIR(current.st_mode) or (current.st_dev, current.st_ino) != (
            identity.st_dev,
            identity.st_ino,
        ):
            raise RuntimeError("Owned scratch identity changed; refuse recursive cleanup")
        shutil.rmtree(str(path))


def _copy_source(destination):
    ignored = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    # The approval fixtures import scripts.qualified_operations. Keep every
    # dependency inside this copy even when the caller exports PYTHONPATH.
    for name in ("source", "tests", "scripts"):
        for directory, names, files in os.walk(str(ROOT / name), followlinks=False):
            if any(Path(directory, item).is_symlink() for item in names + files):
                raise RuntimeError("Disposable source copy refuses linked entries")
        shutil.copytree(str(ROOT / name), str(destination / name), ignore=ignored, symlinks=True)
    shutil.copy2(str(ROOT / "archivist.py"), str(destination / "archivist.py"))
    total, count = _tree_size(destination)
    if total > MAX_COPY:
        raise RuntimeError("Disposable source copy exceeds 64 MiB")
    return {"bytes": total, "files": count}


def _child(source, scratch, names, ordinal, *, timeout=CHILD_TIMEOUT):
    path = scratch / ("child-%02d.log" % ordinal)
    environment = dict(os.environ)
    # Only the selected tree supplies product and test modules. In particular,
    # the caller may have exported another checkout while running scale tests.
    environment.pop("PYTHONPATH", None)
    fixture = scratch / "fixtures"
    fixture.mkdir(exist_ok=True)
    environment.update(
        TMPDIR=str(fixture), TEMP=str(fixture), TMP=str(fixture), PYTHONDONTWRITEBYTECODE="1"
    )
    began = time.monotonic()
    peak = 0
    with path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-c", CHILD_RUNNER, json.dumps(names)],
            cwd=str(source),
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            while process.poll() is None:
                size, _count = _tree_size(scratch, live=True)
                peak = max(peak, size)
                if time.monotonic() - began > timeout:
                    raise RuntimeError("Adversarial child exceeded its time budget")
                if path.stat().st_size > MAX_LOG:
                    raise RuntimeError("Adversarial child output exceeded its bound")
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            process.kill()
            process.wait(timeout=10)
            raise
    if path.stat().st_size > MAX_LOG:
        raise RuntimeError("Adversarial child output exceeded its bound")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        raise RuntimeError("Adversarial child produced no structured test result")
    try:
        record = json.loads(lines[-1])
    except ValueError as exc:
        raise RuntimeError("Adversarial child did not return a structured test result") from exc
    record.update(
        seconds=round(time.monotonic() - began, 6),
        scratch_peak_observed_bytes=peak,
        returncode=process.returncode,
    )
    if process.returncode or not isinstance(record.get("ran"), int) or record["ran"] != len(names):
        raise RuntimeError("Adversarial test collection/execution was incomplete")
    if record.get("skipped"):
        raise RuntimeError("A selected critical adversarial oracle was skipped")
    for failed in record.get("errors", ()) + record.get("failures", ()):
        if not any(
            failed["test"] == name or failed["test"].startswith(name + " (") for name in names
        ) or any(
            term in failed["traceback"]
            for term in ("SyntaxError:", "ImportError:", "ModuleNotFoundError:")
        ):
            raise RuntimeError(
                "Mutation failed to collect or import its oracle; it was not killed by a behavioral assertion"
            )
    return record


def generate_cases(seed, count, workspace, source):
    rng = random.Random(seed)
    alphabet = "abc XYZ09-_'\"$`;!%&()[]雪Ω\\"
    modes = (
        "valid",
        "version",
        "host",
        "digest",
        "missing-effective",
        "wrong-type",
        "authority",
        "internal",
        "unknown",
        "duplicate-json",
        "relative-path",
        "invisible",
        "missing-root",
    )
    for index in range(count):
        label = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 40)))
        report = explanation.describe(
            "scan",
            {
                "root": str(source),
                "label": label,
                "hash_files": bool(rng.randrange(2)),
                "cross_mounts": False,
                "es": "",
                "timeout": rng.randrange(1, 5),
            },
            workspace=str(workspace),
            settings_document=explanation.default_settings(),
        )
        value = copy.deepcopy(report["command"]["decoded_intent"])
        mode = modes[index % len(modes)]
        if mode == "version":
            value["version"] = "0.0.0"
        elif mode == "host":
            value["host"] = "unqualified-platform"
        elif mode == "missing-effective":
            value["arguments"].pop("hash_files")
        elif mode == "wrong-type":
            value["arguments"]["hash_files"] = "false"
        elif mode == "authority":
            value["arguments"]["approval"] = "not-an-approval"
        elif mode == "internal":
            value["arguments"]["_faults"] = {}
        elif mode == "unknown":
            value["arguments"]["unclassified_option"] = True
        elif mode == "relative-path":
            value["arguments"]["root"] = "relative/source"
        elif mode == "invisible":
            value["workspace"] = str(workspace) + "\u202e"
        elif mode == "missing-root":
            value["arguments"].pop("root")
        value["digest"] = hashlib.sha256(
            canonical({key: item for key, item in value.items() if key != "digest"})
        ).hexdigest()
        if mode == "digest":
            value["digest"] = "0" * 64
        text = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        if mode == "duplicate-json":
            text = text[:-1] + ',"action":"scan"}'
        normalized = copy.deepcopy(value)
        normalized["workspace"] = "<owned-workspace>" + ("\u202e" if mode == "invisible" else "")
        if mode not in ("missing-root", "relative-path"):
            normalized["arguments"]["root"] = "<owned-source>"
        normalized["digest"] = "<invalid-digest>" if mode == "digest" else "<recomputed-digest>"
        normalized_text = json.dumps(
            normalized, ensure_ascii=True, separators=(",", ":"), sort_keys=True
        )
        if mode == "duplicate-json":
            normalized_text = normalized_text[:-1] + ',"action":"scan"}'
        yield {
            "index": index,
            "mode": mode,
            "accepted": mode == "valid",
            "text": text,
            "corpus_text": normalized_text,
        }


def grammar_campaign(seed, count, root):
    original = root / "original-sentinel.bin"
    sentinel = b"archival original: seeded parser/preview campaign must not touch this\n"
    original.write_bytes(sentinel)
    identity = original.stat()
    before = {
        "bytes": len(sentinel),
        "sha256": hashlib.sha256(sentinel).hexdigest(),
        "mtime_ns": identity.st_mtime_ns,
        "inode": identity.st_ino,
    }
    hasher = hashlib.sha256()
    records = []
    for case in generate_cases(seed, count, root / "unopened-control", root / "unopened-source"):
        hasher.update(case["corpus_text"].encode("utf-8"))
        hasher.update(b"\n")
        try:
            parsed = explanation.parse_intent(case["text"])
        except Problem as exc:
            accepted, code = False, exc.code
        else:
            accepted, code = True, None
            if canonical(parsed) != canonical(json.loads(case["text"])):
                raise RuntimeError("Accepted intent changed during pure parsing")
        if accepted != case["accepted"]:
            raise RuntimeError(
                "Seeded case %d (%s) violated its acceptance oracle" % (case["index"], case["mode"])
            )
        records.append(
            {
                "index": case["index"],
                "mode": case["mode"],
                "expected_acceptance": case["accepted"],
                "observed_acceptance": accepted,
                "refusal": code,
            }
        )
    after = original.stat()
    if (
        original.read_bytes() != sentinel
        or after.st_mtime_ns != before["mtime_ns"]
        or after.st_ino != before["inode"]
    ):
        raise RuntimeError("Independent original sentinel changed during passive campaign")
    if (root / "unopened-control").exists() or (root / "unopened-source").exists():
        raise RuntimeError("Parser campaign created an unapproved control/source path")
    return {
        "seed": seed,
        "cases": count,
        "corpus_sha256": hasher.hexdigest(),
        "corpus_normalization": "Only randomized owned workspace/source roots and their recomputed digest are replaced by fixed role markers; all other input bytes and duplicate-key structure are retained.",
        "grammar": "Versioned intent JSON with typed options, authority, structural, platform and path mutations",
        "records": records,
        "sentinel": {**before, "unchanged": True},
        "unopened_paths_remain_absent": True,
    }


def run_campaign(*, seed=DEFAULT_SEED, cases=DEFAULT_CASES, scratch_parent=None, selected=None):
    if type(seed) is not int or type(cases) is not int or not 13 <= cases <= 1024:
        raise ValueError("Use an integer seed and 13–1024 bounded cases")
    mutants = [row for row in MUTANTS if selected is None or row["id"] in selected]
    if not mutants or (selected is not None and set(selected) != {row["id"] for row in mutants}):
        raise ValueError("Choose known critical mutants")
    started = time.monotonic()
    identity = _source()
    result = {
        "format": FORMAT,
        "version": __version__,
        "source": identity,
        "source_sha": identity["commit"],
        "development_only": not identity["clean"],
        "platform": sys.platform,
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "limits": {
            "aggregate_scratch_bytes": MAX_SCRATCH,
            "source_copy_bytes": MAX_COPY,
            "files": MAX_FILES,
            "child_seconds": CHILD_TIMEOUT,
            "campaign_seconds": CAMPAIGN_TIMEOUT,
            "child_log_bytes": MAX_LOG,
        },
        "physical_hardware": "NOT_PERFORMED",
        "selected_mutants": [row["id"] for row in mutants],
        "all_critical_mutants_selected": len(mutants) == len(MUTANTS),
        "mutants": [],
    }
    scratch = None
    result["state"] = "FAIL"
    try:
        with _owned_scratch(scratch_parent) as temporary:
            scratch = temporary
            scratch_identity = scratch.stat()
            source = scratch / "source-copy"
            source.mkdir()
            result["source_copy"] = _copy_source(source)
            result["grammar"] = grammar_campaign(seed, cases, scratch)
            baseline_names = list(
                dict.fromkeys([row["test"] for row in mutants] + list(GUARD_CASES))
            )
            baseline = _child(source, scratch, baseline_names, 0)
            result["baseline"] = {**baseline, "tests": baseline_names}
            if not baseline["success"]:
                raise RuntimeError(
                    "Unmodified behavioral oracles failed; mutation results cannot qualify"
                )
            for index, mutant in enumerate(mutants, 1):
                row = {
                    "id": mutant["id"],
                    "path": mutant["path"],
                    "site_sha256": hashlib.sha256(mutant["before"].encode()).hexdigest(),
                    "oracle": mutant["oracle"],
                    "marker": mutant["marker"],
                    "state": "UNRESOLVED",
                }
                result["mutants"].append(row)
                if time.monotonic() - started > CAMPAIGN_TIMEOUT:
                    raise RuntimeError("Bounded adversarial campaign time budget exceeded")
                path = source / mutant["path"]
                original = path.read_text(encoding="utf-8")
                if original.count(mutant["before"]) != 1:
                    raise RuntimeError(
                        "Mutant %s site changed; review its exact target before qualification"
                        % mutant["id"]
                    )
                mutated = original.replace(mutant["before"], mutant["after"], 1)
                compile(mutated, str(path), "exec")
                try:
                    path.write_text(mutated, encoding="utf-8")
                    observed = _child(source, scratch, [mutant["test"]], index)
                finally:
                    path.write_text(original, encoding="utf-8")
                row["result"] = observed
                row["state"] = classify_result(observed, mutant["test"], mutant["marker"])
                if row["state"] != "KILLED":
                    raise RuntimeError(
                        "Critical mutation evidence " + row["state"] + ": " + mutant["id"]
                    )
            current_identity = scratch.stat()
            if (scratch_identity.st_dev, scratch_identity.st_ino) != (
                current_identity.st_dev,
                current_identity.st_ino,
            ):
                raise RuntimeError("Owned scratch identity changed before cleanup")
            result["scratch_identity_checked"] = True
            result["scratch_final_observed_bytes"], result["scratch_files"] = _tree_size(scratch)
        result["state"] = "PASS"
    except Exception as exc:
        result["failure"] = type(exc).__name__ + ": " + str(exc)
    result.update(
        seconds=round(time.monotonic() - started, 6),
        owned_scratch_removed=scratch is not None and not scratch.exists(),
    )
    if not result["owned_scratch_removed"]:
        result["state"] = "FAIL"
        result["leftover_resources"] = [str(scratch)] if scratch is not None else []
    result["source_after"] = _source()
    result["source_unchanged_during_run"] = result["source_after"] == identity
    if not result["source_unchanged_during_run"]:
        result["state"] = "FAIL"
        result["failure"] = "Source identity or clean state changed during the campaign"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--cases", type=int, default=DEFAULT_CASES)
    parser.add_argument("--scratch-parent", type=Path)
    parser.add_argument("--mutant", choices=[row["id"] for row in MUTANTS], action="append")
    parser.add_argument("--require-clean", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.require_clean and not _source()["clean"]:
            raise RuntimeError("Release qualification requires clean committed source")
        report = run_campaign(
            seed=args.seed,
            cases=args.cases,
            scratch_parent=args.scratch_parent,
            selected=args.mutant,
        )
    except Exception as exc:
        report = {
            "format": FORMAT,
            "version": __version__,
            "source": _source(),
            "state": "FAIL",
            "failure": type(exc).__name__ + ": " + str(exc),
            "seed": args.seed,
            "physical_hardware": "NOT_PERFORMED",
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "state": report["state"],
                "output": str(args.output),
                "mutants": len(report.get("mutants", ())),
                "cases": report.get("grammar", {}).get("cases"),
                "seconds": report.get("seconds"),
                "failure": report.get("failure"),
            },
            sort_keys=True,
        )
    )
    return 0 if report["state"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
