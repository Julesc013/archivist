"""Standalone reader approval boundaries; native tests use an in-memory model."""

import contextlib
import io
import json
from unittest import mock

from test_core import Fixture
from test_linux_tape import MemoryDrive
from archivist import linux_tape, transport_reader


class IndependentTransportApprovalTests(Fixture):
    def image(self):
        root = self.base / "transport-image"
        root.mkdir()
        (root / "DEVICE.json").write_text(
            json.dumps({"format": "ArchivistTapeImage/1", "volume_id": "a" * 32}),
            encoding="ascii",
        )
        return root

    def test_output_default_denial_precedes_creation(self):
        image = self.image()
        output = self.base / "extracted"
        before = (image / "DEVICE.json").read_bytes()
        with self.assertRaisesRegex(transport_reader.TransportError, "explicit write approval"):
            transport_reader.inspect_volume(image, output=output)
        self.assertFalse(output.exists())
        self.assertEqual((image / "DEVICE.json").read_bytes(), before)

    def test_lower_level_extraction_helper_cannot_create_unapproved_output(self):
        output = self.base / "extracted"
        with self.assertRaisesRegex(transport_reader.TransportError, "approved output scope"):
            transport_reader.read_tape_file(self.base / "file.tar", {}, "group", output=output)
        self.assertFalse(output.exists())

    def test_changed_source_or_parent_invalidates_review_without_output(self):
        for changed in ("source", "parent"):
            with self.subTest(changed=changed):
                image = self.base / (changed + "-image")
                image.mkdir()
                device = image / "DEVICE.json"
                device.write_text(
                    json.dumps({"format": "ArchivistTapeImage/1", "volume_id": "a" * 32}),
                    encoding="ascii",
                )
                parent = self.base / (changed + "-output")
                parent.mkdir()
                output = parent / "extracted"
                review = transport_reader.write_review(image, output)
                self.assertFalse(output.exists())
                if changed == "source":
                    device.write_text(
                        json.dumps({"format": "ArchivistTapeImage/1", "volume_id": "b" * 32}),
                        encoding="ascii",
                    )
                else:
                    parent.rename(self.base / "previous-output-parent")
                    parent.mkdir()
                with self.assertRaisesRegex(transport_reader.TransportError, "changed"):
                    transport_reader.inspect_volume(
                        image, output=output, write_approval=review["approval"]
                    )
                self.assertFalse(output.exists())

    def test_noninteractive_main_shows_review_and_refuses_unapproved_output(self):
        image = self.image()
        output = self.base / "extracted"
        errors = io.StringIO()
        with mock.patch.object(transport_reader.sys.stdin, "isatty", return_value=False):
            with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
                result = transport_reader.main([str(image), "--output", str(output)])
        self.assertEqual(result, 1)
        self.assertIn('"role": "transport-recovery"', errors.getvalue())
        self.assertIn("explicit approval", errors.getvalue())
        self.assertFalse(output.exists())


class IndependentNativeApprovalTests(Fixture):
    def session(self):
        drive = MemoryDrive()
        session = drive.factory("/dev/nst0")
        session.bind("DRIVE-A", "MEDIA-A")
        return drive, session

    def arguments(self, output, *extra):
        return [
            "/dev/nst0",
            "--output",
            str(output),
            "--expected-drive-serial",
            "DRIVE-A",
            "--expected-medium-serial",
            "MEDIA-A",
            "--max-bytes",
            "100000",
            *extra,
        ]

    def test_capture_requires_approval_before_output_or_tape_read(self):
        drive, session = self.session()
        output = self.base.resolve() / "capture"
        with self.assertRaisesRegex(linux_tape.NativeTapeError, "explicit write approval"):
            linux_tape.capture(session, output, 100000)
        self.assertEqual(drive.events, [])
        self.assertFalse(output.exists())

    def test_capture_rejects_changed_parent_or_medium_before_read(self):
        for changed in ("parent", "medium"):
            with self.subTest(changed=changed):
                drive, session = self.session()
                parent = self.base.resolve() / (changed + "-output")
                parent.mkdir()
                output = parent / "capture"
                review = linux_tape.write_review(session, output, 100000)
                self.assertFalse(output.exists())
                if changed == "parent":
                    parent.rename(self.base / "previous-output-parent")
                    parent.mkdir()
                else:
                    session.bound["medium"]["serial"] = "MEDIA-CHANGED"
                with self.assertRaisesRegex(linux_tape.NativeTapeError, "changed"):
                    linux_tape.capture(session, output, 100000, write_approval=review["approval"])
                self.assertEqual(drive.events, [])
                self.assertFalse(output.exists())

    def test_unapproved_main_opens_only_for_observation_without_controls(self):
        drive = MemoryDrive()
        output = self.base.resolve() / "capture"
        errors = io.StringIO()
        with mock.patch.object(linux_tape, "LinuxTape", side_effect=drive.factory) as factory:
            with mock.patch.object(linux_tape.sys.stdin, "isatty", return_value=False):
                with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
                    result = linux_tape.main(self.arguments(output, "--rewind"))
        self.assertEqual(result, 1)
        factory.assert_called_once_with("/dev/nst0")
        self.assertEqual(drive.events, ["close"])
        self.assertIn('"role": "native-tape-capture"', errors.getvalue())
        self.assertIn("explicit approval", errors.getvalue())
        self.assertFalse(output.exists())

    def test_explicit_main_approval_allows_only_selected_capture(self):
        drive = MemoryDrive()
        output = self.base.resolve() / "capture"
        with mock.patch.object(linux_tape, "LinuxTape", side_effect=drive.factory) as factory:
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(
                io.StringIO()
            ):
                result = linux_tape.main(self.arguments(output, "--yes"))
        self.assertEqual(result, 2, "An empty modeled tape remains incomplete")
        self.assertEqual(
            factory.call_args_list, [mock.call("/dev/nst0"), mock.call("/dev/nst0", controls=True)]
        )
        self.assertTrue((output / "tape" / "000000.tar").is_file())
        self.assertIn("reserve", drive.events)
        self.assertIn("read", drive.events)
        self.assertNotIn("write", drive.events)
        self.assertNotIn("filemark", drive.events)

    def test_reopened_attachment_is_revalidated_before_acquire(self):
        drive = MemoryDrive()
        output = self.base.resolve() / "capture"
        calls = []

        def open_session(device, **options):
            session = drive.factory(device, **options)
            calls.append(options)
            if len(calls) == 2:
                original = session.observe

                def changed_observation():
                    value = original()
                    value["node"]["inode"] += 1
                    return value

                session.observe = changed_observation
            return session

        with mock.patch.object(linux_tape, "LinuxTape", side_effect=open_session):
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(
                io.StringIO()
            ):
                result = linux_tape.main(self.arguments(output, "--yes"))
        self.assertEqual(result, 1)
        self.assertEqual(calls, [{}, {"controls": True}])
        self.assertNotIn("reserve", drive.events)
        self.assertNotIn("read", drive.events)
        self.assertFalse(output.exists())
