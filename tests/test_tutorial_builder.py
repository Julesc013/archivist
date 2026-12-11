"""Tutorial release evidence must bind clean source and original image bytes."""

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
import zipfile
import zlib

from scripts import build_tutorial


def synthetic_operation_details():
    """Parser fixtures only; these values are not native browser observations."""
    return {
        "status": "PASS",
        "passive_no_task_submission": True,
        "source_payloads_unchanged": True,
        "workspace_authority_granted": False,
        "exact_command_copy": True,
        "redacted_summary_copy": True,
        "redacted_structured_copy": True,
        "clipboard_success_and_denial": "Controlled adapters in synthetic parser fixture",
        "clipboard_fallback_selectable": True,
        "stale_cached_revision_disables_command": True,
        "form_retained": True,
        "keyboard_focus_contained": True,
        "task_draft_visible": True,
        "task_inspector_nonmodal": True,
        "inspector_focus_return": True,
        "edited_draft_permanently_stales_copy": True,
        "text_scale_method": "Actual CSS root-font resizing, not native browser zoom",
        "text_scale_layout": [
            {
                "percent": percent,
                "font_px": 16 * percent / 100,
                "page_width": 1440,
                "document_width": 1440,
                "draft_width": 400,
                "draft_scroll_width": 400,
                "inspector_width": 500,
                "inspector_scroll_width": 500,
                "back_reachable": True,
            }
            for percent in (100, 150, 200)
        ],
        "forced_color_layout": {
            "state": "PASS",
            "focus_outline": True,
            "contrast": [
                {"selector": s, "ratio": 5.0}
                for s in ("#dialog-title", "#dialog-cancel", "#task-inspector-title")
            ],
        },
        "zoom_method": "Native browser zoom was not invoked or qualified; synthetic parser fixture.",
        "geometries": [
            {
                "width": width,
                "height": height,
                "left": 1,
                "right": width - 1,
                "top": 1,
                "bottom": height - 1,
                "body_scroll_width": width - 4,
                "body_client_width": width - 4,
                "draft_scroll_width": width - 4,
                "draft_client_width": width - 4,
                "task_content_height": 220,
                "layout": "split" if width >= 1050 else "stacked",
                "back_reachable": True,
                "page_scroll_width": width,
                "device_pixel_ratio": 1,
            }
            for width, height in (
                (1366, 768),
                (683, 384),
                (320, 700),
                (390, 700),
                (480, 600),
                (768, 860),
                (1024, 700),
                (1280, 800),
                (1920, 1080),
                (2560, 1200),
            )
        ],
        "contrast_pairs": [
            {"theme": theme, "foreground": foreground, "background": background, "ratio": 5.0}
            for theme in ("light", "dark")
            for foreground, background in (
                [
                    (fg, bg)
                    for fg in ("ink", "muted", "danger", "warning", "good", "accent")
                    for bg in ("surface", "bg")
                ]
                + [("accent-ink", "accent")]
            )
        ],
    }


def synthetic_usability():
    """Strict parser test data, never native execution evidence."""
    from scripts.release_support import STARTUP_CASES, STARTUP_CONTROLS, REVIEW_CONTROLS

    def colors(selectors):
        return [
            {
                "selector": selector,
                "foreground": [0, 0, 0],
                "background": [255, 255, 255],
                "ratio": 21.0,
            }
            for selector in selectors
        ]

    digests = {
        "sample.txt": hashlib.sha256(b"Archivist first-use smoke\n").hexdigest(),
        "資料.bin": hashlib.sha256(bytes(range(256))).hexdigest(),
    }
    return {
        "status": "PASS",
        "startup_cases": [
            {
                "preference": preference,
                "system": system,
                "width": width,
                "height": height,
                "scroll_width": width,
                "scheme": system if preference == "system" else preference,
                "focus_outline": True,
                "approval_reachable": True,
                "workspace_absent_after_review": True,
                "initial": colors(STARTUP_CONTROLS),
                "reviewed": colors(REVIEW_CONTROLS),
            }
            for preference, system, width, height in STARTUP_CASES
        ],
        "first_use": {
            "status": "PASS",
            "viewport": [830, 860],
            "appearance": "dark",
            "empty_state_actions": True,
            "missing_path_error_visible": True,
            "error_colors": colors(("#dialog-error", "#dialog-submit")),
            "dialog_layout": [
                {
                    "width": width,
                    "height": height,
                    "confirmation_visible_and_uncovered": True,
                    "colors": colors(("#dialog-title", "#dialog-submit", "#dialog-cancel")),
                }
                for width, height in ((830, 860), (390, 700))
            ],
            "source_files": digests,
            "restored_files": dict(digests),
            "empty_directory_restored": True,
            "source_bytes_unchanged": True,
            "staging_retained": True,
            "archive_verification_visible": True,
            "new_outputs_absent_before_confirmation": True,
            "build_state": "COMPLETE",
            "copy_state": "COPY_READBACK",
            "restore_state": "RESTORED_VERIFIED",
            "physical_tape_qualification": "NOT_PERFORMED",
        },
    }


def synthetic_tutorial_images(root):
    """Write test-only PNG parser fixtures, never native browser evidence."""

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    image = (
        build_tutorial.PNG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 100, 100, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\xff\xff" * 100) * 100))
        + chunk(b"IEND", b"")
    )
    root.mkdir(parents=True, exist_ok=True)
    records = []
    for filename in sorted(build_tutorial.REQUIRED_IMAGES):
        (root / filename).write_bytes(image)
        records.append(
            {
                "file": filename,
                "sha256": hashlib.sha256(image).hexdigest(),
                "title": "<script>Untrusted title</script>",
                "explanation": "Synthetic bounded evidence parser fixture.",
                "capture_target": "synthetic parser fixture; no browser was run",
            }
        )
    return records


