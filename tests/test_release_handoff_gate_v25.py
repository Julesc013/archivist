"""Admission cannot treat local or differently sourced rehearsal as native."""

import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from archivist import __version__
from scripts import prepare_release, qualify_handoff


class HandoffReleaseGateTests(unittest.TestCase):
    def test_missing_native_reports_refuse(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises((FileNotFoundError, ValueError)):
                prepare_release.handoff_evidence(Path(temp), "a" * 40)

    def test_same_host_rehearsal_is_not_native_qualification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in (
                "extension-handoff-windows/producer.json",
                "extension-cross-host-linux/handoff-from-win32.json",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    json.dumps(
                        {
                            "source_commit": "a" * 40,
                            "source_head_sha": "a" * 40,
                            "source_tree_sha": "b" * 40,
                            "source_dirty": False,
                            "product_version": __version__,
                            "state": "PASS",
                            "cleanup": "PASS",
                            "host": "linux",
                            "qualification": "local-rehearsal",
                        }
                    )
                )
            with self.assertRaisesRegex(ValueError, "native evidence"):
                prepare_release.handoff_evidence(root, "a" * 40)

    def fixture_matrix(self, root):
        """Unit-only parser records. No native execution is claimed or retained."""
        counts = {"packages": 134, "selected_packages": 134, "files": 120}
        observed = {}
        common = {
            "source_commit": "a" * 40,
            "source_head_sha": "a" * 40,
            "source_tree_sha": "b" * 40,
            "source_dirty": False,
            "source_unchanged_during_run": True,
            "product_version": __version__,
            "state": "PASS",
            "cleanup": "PASS",
            "physical_media": "NOT_PERFORMED",
            "counts": counts,
        }

        def write(path, row):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(row), encoding="utf-8")

        for source, artifact in qualify_handoff.ARTIFACTS.items():
            stream = root / artifact / "plan.handoff.jsonl"
            stream.parent.mkdir()
            stream.write_bytes(("parser fixture " + source).encode())
            file_hash = hashlib.sha256(stream.read_bytes()).hexdigest()
            control_hash = hashlib.sha256(("control " + source).encode()).hexdigest()
            plan = {"id": "plan-" + "c" * 16, "fingerprint": "d" * 64}
            image = stream.with_name("project.ap2")
            image.write_bytes(("synthetic project " + source).encode())
            transcript = stream.with_name("project-commands.json")
            write(transcript, ["synthetic", source])
            project = {
                "format": "AP2/12",
                "plan_id": plan["id"],
                "plan_fingerprint": plan["fingerprint"],
                "packages": counts["packages"],
                "project_sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                "transcript_sha256": hashlib.sha256(transcript.read_bytes()).hexdigest(),
            }
            observed[stream] = {
                "header": {"producer_host": source, "producer_version": __version__, "plan": plan},
                "counts": counts,
                "sha256": control_hash,
            }
            write(
                stream.with_name("producer.json"),
                {
                    **common,
                    "host": source,
                    "qualification": "native-" + source + "-producer",
                    "file_sha256": file_hash,
                    "control_bytes": stream.stat().st_size,
                    "project": project,
                    "producer_seconds": 0.5,
                    "handoff_sha256": control_hash,
                },
            )
            for target in qualify_handoff.ARTIFACTS:
                write(
                    root
                    / ("extension-cross-host-" + target)
                    / ("handoff-from-" + source + ".json"),
                    {
                        **common,
                        "host": target,
                        "producer_host": source,
                        "qualification": "native-" + source + "-to-" + target,
                        "producer_file_sha256": file_hash,
                        "handoff_sha256": control_hash,
                        "project_replay": {
                            "state": "PASS",
                            "project": project,
                            "commands": 3,
                            "sources_unbound": 2,
                            "membership_sha256": control_hash,
                        },
                        "local_selection_packages": 134,
                        "files_compared": 120,
                        "empty_directories": 2,
                        "expected_content_digest": "c" * 64,
                        "actual_content_digest": "c" * 64,
                        "independent_restore": "PASS",
                        "source_workspace_staging_absent": True,
                        "overlap_refusal_before_bootstrap": True,
                        "build_and_copy_intent_files": "PASS",
                        "seconds": {
                            "reconcile": 1,
                            "build": 2,
                            "register_and_copy": 3,
                            "standalone_restore": 4,
                        },
                        "protected_volume_independence": "NOT_PERFORMED",
                        "actual_client": "NOT_PERFORMED",
                        "refusals": {
                            "changed_content": "HANDOFF_CONTENT_CHANGED",
                            "changed_membership": "HANDOFF_CHANGED",
                            "offline_source": "MISSING_PATH",
                            "no_plan_or_output_published": True,
                            "offline_before_bootstrap": True,
                        },
                    },
                )
        return observed

    def test_admission_requires_every_ordered_pair_and_explicit_refusals(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observed = self.fixture_matrix(root)
            with mock.patch.object(
                qualify_handoff.handoff, "inspect", side_effect=observed.__getitem__
            ):
                result = prepare_release.handoff_evidence(root, "a" * 40)
                self.assertEqual(len(result["matrix"]), 9)
                required = root / "extension-cross-host-darwin/handoff-from-linux.json"
                row = json.loads(required.read_text(encoding="utf-8"))
                row["refusals"]["offline_before_bootstrap"] = False
                required.write_text(json.dumps(row), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "refusal evidence"):
                    prepare_release.handoff_evidence(root, "a" * 40)
                required.unlink()
                with self.assertRaises((FileNotFoundError, ValueError)):
                    prepare_release.handoff_evidence(root, "a" * 40)

    def test_changed_original_control_bytes_refuse(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observed = self.fixture_matrix(root)
            path = root / "extension-handoff-linux/plan.handoff.jsonl"
            path.write_bytes(b"changed fixture")
            with mock.patch.object(
                qualify_handoff.handoff, "inspect", side_effect=observed.__getitem__
            ):
                with self.assertRaisesRegex(ValueError, "original control bytes"):
                    prepare_release.handoff_evidence(root, "a" * 40)

    def test_changed_project_or_incomplete_command_replay_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            observed = self.fixture_matrix(root)
            folder = root / "extension-handoff-linux"
            with mock.patch.object(
                qualify_handoff.handoff, "inspect", side_effect=observed.__getitem__
            ):
                for name in ("project.ap2", "project-commands.json"):
                    path = folder / name
                    original = path.read_bytes()
                    path.write_bytes(b"replaced")
                    with self.assertRaisesRegex(ValueError, "project or reference commands"):
                        prepare_release.handoff_evidence(root, "a" * 40)
                    path.write_bytes(original)
                path = root / "extension-cross-host-linux/handoff-from-win32.json"
                result = json.loads(path.read_text())
                for key, wrong in (("commands", 2), ("membership_sha256", "0" * 64)):
                    report = result["project_replay"]
                    saved = report[key]
                    report[key] = wrong
                    path.write_text(json.dumps(result), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "editable project replay"):
                        prepare_release.handoff_evidence(root, "a" * 40)
                    report[key] = saved
