"""End-to-end complete-group transport with deterministic device faults."""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path
from unittest import mock
from test_core import Fixture, ROOT
from archivist import (
    catalogue_format,
    cli,
    linux_tape,
    recovery,
    storage_capabilities,
    tape_transport,
    transport_reader,
    web,
)
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import MAX_AGGREGATE, Problem


class VolumeFitTests(unittest.TestCase):
    def setUp(self):
        self.helpers = tape_transport._bootstrap_objects()
        self.set_id = "a" * 32

    def fit(self, capacity=10**15):
        volume = dict(groups=[], sequence=11, volume_id="b" * 32, reserve=13, capacity=capacity)
        return tape_transport._VolumeFit(volume, self.set_id, self.helpers)

    @staticmethod
    def group(index):
        return dict(
            group_id=f"{index:064x}",
            bytes=(1 + index % 101) * 10240,
            required_features=[transport_reader.PATH_FEATURE] if index % 19 == 13 else [],
        )

    def exact(self, fit):
        groups = fit.volume["groups"]
        head, tail = tape_transport._volume_records(fit.volume, groups, self.set_id, 11)
        self.assertEqual(fit.head, len(transport_reader.canonical(head)))
        self.assertEqual(fit.tail, len(transport_reader.canonical(tail)))
        self.assertEqual(
            fit.total,
            sum(item["bytes"] for item in groups)
            + tape_transport.tar_length(tape_transport._bootstrap_entries(head))
            + tape_transport.tar_length([tape_transport._control("TERMINAL.json", tail)]),
        )

    def test_growth_including_padding_and_feature_changes_matches_the_writer(self):
        fit = self.fit()
        for i in range(1024):
            self.assertTrue(fit.place(self.group(i)))
            if i < 20 or i in (98, 99, 100, 123, 255, 511, 998, 999, 1000, 1023):
                self.exact(fit)
        for delta, accepted in ((-1, False), (0, True)):
            limited = self.fit(capacity=fit.total + 13 + delta)
            for i in range(1023):
                self.assertTrue(limited.place(self.group(i)))
            self.assertEqual(limited.place(self.group(1023)), accepted)
            self.exact(limited)

    def test_partial_volume_keeps_previous_state_at_each_reader_boundary(self):
        full = self.fit()
        for i in range(10):
            self.assertTrue(full.place(self.group(i)))
        self.assertGreater(full.tail, full.head)
        for field, amount in (("MAX_JSON", full.tail), ("MAX_FILES", 12)):
            for delta in (-1, 0):
                with self.subTest(field=field, delta=delta), mock.patch.object(
                    transport_reader, field, amount + delta
                ):
                    first = self.fit()
                    for i in range(9):
                        self.assertTrue(first.place(self.group(i)))
                    self.assertEqual(first.place(self.group(9)), delta == 0)
                    self.exact(first)
                    self.assertFalse(first.place(self.group(10)))
                    self.exact(first)
                    second = self.fit()
                    self.assertTrue(second.place(self.group(10)))
                    self.exact(second)
        with mock.patch.object(transport_reader, "MAX_JSON", 12):
            with self.assertRaises(Problem) as invalid:
                tape_transport._control("GROUP.json", {"identifier": "too long"})
            self.assertEqual(invalid.exception.code, "TAPE_RECORD")


