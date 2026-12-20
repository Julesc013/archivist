"""Owned multi-source staging/copy/recovery exercise; capacity domains are modeled.

Payload and metadata I/O, selection, archive building, readback and sealed helper
execution are real ordinary-filesystem operations. This is not a native FS image
or physical tape qualification.
"""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from unittest import mock

from archivist import staging
from approval_helpers import approved_call
from test_core import Fixture


def file_digests(root):
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


def directory_paths(root):
    return {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_dir()}


class PracticalWorkflowTests(Fixture):
    def test_selected_sources_two_stages_verified_disk_copies_and_isolated_readers(self):
        source_roots = [self.source, self.base / "second-source", self.base / "excluded-source"]
        for root in source_roots[1:]:
            root.mkdir()
        for index, root in enumerate(source_roots):
            project = root / ("project-" + str(index))
            project.mkdir()
            (project / "empty").mkdir()
            (project / "empty.bin").touch()
            (project / "file & 雪.bin").write_bytes(bytes([index + 65]) * 131072)
            (project / "name.txt").write_text("source " + str(index), encoding="utf-8")
        originals = [file_digests(root) for root in source_roots]
        directories = [directory_paths(root) for root in source_roots]
        snapshots = [
            approved_call(
                self.app, "scan", {"root": str(root), "backend": "filesystem", "hash_files": True}
            )
            for root in source_roots
        ]
        chosen = [row["snapshot_id"] for row in snapshots[:2]]
        plan = approved_call(
            self.app,
            "plan",
            {
                "snapshots": [row["snapshot_id"] for row in snapshots],
                "policy": {
                    "minimum": 0,
                    "target": 2_000_000,
                    "maximum": 4_000_000,
                    "codec": "none",
                },
            },
        )
        receipt = self.app.call(
            "package_selection", {"plan_id": plan["id"], "criteria": {"snapshot_ids": chosen}}
        )
        # The unselected observation is intentionally offline before build.
        excluded = self.base / "offline-excluded"
        source_roots[2].rename(excluded)
        disks = [
            approved_call(self.app, "destination", {"path": str(self.base / name), "label": name})
            for name in ("stage-a", "stage-b")
        ]

        def modeled_domain(report):
            return "stage-a" if "stage-a" in report["requested_path"] else "stage-b"

        with mock.patch.object(staging, "capacity_domain", modeled_domain):
            pool = self.app.call(
                "staging_pool_save",
                {
                    "label": "Two staging disks",
                    "members": [{"destination_id": disk["id"]} for disk in disks],
                },
            )
            quotes = []
            for snapshot in chosen:
                selection = self.app.call(
                    "package_selection",
                    {"plan_id": plan["id"], "criteria": {"snapshot_ids": [snapshot]}},
                )
                quote = self.app.call(
                    "staging_allocate",
                    {"pool_id": pool["id"], "plan_id": plan["id"], "selection": selection},
                )
                self.assertFalse(quote["unallocated"], quote)
                quotes.append(sum(placement["used"] for placement in quote["placements"]))
            cap = max(quotes) + 8192
            for disk in disks:
                approved_call(
                    self.app,
                    "destination",
                    {"path": disk["path"], "label": disk["label"], "capacity": cap},
                )
            args = {"pool_id": pool["id"], "plan_id": plan["id"], "selection": receipt}
            review = self.app.call("preflight_staging_build", args)
            self.assertEqual(len(review["placements"]), 2, review)
            built = self.app.call("staging_build", {**args, "approval": review["approval"]})
            self.assertEqual(built["state"], "VERIFIED", built)
            self.assertEqual(len(built["sets"]), 2)
        for index, root in enumerate(source_roots[:2]):
            self.assertEqual(file_digests(root), originals[index])
            root.rename(self.base / ("offline-original-" + str(index)))

        replica_roots = []
        archived = {}
        for index, item in enumerate(built["sets"]):
            root = Path(item["path"])
            archived[root] = file_digests(root)
            self.assertEqual(
                self.app.call("verify", {"bundle": str(root)})["state"], "CONTENTS_VERIFIED"
            )
            # Distinct destination directories deliberately avoid overwriting a pre-existing set.
            target = approved_call(
                self.app,
                "destination",
                {
                    "path": str(self.base / ("replica-" + str(index))),
                    "label": "Disk copy " + str(index),
                },
            )
            copy_args = {
                "bundle": str(root),
                "destination": target["id"],
                "expected_plan_id": plan["id"],
            }
            copy_review = self.app.call("preflight_copy", copy_args)
            copied = self.app.call("copy", {**copy_args, "approval": copy_review["approval"]})
            self.assertEqual(copied["state"], "COPY_READBACK")
            replica_roots.append(Path(copy_review["target"]))
            self.assertEqual(file_digests(root), archived[root])

        # Detach the original control workspace and staging paths before recovery.
        for index, item in enumerate(built["sets"]):
            Path(item["path"]).rename(self.base / ("detached-stage-" + str(index)))
        self.workspace.rename(self.base / "offline-workspace")
        scratch = self.base / "independent-scratch"
        scratch.mkdir()
        restored_files = {}
        restored_dirs = set()
        for index, replica in enumerate(replica_roots):
            output = self.base / ("restore-" + str(index))
            for flags, expected in (
                ([], "CONTENTS_VERIFIED"),
                (["--to", str(output)], "RESTORED_VERIFIED"),
            ):
                process = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-S",
                        str(replica / "RESTORE.py"),
                        str(replica),
                        "--scratch",
                        str(scratch),
                        "--yes",
                        *flags,
                    ],
                    cwd=str(scratch),
                    text=True,
                    capture_output=True,
                    timeout=60,
                )
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                self.assertEqual(json.loads(process.stdout)["state"], expected)
            for namespace in output.iterdir():
                self.assertTrue(namespace.is_dir())
                for name, digest in file_digests(namespace).items():
                    self.assertNotIn(name, restored_files)
                    restored_files[name] = digest
                restored_dirs.update(directory_paths(namespace))
        self.assertEqual(restored_files, {**originals[0], **originals[1]})
        self.assertEqual(restored_dirs, directories[0] | directories[1])
        self.assertEqual(file_digests(excluded), originals[2])
        for index in (0, 1):
            self.assertEqual(
                file_digests(self.base / ("offline-original-" + str(index))), originals[index]
            )