class TutorialBuilderTests(unittest.TestCase):
    def fixture(self, root):
        report = {
            "status": "PASS",
            "source_commit": "a" * 40,
            "source_dirty": False,
            "javascript_errors": [],
            "product_version": "synthetic-fixture",
            "browser": "synthetic",
            "screenshots": synthetic_tutorial_images(root),
            **{key: {"status": "PASS"} for key in build_tutorial.WORKFLOWS},
            "operation_details_workflow": synthetic_operation_details(),
            "usability_workflow": synthetic_usability(),
            "workspace_permission_workflow": {
                "status": "PASS",
                "startup_created_workspace": False,
                "review_created_workspace": False,
                "path_edit_revoked_review": True,
                "explicit_confirmation_created_workspace": True,
                "unapproved_other_path_created": False,
            },
        }
        self.save(root, report)
        return report

    @staticmethod
    def save(root, report):
        (root / "gui-validation.json").write_text(json.dumps(report), encoding="utf-8")

    def test_self_contained_html_preserves_hash_bound_images_and_escapes_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            result = build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
            with zipfile.ZipFile(result["path"]) as archive:
                page = archive.read("archivist-tutorial.html").decode()
                self.assertNotIn("<script>", page)
                self.assertIn("&lt;script&gt;Untrusted title", page)
                self.assertEqual(
                    page.count("data:image/png;base64,"), len(build_tutorial.REQUIRED_IMAGES)
                )
                for line in archive.read("SHA256SUMS").decode().splitlines():
                    expected, name = line.split("  ", 1)
                    self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), expected)
                self.assertFalse(
                    json.loads(archive.read("tutorial-evidence.json"))[
                        "physical_hardware_qualified"
                    ]
                )

    def test_dirty_or_different_source_cannot_become_a_release_tutorial(self):
        for field, value in (("source_dirty", True), ("source_commit", "b" * 40)):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                report = self.fixture(root)
                report[field] = value
                self.save(root, report)
                with self.assertRaisesRegex(ValueError, "exact clean qualified source"):
                    build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
                self.assertFalse((root / "tutorial.zip").exists())

    def test_failed_or_incomplete_workflow_does_not_publish(self):
        for workflow in (
            "workspace_permission_workflow",
            "collection_restore_workflow",
            "archive_fleet_workflow",
            "history_maintenance_workflow",
        ):
            with self.subTest(workflow=workflow), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                report = self.fixture(root)
                report[workflow]["status"] = "NOT_RUN"
                self.save(root, report)
                with self.assertRaisesRegex(ValueError, "Missing passing browser workflow"):
                    build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
                report["status"] = "FAILED"
                self.save(root, report)
                with self.assertRaisesRegex(ValueError, "successful browser"):
                    build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
                self.assertFalse((root / "tutorial.zip").exists())

    def test_fleet_and_history_frames_cannot_be_replaced_by_unrelated_images(self):
        for filename in (
            "tutorial-00-workspace-permission.png",
            "tutorial-29-offline-catalogue.png",
            "tutorial-30-batch-review.png",
            "tutorial-31-batch-complete.png",
            "tutorial-32-history-compaction.png",
        ):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                report = self.fixture(root)
                # Preserve the inventory count and valid image digest. Exact
                # workflow frames must still be required independently.
                frame = next(row for row in report["screenshots"] if row["file"] == filename)
                replacement = "unrelated-tutorial-frame.png"
                (root / replacement).write_bytes((root / filename).read_bytes())
                frame["file"] = replacement
                self.save(root, report)
                with self.assertRaisesRegex(ValueError, "Missing required tutorial screenshots"):
                    build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
                self.assertFalse((root / "tutorial.zip").exists())

    def test_workspace_pass_label_requires_actual_permission_boundary_facts(self):
        for key, changed in (
            ("startup_created_workspace", True),
            ("review_created_workspace", True),
            ("path_edit_revoked_review", False),
            ("explicit_confirmation_created_workspace", False),
            ("unapproved_other_path_created", True),
            ("startup_created_workspace", 0),
        ):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                report = self.fixture(root)
                report["workspace_permission_workflow"][key] = changed
                self.save(root, report)
                with self.assertRaisesRegex(ValueError, "workspace_permission_workflow"):
                    build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
                self.assertFalse((root / "tutorial.zip").exists())

    def test_changed_image_and_unsafe_name_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = self.fixture(root)
            (root / report["screenshots"][0]["file"]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "digest differs"):
                build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
            report["screenshots"][0]["file"] = "../outside.png"
            self.save(root, report)
            with self.assertRaisesRegex(ValueError, "Unsafe or duplicate"):
                build_tutorial.build(root, root / "tutorial.zip", "a" * 40)

    def test_missing_screenshot_is_refused_and_existing_output_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = self.fixture(root)
            report["screenshots"].pop()
            self.save(root, report)
            with self.assertRaisesRegex(ValueError, "complete screenshot inventory"):
                build_tutorial.build(root, root / "tutorial.zip", "a" * 40)
            self.fixture(root)
            output = root / "tutorial.zip"
            output.write_bytes(b"keep existing")
            with self.assertRaises(FileExistsError):
                build_tutorial.build(root, output, "a" * 40)
            self.assertEqual(output.read_bytes(), b"keep existing")


if __name__ == "__main__":
    unittest.main()