class TapeTransportTests(Fixture):
    def test_volume_count_negotiates_reader_sequence_limit_before_inspection(self):
        marker = RuntimeError("accepted media count")
        with mock.patch.object(recovery, "inspect", side_effect=marker):
            for count in (1001, transport_reader.MAX_FILES):
                with self.assertRaisesRegex(RuntimeError, "accepted media count"):
                    tape_transport.preflight(None, ["staged"], [None] * count)
            with self.assertRaises(Problem) as caught:
                tape_transport.preflight(
                    None, ["staged"], [None] * (transport_reader.MAX_FILES + 1)
                )
            self.assertEqual(caught.exception.code, "TAPE_MEDIA")

    def portable_roundtrip(self, parity_percent=0):
        expected = {
            "Small App 日本語/data.txt": b"portable anchored package " * 1000,
            ("Long " + "a" * 90 + "/payload.bin"): bytes(range(256)) * 100,
        }
        for name, data in expected.items():
            self.file(name, data)
        plan = self.plan(minimum=0, target=30000, maximum=60000)
        built = self.build(plan, parity_percent=parity_percent)
        staged = Path(built["path"])
        index = json.loads((staged / "ARCHIVE.json").read_text())
        namespace = index["sources"][0]["namespace"]
        media = [
            {
                "id": "portable",
                "path": str(self.base / "portable-image"),
                "capacity": 10000000,
                "reserve": 1000,
            }
        ]
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [str(staged)], media)
            result = tape_transport.write(store, [str(staged)], media, review["approval"])
        self.assertEqual(result["state"], "TRANSPORT_READBACK_VERIFIED")
        image = Path(media[0]["path"])
        tape_files = sorted((image / "tape").glob("*.tar"))
        self.assertEqual(sum(path.stat().st_size for path in tape_files), review["required_bytes"])
        self.assertTrue(all(path.stat().st_size % 10240 == 0 for path in tape_files))
        self.assertEqual(
            sum(path.stat().st_size for path in image.rglob("*") if path.is_file()),
            review["volumes"][0]["image_file_bytes"],
        )
        bootstrap = linux_tape._bootstrap(tape_files[0])
        self.assertEqual(bootstrap["required_features"], [transport_reader.PATH_FEATURE])
        names, pax_paths = [], []
        for path in tape_files:
            with tarfile.open(path) as archive:
                for member in archive:
                    names.append(member.name)
                    if "path" in member.pax_headers:
                        pax_paths.append(member.name)
        self.assertTrue(any("Small App 日本語" in name for name in names))
        self.assertTrue(any(len(name.encode("utf-8")) > 100 for name in pax_paths))
        self.assertTrue(any("日本語" in name for name in pax_paths))
        if parity_percent:
            self.assertTrue(any("recovery.vol" in name and "+" in name for name in names))
        shutil.rmtree(self.source)
        shutil.rmtree(self.workspace)
        shutil.rmtree(staged)
        extracted = self.base / "portable-extracted"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                str(image / "READ_TAPE.py"),
                str(image),
                "--yes",
                "--output",
                str(extracted),
            ],
            capture_output=True,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr.decode())
        report = json.loads(process.stdout)
        self.assertEqual(report["state"], "READBACK_VERIFIED")
        found = {}
        for number, group in enumerate(report["groups"]):
            root = Path(group["output"])
            restored = self.base / ("portable-restored-" + str(number))
            process = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(root / "RESTORE.py"),
                    "--scratch",
                    str(self.standalone_scratch()),
                    "--yes",
                    str(root),
                    "--to",
                    str(restored),
                ],
                capture_output=True,
                check=False,
            )
            self.assertEqual(process.returncode, 0, process.stderr.decode())
            if parity_percent:
                self.assertEqual(json.loads(process.stdout)["parity_state"], "VERIFIED")
            for path in (restored / namespace).rglob("*"):
                if path.is_file():
                    relative = path.relative_to(restored / namespace).as_posix()
                    self.assertNotIn(relative, found)
                    found[relative] = path.read_bytes()
        self.assertEqual(found, expected)

    def test_paged_catalogues_roundtrip_through_transport_images(self):
        with mock.patch.object(catalogue_format, "_fits_inline", return_value=False):
            self.portable_roundtrip()

    def test_portable_anchor_paths_and_pax_headers_roundtrip_with_exact_byte_budget(self):
        self.portable_roundtrip()

    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_real_par2_volume_names_and_portable_paths_recover_independently(self):
        self.portable_roundtrip(parity_percent=5)

    def prepare(self):
        self.file("project-A/data.txt", b"first project " * 2000)
        self.file("project-B/data.txt", b"second project " * 2000)
        plan = self.plan(minimum=0, target=30000, maximum=60000)
        built = self.build(plan)
        media = [
            {
                "id": "cartridge-A",
                "path": str(self.base / "tape-A"),
                "capacity": 10_000_000,
                "reserve": 1000,
            }
        ]
        return built, media

    def test_medium_budget_is_independent_of_each_transport_file_limit(self):
        built, media = self.prepare()
        medium = media[0]
        bundles = [built["path"]]
        capacity = 8 * 10**21 + 1
        medium.update(capacity=capacity, reserve=capacity - 10_000_000)
        media_path = self.base / "wide.json"
        media_path.write_text(json.dumps(media), encoding="ascii")
        with contextlib.redirect_stdout(io.StringIO()):
            planned = cli.execute(
                [
                    "--yes",
                    "--workspace",
                    str(self.workspace),
                    "--quiet",
                    "--json",
                    "transport-plan",
                    "--bundle",
                    built["path"],
                    "--media",
                    str(media_path),
                ]
            )
        options = dict(bundles=bundles, media=media)
        for action in ("preflight_transport_write", "transport_write"):
            decoded = web.desktop_arguments(action, web.desktop_values(options))
            self.assertEqual(decoded, options)
            with self.assertRaises(Problem):
                web.desktop_arguments(action, options)
        desktop = self.app.call("preflight_transport_write", decoded)
        self.assertEqual(desktop["approval"], planned["approval"])
        self.assertEqual(planned["volumes"][0]["capacity"], capacity)
        with Store(self.workspace) as store:
            for amount in (True, -1, medium["reserve"], MAX_AGGREGATE + 1):
                with self.subTest(amount=amount), self.assertRaises(Problem) as caught:
                    tape_transport.preflight(store, bundles, [dict(medium, capacity=amount)])
                self.assertEqual(caught.exception.code, "TAPE_CAPACITY")
            checked = tape_transport.preflight(store, bundles, media)
            self.assertEqual(checked["volumes"], planned["volumes"])
            result = tape_transport.write(store, bundles, media, checked["approval"])
        self.assertEqual(result["state"], "TRANSPORT_READBACK_VERIFIED")
        root = Path(medium["path"])
        device = transport_reader.read_record(root / "DEVICE.json")
        for field in ("capacity", "reserve"):
            self.assertEqual(device[field + "_decimal"], str(medium[field]))
            self.assertNotIn(field, device)
        self.assertEqual(
            checked["volumes"][0]["image_file_bytes"],
            sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
        )

    def test_image_budget_includes_every_written_sidecar_and_helper(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [built["path"]], media)
            tape_transport.write(store, [built["path"]], media, review["approval"])
        root = Path(media[0]["path"])
        actual = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        volume = review["volumes"][0]
        self.assertEqual(volume["image_file_bytes"], actual)
        self.assertEqual(volume["image_required_bytes"], actual + tape_transport.MODEL_OVERHEAD)
        self.assertGreater(
            volume["image_sidecar_bytes"],
            (root / "READ_TAPE.py").stat().st_size + (root / "READ_NATIVE_TAPE.py").stat().st_size,
        )

    def test_shared_btrfs_subvolume_capacity_cannot_be_counted_twice(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            initial = tape_transport.preflight(store, [built["path"]], media)
            groups = initial["volumes"][0]["groups"]
            limit = (
                max(g["bytes"] for g in groups)
                + initial["volumes"][0]["bootstrap_bytes"]
                + initial["volumes"][0]["terminal_bytes"]
            )
            roots = []
            for number in range(len(groups)):
                parent = self.base / ("subvolume-" + str(number))
                parent.mkdir()
                roots.append(
                    {
                        "id": str(number),
                        "path": str(parent / "image"),
                        "capacity": limit,
                        "reserve": 0,
                    }
                )
            real_inspect = storage_capabilities.inspect_path

            def report(path, role):
                value = real_inspect(path, role)
                value["filesystem"].update(
                    driver="btrfs", source="/dev/shared-volume", volume_id=str(path)
                )
                value["identity"]["device"] = str(path)
                value["free_bytes"] = limit + 180000
                return value

            with mock.patch.object(storage_capabilities, "inspect_path", side_effect=report):
                with self.assertRaises(Problem) as caught:
                    tape_transport.preflight(store, [built["path"]], roots)
        self.assertEqual(caught.exception.code, "TAPE_IMAGE_SPACE")
        self.assertFalse(any(Path(item["path"]).exists() for item in roots))

    def test_existing_tar_only_free_space_is_insufficient_for_sidecars(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            initial = tape_transport.preflight(store, [built["path"]], media)
            real_inspect = storage_capabilities.inspect_path

            def report(path, role):
                value = real_inspect(path, role)
                value["free_bytes"] = initial["required_bytes"] + tape_transport.MODEL_OVERHEAD
                return value

            with mock.patch.object(storage_capabilities, "inspect_path", side_effect=report):
                with self.assertRaises(Problem) as caught:
                    tape_transport.preflight(store, [built["path"]], media)
        self.assertEqual(caught.exception.code, "TAPE_IMAGE_SPACE")
        self.assertFalse(Path(media[0]["path"]).exists())

    def test_verified_staging_spans_complete_groups_with_exact_per_group_overhead(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            initial = tape_transport.preflight(store, [built["path"]], media)
            groups = initial["volumes"][0]["groups"]
            self.assertGreaterEqual(len(groups), 2)
            maximum_group = max(g["bytes"] for g in groups)
            for group in groups:
                self.assertGreater(group["recovery_kit_bytes"], 0)
                self.assertGreater(group["bytes"], group["object_bytes"])
            small_media = [
                {
                    "id": "cartridge-" + str(i),
                    "path": str(self.base / ("tape-" + str(i))),
                    "capacity": maximum_group
                    + initial["volumes"][0]["bootstrap_bytes"]
                    + initial["volumes"][0]["terminal_bytes"],
                    "reserve": 0,
                }
                for i in range(len(groups))
            ]
            review = tape_transport.preflight(store, [built["path"]], small_media)
            self.assertEqual(sum(bool(v["groups"]) for v in review["volumes"]), len(groups))
            result = tape_transport.write(store, [built["path"]], small_media, review["approval"])
        self.assertEqual(result["state"], "TRANSPORT_READBACK_VERIFIED")
        self.assertEqual(len(result["volumes"]), len(groups))
        self.assertTrue(Path(built["path"]).exists())
        for volume, expected in zip(result["volumes"], review["volumes"]):
            used = sum(p.stat().st_size for p in (Path(volume["path"]) / "tape").glob("*.tar"))
            self.assertEqual(used, expected["required_bytes"])
            self.assertLessEqual(used, expected["capacity"])
            output = self.base / ("restore-" + expected["id"])
            extraction = transport_reader.write_review(volume["path"], output)
            readback = transport_reader.inspect_volume(
                volume["path"], output=output, write_approval=extraction["approval"]
            )
            for group in readback["groups"]:
                checked = recovery.run(group["output"])
                self.assertEqual(checked["state"], "CONTENTS_VERIFIED")

    def test_standalone_image_recovery_with_original_sources_and_workspace_absent(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [built["path"]], media)
            tape_transport.write(store, [built["path"]], media, review["approval"])
        shutil.rmtree(self.source)
        shutil.rmtree(self.workspace)
        shutil.rmtree(Path(built["path"]))
        image = Path(media[0]["path"])
        output = self.base / "independent"
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(image / "READ_TAPE.py"),
                str(image),
                "--yes",
                "--output",
                str(output),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        for group in report["groups"]:
            path = Path(group["output"])
            checked = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(path / "RESTORE.py"),
                    "--scratch",
                    str(self.standalone_scratch()),
                    "--yes",
                    str(path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr.decode())

    def test_end_of_medium_mid_group_retains_prior_groups_and_refuses_retry(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [built["path"]], media)
            first = review["volumes"][0]["groups"][0]["bytes"]
            with self.assertRaises(Problem) as caught:
                tape_transport.write(
                    store,
                    [built["path"]],
                    media,
                    review["approval"],
                    _faults={
                        "fail_after_bytes": review["volumes"][0]["bootstrap_bytes"] + first + 512
                    },
                )
            self.assertEqual(caught.exception.code, "TAPE_UNCERTAIN")
            readback = transport_reader.inspect_volume(media[0]["path"])
            self.assertEqual(readback["state"], "INCOMPLETE")
            self.assertEqual(len(readback["groups"]), 1)
            with self.assertRaises(Problem) as refused:
                tape_transport.preflight(store, [built["path"]], media)
            self.assertEqual(refused.exception.code, "TAPE_EXISTING")
        self.assertTrue(Path(built["path"]).exists())

    def test_filemark_failure_never_marks_group_complete(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [built["path"]], media)
            with self.assertRaisesRegex(OSError, "filemark"):
                tape_transport.write(
                    store, [built["path"]], media, review["approval"], _faults={"filemark_at": 1}
                )
        readback = transport_reader.inspect_volume(media[0]["path"])
        self.assertEqual(readback["state"], "INCOMPLETE")
        self.assertEqual(readback["groups"], [])

    def test_changed_approval_and_source_overlap_refuse_before_creating_image(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            tape_transport.preflight(store, [built["path"]], media)
            with self.assertRaises(Problem) as caught:
                tape_transport.write(store, [built["path"]], media, "0" * 64)
            self.assertEqual(caught.exception.code, "APPROVAL")
            self.assertFalse(Path(media[0]["path"]).exists())
            media[0]["path"] = str(self.source / "unsafe")
            with self.assertRaises(Problem) as caught:
                tape_transport.preflight(store, [built["path"]], media)
            self.assertEqual(caught.exception.code, "DEST_SOURCE")
            self.assertFalse((self.source / "unsafe").exists())

    def test_cancellation_before_start_writes_nothing(self):
        built, media = self.prepare()
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [built["path"]], media)
            progress = Progress()
            progress.cancelled.set()
            with self.assertRaises(Problem) as caught:
                tape_transport.write(store, [built["path"]], media, review["approval"], progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertFalse(Path(media[0]["path"]).exists())

    def test_cli_and_application_share_preflight_write_inspect_and_recovery(self):
        built, media = self.prepare()
        media_file = self.base / "media.json"
        media_file.write_text(json.dumps(media), encoding="utf-8")
        arguments = ["--yes", "--workspace", str(self.workspace), "--quiet", "--json"]
        with contextlib.redirect_stdout(io.StringIO()):
            review = cli.execute(
                arguments
                + ["transport-plan", "--bundle", built["path"], "--media", str(media_file)]
            )
            result = cli.execute(
                arguments
                + [
                    "transport-write",
                    "--bundle",
                    built["path"],
                    "--media",
                    str(media_file),
                    "--yes",
                ]
            )
            inspected = cli.execute(arguments + ["transport-inspect", media[0]["path"]])
            restored = cli.execute(
                arguments
                + [
                    "transport-read",
                    media[0]["path"],
                    "--output",
                    str(self.base / "cli-read"),
                    "--yes",
                ]
            )
        self.assertEqual(review["operation"], "transport_write")
        self.assertEqual(result["state"], "TRANSPORT_READBACK_VERIFIED")
        self.assertEqual(inspected["state"], "READBACK_VERIFIED")
        self.assertEqual(restored["state"], "ARCHIVE_GROUPS_VERIFIED")
        history = self.app.call("history")
        self.assertTrue(any(item["kind"] == "transport_write" for item in history))

    def test_real_process_death_leaves_prior_synchronized_group_readable(self):
        built, media = self.prepare()
        script = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
from archivist import recovery, tape_transport
from archivist.application import Application
from archivist.store import Store
Application(sys.argv[2], workspace_approval=Application.review_workspace(sys.argv[2])['approval'])
original = tape_transport.FileTape.filemark
def exit_after_group(self, length, sha):
    result = original(self, length, sha)
    if self.position == 2:
        os._exit(81)
    return result
tape_transport.FileTape.filemark = exit_after_group
with recovery.scratch_scope(sys.argv[2]), Store(sys.argv[2]) as store:
    bundles, media = json.loads(sys.argv[3]), json.loads(sys.argv[4])
    review = tape_transport.preflight(store, bundles, media)
    tape_transport.write(store, bundles, media, review['approval'])
"""
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(ROOT),
                str(self.workspace),
                json.dumps([built["path"]]),
                json.dumps(media),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(child.returncode, 81, child.stderr.decode())
        report = transport_reader.inspect_volume(media[0]["path"])
        self.assertEqual(report["state"], "INCOMPLETE")
        self.assertEqual(len(report["groups"]), 1)
        self.assertFalse(report["append_allowed"])

    def test_cancel_during_write_retains_completed_boundary_without_a_terminal(self):
        built, media = self.prepare()
        progress = Progress()

        def cancel_at_write(state):
            if state["phase"] == "Write tape file" and state["done"]:
                progress.cancelled.set()

        progress.callback = cancel_at_write
        with Store(self.workspace) as store:
            review = tape_transport.preflight(store, [built["path"]], media)
            with self.assertRaises(Problem) as caught:
                tape_transport.write(store, [built["path"]], media, review["approval"], progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertTrue((Path(media[0]["path"]) / "tape/000000.tar").exists())
        report = transport_reader.inspect_volume(media[0]["path"])
        self.assertEqual(report["state"], "INCOMPLETE")
        self.assertFalse(report["append_allowed"])
