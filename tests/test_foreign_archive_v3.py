"""Reader-first proof for ordinary local TAR and ZIP inputs."""

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

from source import foreign_archive as reader
from source.recovery import RecoveryError


def make_tar(path, entries, variant=tarfile.PAX_FORMAT):
    with tarfile.open(path, "w", format=variant) as archive:
        for name, content in entries:
            item = tarfile.TarInfo(name)
            if content is None:
                item.type = tarfile.DIRTYPE
            else:
                item.size = len(content)
                if variant == tarfile.PAX_FORMAT:
                    item.pax_headers = {"mtime": "1234567890.123456789"}
            archive.addfile(item, io.BytesIO(content) if content is not None else None)


def make_zip(path, entries, compression=zipfile.ZIP_STORED):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(path, "w", compression=compression) as archive:
            for name, content in entries:
                archive.writestr(name, b"" if content is None else content)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ForeignArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "foreign"

    def test_random_access_requires_a_seekable_input_before_any_read(self):
        class Sequential(io.BytesIO):
            def seekable(self):
                return False

            def seek(self, *args):
                raise AssertionError("cannot rewind this source")

            def read(self, *args):
                raise AssertionError("consumed an irreplaceable stream")

        for reports_seekable in (False, True):
            for container in ("zip", "7z"):
                with self.subTest(container=container, claimed=reports_seekable):
                    with Sequential() as raw:
                        if reports_seekable:
                            raw.seekable = lambda: True
                            raw.seek = mock.Mock(side_effect=io.UnsupportedOperation("seek"))
                        stream = reader.recovery.MetadataBudget(raw, 100, 100, 100)
                        with self.assertRaisesRegex(RecoveryError, "seekable"):
                            if container == "7z":
                                reader.recovery.SevenArchive(stream, 100)
                            else:
                                reader.recovery._PackageZip(stream)
                        self.assertFalse(raw.closed)
                        self.assertEqual(stream.read_bytes, 0)

    def test_wrapped_tar_can_only_advance_until_explicit_replay(self):
        with io.BytesIO(b"abc") as raw:
            with mock.patch.object(reader, "_decoder", return_value=raw):
                with reader._ForwardTar(raw, "test", None) as stream:
                    self.assertFalse(stream.seekable())
                    self.assertEqual(stream.seek(2), 2)
                    with self.assertRaises(RecoveryError):
                        stream.seek(0)
                    self.assertEqual(stream.read(1), b"c")

    def test_wrapped_tar_auto_listing_hash_restore_and_truncation(self):
        import gzip
        import bz2
        import lzma

        payload = b"late payload" * 130000
        make_tar(self.path, [("early", b"prefix"), ("empty/", None), ("late/file", payload)])
        plain = self.path.read_bytes()
        methods = {"gzip": gzip.compress, "xz": lzma.compress, "bzip2": bz2.compress}
        if shutil.which("zstd"):
            methods["zstd"] = lambda data: subprocess.check_output(["zstd", "-q", "-c"], input=data)
        for codec, compress in methods.items():
            with self.subTest(codec=codec):
                raw = compress(plain)
                self.path.write_bytes(raw)
                page = reader.open_page(self.path, limit=1)
                self.assertEqual(
                    (page["container"], page["compression"], page["decode_passes"]),
                    ("tar", codec, 1),
                )
                self.assertEqual(
                    reader.open_page(self.path, cursor=page["next_cursor"])["entries"][-1]["path"],
                    "late/file",
                )
                result = reader.inspect(self.path, "tar", verify=True)
                self.assertEqual(result["entries"][-1]["observed_sha256"], digest(payload))
                self.assertEqual(result["decode_passes"], 1)
                out = self.root / codec
                review = reader.review_restore(self.path, "tar", out, members=["late/file"])
                reader.restore(
                    self.path, "tar", out, members=["late/file"], approval=review["approval"]
                )
                self.assertEqual((out / "late/file").read_bytes(), payload)
                self.assertFalse((out / "early").exists())
                self.path.write_bytes(raw[:-3])
                with self.assertRaises(RecoveryError):
                    reader.open_page(self.path)
                if codec == "zstd":
                    self.path.write_bytes(raw)
                    with mock.patch.object(
                        shutil, "which", return_value=None
                    ), self.assertRaisesRegex(RecoveryError, "zstd"):
                        reader.open_page(self.path)

    def test_compressed_headers_cannot_skip_limits_trailer_validation_or_cancellation(self):
        import gzip

        make_tar(self.path, [("dir/leaf", b"z" * 2000000)])
        plain = self.path.read_bytes()
        self.path.write_bytes(gzip.compress(plain + b"x" * 512))
        with self.assertRaisesRegex(RecoveryError, "Nonzero"):
            reader.open_page(self.path)
        self.path.write_bytes(gzip.compress(plain))
        with mock.patch.object(reader, "MAX_LOGICAL_BYTES", 2048), self.assertRaises(RecoveryError):
            reader.open_page(self.path)

        def stop(phase, *unused):
            if phase == "Decode gzip":
                raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            reader.open_page(self.path, progress=stop)
        make_tar(self.path, [("BZhello", b"ordinary")])
        self.assertEqual(reader.open_page(self.path)["entries"][0]["path"], "BZhello")

    def test_auto_probe_replays_bounded_pages_with_no_workspace_or_extension_dependency(self):
        app = Path(__file__).resolve().parents[1] / "archivist.py"
        work = self.root / "must-stay-absent"
        for writer, container in ((make_tar, "tar"), (make_zip, "zip")):
            with self.subTest(container=container):
                writer(self.path, [("one", b"1"), ("two", b"22"), ("three", b"333")])
                command = [
                    sys.executable,
                    "-I",
                    "-S",
                    str(app),
                    "--json",
                    "--quiet",
                    "--workspace",
                    str(work),
                    "archive",
                    "open",
                    str(self.path),
                    "--limit",
                    "2",
                ]
                page = json.loads(subprocess.check_output(command, cwd=self.root))
                self.assertEqual(page, reader.open_page(self.path, limit=2))
                self.assertEqual(
                    (page["container"], page["total"], page["files_hashed"]), (container, 3, 0)
                )
                final = json.loads(
                    subprocess.check_output(
                        command + ["--cursor", page["next_cursor"]], cwd=self.root
                    )
                )
                self.assertEqual(
                    [r["path"] for r in page["entries"] + final["entries"]], ["one", "two", "three"]
                )
                self.assertIsNone(final["next_cursor"])
                self.assertFalse(work.exists())
                writer(self.path, [("one", b"1"), ("two", b"22"), ("other", b"333")])
                with self.assertRaisesRegex(RecoveryError, "changed"):
                    reader.open_page(self.path, cursor=page["next_cursor"])

    def test_auto_listing_refuses_unknown_ambiguous_changed_and_over_budget_inputs(self):
        self.path.write_bytes(b"not an archive")
        with self.assertRaisesRegex(RecoveryError, "Unrecognized archive"):
            reader.open_page(self.path)
        for args in (dict(limit=True), dict(limit=101), dict(cursor="bad")):
            with self.assertRaises(RecoveryError):
                reader.open_page(self.path, **args)
        make_tar(self.path, [("file", b"1234")])
        with zipfile.ZipFile(self.path, "a") as archive:
            archive.writestr("other", b"data")
        with self.assertRaisesRegex(RecoveryError, "Ambiguous TAR and ZIP"):
            reader.open_page(self.path)
        self.assertEqual(
            reader.open_page(self.path, container="zip")["entries"][0]["path"], "other"
        )
        with mock.patch.object(reader, "MAX_METADATA_READ", 100):
            with self.assertRaisesRegex(RecoveryError, "budget"):
                reader.open_page(self.path)
        make_tar(self.path, [("x" * 245 + "/" + str(i), b"x") for i in range(5)])
        with self.assertRaisesRegex(RecoveryError, "changed"):
            reader.open_page(self.path, cursor="1." + "0" * 64)

    def test_listing_pages_also_respect_encoded_byte_budget(self):
        prefix = ("z" * 223 + "/") * 100
        entries = [(prefix + "file-%02d" % i, b"x") for i in range(20)]
        make_tar(self.path, entries)
        page = reader.open_page(self.path)
        self.assertLess(len(page["entries"]), len(entries))
        self.assertLessEqual(
            sum(len(reader.recovery.canonical(r)) for r in page["entries"]), 512 * 1024
        )
        got = []
        while True:
            got.extend(r["path"] for r in page["entries"])
            if not page["next_cursor"]:
                break
            page = reader.open_page(self.path, cursor=page["next_cursor"])
        self.assertEqual(got, [name for name, _ in entries])

    def test_pax_listing_and_selected_hash_preserve_decoded_name_and_time(self):
        long_name = "./folder/" + "é" * 80 + "/file.txt"
        make_tar(self.path, [("./folder", None), (long_name, b"first"), ("other", b"second")])
        listing = reader.inspect(self.path, "tar")
        self.assertEqual(listing["files_hashed"], 0)
        self.assertEqual(listing["logical_bytes"], 11)
        item = listing["entries"][1]
        self.assertEqual(item["raw_name"], long_name)
        self.assertEqual(item["path"], long_name[2:])
        self.assertEqual(item["metadata"]["mtime"], "1234567890.123456789")
        result = reader.inspect(self.path, "tar", verify=True, members=[long_name[2:]])
        self.assertEqual(result["selection"], "selected")
        self.assertEqual(result["files_hashed"], 1)
        self.assertEqual(result["bytes_hashed"], 5)
        self.assertEqual(result["entries"][1]["observed_sha256"], digest(b"first"))
        self.assertNotIn("observed_sha256", result["entries"][2])

    def test_zip_stored_and_deflated_with_local_zip64_header(self):
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("empty/", b"")
            archive.writestr("é.txt", b"compressed", compress_type=zipfile.ZIP_DEFLATED)
            with archive.open("zip64.txt", "w", force_zip64=True) as stream:
                stream.write(b"zip64 member")
        result = reader.inspect(self.path, "zip", verify=True)
        self.assertEqual(result["files_hashed"], 2)
        self.assertEqual(result["bytes_hashed"], 22)
        self.assertEqual(result["entries"][1]["observed_sha256"], digest(b"compressed"))
        self.assertEqual(result["entries"][2]["observed_sha256"], digest(b"zip64 member"))
        self.assertEqual(result["entries"][0]["kind"], "directory")

    def test_tar_gnu_longname_and_ustar_split_prefix(self):
        for variant, name in [
            (tarfile.GNU_FORMAT, "a" * 150 + "/file"),
            (tarfile.USTAR_FORMAT, "a" * 150 + "/file"),
        ]:
            with self.subTest(variant=variant):
                make_tar(self.path, [(name, b"test")], variant)
                self.assertEqual(
                    reader.inspect(self.path, "tar", verify=True)["entries"][0]["observed_sha256"],
                    digest(b"test"),
                )

    def test_actual_gnu_tar_v7_ustar_pax_gnu_inputs(self):
        command = shutil.which("tar")
        if command is None:
            self.skipTest("GNU tar is an optional independent fixture producer")
        version = subprocess.run([command, "--version"], capture_output=True, text=True)
        if "GNU tar" not in version.stdout:
            self.skipTest("GNU tar is required for genuine V7 and GNU fixture generation")
        source = self.root / "source"
        source.mkdir()
        (source / "file").write_bytes(b"independent bytes")
        (source / "empty").mkdir()
        for variant in ("v7", "ustar", "pax", "gnu"):
            with self.subTest(variant=variant):
                subprocess.run(
                    [command, "--format=" + variant, "-cf", str(self.path), "-C", str(source), "."],
                    capture_output=True,
                    check=True,
                )
                result = reader.inspect(self.path, "tar", verify=True)
                by_name = {item["path"]: item for item in result["entries"]}
                self.assertEqual(set(by_name), {".", "empty", "file"})
                self.assertEqual(by_name["file"]["observed_sha256"], digest(b"independent bytes"))

    def test_independent_zip_producer_and_reader(self):
        producer, consumer = shutil.which("zip"), shutil.which("unzip")
        if not producer or not consumer:
            self.skipTest("Independent Info-ZIP tools are optional")
        original = self.root / "file.txt"
        original.write_bytes(b"independent ZIP bytes")
        archive = self.root / "example.zip"
        subprocess.run([producer, "-q", str(archive), original.name], cwd=self.root, check=True)
        independently_read = subprocess.check_output([consumer, "-p", str(archive), original.name])
        result = reader.inspect(archive, "zip", verify=True)
        self.assertEqual(independently_read, original.read_bytes())
        self.assertEqual(result["entries"][0]["observed_sha256"], digest(independently_read))

    def test_real_zip64_entry_count_boundary(self):
        with zipfile.ZipFile(self.path, "w", allowZip64=True) as archive:
            for index in range(65_536):
                archive.writestr("f%05d" % index, b"")
        result = reader.inspect(self.path, "zip", verify=True, members=["f65535"])
        self.assertEqual(len(result["entries"]), 65_536)
        self.assertEqual(result["files_hashed"], 1)
        self.assertEqual(result["entries"][-1]["observed_sha256"], digest(b""))

    def test_namespace_duplicates_collisions_and_parent_conflicts_are_refused(self):
        for container, make in (("tar", make_tar), ("zip", make_zip)):
            for names in (
                ["file", "./file"],
                ["Case/a", "case/b"],
                ["é", "e\u0301"],
                ["parent", "parent/child"],
                ["parent/child", "parent"],
                ["../outside"],
                ["absolute/../file"],
                ["/absolute"],
            ):
                with self.subTest(container=container, names=names):
                    make(self.path, [(name, b"x") for name in names])
                    with self.assertRaises(RecoveryError):
                        reader.inspect(self.path, container)

    def test_unsupported_nonregular_members_do_not_pass_as_ordinary_files(self):
        with tarfile.open(self.path, "w") as archive:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "file"
            archive.addfile(info)
        with self.assertRaisesRegex(RecoveryError, "Unsupported TAR member type"):
            reader.inspect(self.path, "tar")
        with zipfile.ZipFile(self.path, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, b"file")
        with self.assertRaisesRegex(RecoveryError, "Unsupported ZIP member type"):
            reader.inspect(self.path, "zip")

    def test_truncated_tar_and_corrupt_zip_content_differ_from_listing(self):
        make_tar(self.path, [("file", b"payload")], tarfile.USTAR_FORMAT)
        with self.path.open("r+b") as stream:
            stream.truncate(1536)
        with self.assertRaises(RecoveryError):
            reader.inspect(self.path, "tar")
        make_zip(self.path, [("file", b"payload")])
        encoded = self.path.read_bytes()
        self.assertEqual(encoded.count(b"payload"), 1)
        self.path.write_bytes(encoded.replace(b"payload", b"damaged"))
        self.assertEqual(reader.inspect(self.path, "zip")["files_hashed"], 0)
        with self.assertRaisesRegex(RecoveryError, "CRC"):
            reader.inspect(self.path, "zip", verify=True)

    def test_budgets_refuse_before_content_read(self):
        make_zip(self.path, [("a", b"x"), ("b", b"y")])
        with mock.patch.object(reader, "MAX_METADATA_READ", 32):
            with self.assertRaisesRegex(RecoveryError, "metadata read"):
                reader.inspect(self.path, "zip")
        with mock.patch.object(reader, "MAX_ENTRIES", 1):
            with self.assertRaisesRegex(RecoveryError, "member count"):
                reader.inspect(self.path, "zip")
        with mock.patch.object(reader, "MAX_LOGICAL_BYTES", 1):
            with self.assertRaisesRegex(RecoveryError, "logical bytes"):
                reader.inspect(self.path, "zip")
        with self.assertRaisesRegex(RecoveryError, "absent"):
            reader.inspect(self.path, "zip", verify=True, members=["missing"])

    def test_tar_extension_depth_and_restore_capacity_budgets(self):
        make_tar(self.path, [("file", b"payload")])
        with mock.patch.object(reader, "MAX_EXTENSION_DEPTH", 1):
            with self.assertRaisesRegex(RecoveryError, "chained TAR"):
                reader.inspect(self.path, "tar")
        output = self.root / "output"
        with mock.patch.object(reader.shutil, "disk_usage", return_value=mock.Mock(free=0)):
            with self.assertRaisesRegex(RecoveryError, "Insufficient space"):
                reader.review_restore(self.path, "tar", output)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob(".output.partial-*")), [])

    def test_cancellation_and_input_change_do_not_return_success(self):
        make_tar(self.path, [("file", b"payload")])

        def cancel(*args):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            reader.inspect(self.path, "tar", progress=cancel)

        changed = False

        def modify(phase, *args):
            nonlocal changed
            if phase == "Inspect archive" and not changed:
                changed = True
                with self.path.open("ab") as stream:
                    stream.write(b"\0" * 512)

        with self.assertRaises(RecoveryError):
            reader.inspect(self.path, "tar", progress=modify)

    def test_reviewed_restore_full_and_selected_content_and_empty_directories(self):
        for container, make in (("tar", make_tar), ("zip", make_zip)):
            with self.subTest(container=container):
                make(self.path, [("empty/", None), ("folder/data", b"payload"), ("other", b"x")])
                for selection in ((), ("folder/data",)):
                    with self.subTest(selection=selection):
                        output = self.root / (container + ("-selected" if selection else "-full"))
                        review = reader.review_restore(
                            self.path, container, output, members=selection
                        )
                        self.assertFalse(output.exists())
                        self.assertEqual(review["files"], 1 if selection else 2)
                        self.assertIn("data-only", review["metadata_policy"])
                        before = self.path.read_bytes()
                        result = reader.restore(
                            self.path,
                            container,
                            output,
                            members=selection,
                            approval=review["approval"],
                        )
                        self.assertEqual(result["restore"]["state"], "DATA_READBACK_VERIFIED")
                        self.assertEqual((output / "folder/data").read_bytes(), b"payload")
                        self.assertEqual((output / "other").exists(), not selection)
                        self.assertEqual((output / "empty").is_dir(), not selection)
                        self.assertEqual(self.path.read_bytes(), before)
                        self.assertEqual(list(self.root.glob("." + output.name + ".partial-*")), [])

    def test_restore_binds_selected_bytes_even_with_indistinguishable_metadata(self):
        output = self.root / "reviewed"
        make_tar(self.path, [("file", b"payload")])
        # Model a filesystem whose change and modification times have coarse resolution.
        with mock.patch.object(reader, "signature", return_value=(1, 2, 3, 4, 5)):
            review = reader.review_restore(self.path, "tar", output)
            make_tar(self.path, [("file", b"changed")])
            with self.assertRaisesRegex(RecoveryError, "review changed"):
                reader.restore(self.path, "tar", output, approval=review["approval"])
        self.assertFalse(output.exists())
        self.assertFalse(list(self.root.glob(".reviewed.partial-*")))

    def test_large_changed_stream_is_never_published_under_a_stale_review(self):
        output = self.root / "stale"
        data = b"x" * reader.recovery.CHUNK
        make_tar(self.path, [("file", data + b"1")])
        with mock.patch.object(reader, "signature", return_value=(1, 2, 3, 4, 5)):
            review = reader.review_restore(self.path, "tar", output)
            make_tar(self.path, [("file", data + b"2")])
            with self.assertRaisesRegex(RecoveryError, "review changed") as result:
                reader.restore(self.path, "tar", output, approval=review["approval"])
        self.assertFalse(output.exists())
        self.assertTrue(Path(result.exception.partial_path).is_dir())

    def test_missing_stale_approval_and_existing_output_never_create_partial(self):
        make_tar(self.path, [("file", b"payload"), ("other", b"other")])
        output = self.root / "output"
        review = reader.review_restore(self.path, "tar", output)
        with self.assertRaisesRegex(RecoveryError, "approval"):
            reader.restore(self.path, "tar", output)
        with self.assertRaisesRegex(RecoveryError, "review changed"):
            reader.restore(self.path, "tar", output, members=["file"], approval=review["approval"])
        make_tar(self.path, [("file", b"changed"), ("other", b"other")])
        with self.assertRaisesRegex(RecoveryError, "review changed"):
            reader.restore(self.path, "tar", output, approval=review["approval"])
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob(".output.partial-*")), [])
        output.mkdir()
        (output / "keep").write_bytes(b"untouched")
        with self.assertRaisesRegex(RecoveryError, "already exist"):
            reader.restore(self.path, "tar", output, approval=review["approval"])
        self.assertEqual((output / "keep").read_bytes(), b"untouched")

    def test_cancel_after_write_and_readback_failure_retain_partial_not_final(self):
        make_zip(self.path, [("file", b"payload")])
        for scenario in ("cancel", "readback"):
            with self.subTest(scenario=scenario):
                output = self.root / scenario
                review = reader.review_restore(self.path, "zip", output)

                def progress(phase, done, total, name):
                    if phase == "Read member" and done > 0 and scenario == "cancel":
                        raise KeyboardInterrupt

                if scenario == "cancel":
                    with self.assertRaises(KeyboardInterrupt) as caught:
                        reader.restore(
                            self.path, "zip", output, approval=review["approval"], progress=progress
                        )
                else:
                    with mock.patch.object(reader.recovery, "file_hash", return_value="wrong"):
                        with self.assertRaisesRegex(RecoveryError, "readback differs") as caught:
                            reader.restore(self.path, "zip", output, approval=review["approval"])
                self.assertFalse(output.exists())
                partial = Path(caught.exception.partial_path)
                self.assertTrue(partial.is_dir())
                self.assertEqual(list(self.root.glob("." + output.name + ".partial-*")), [partial])

    def test_output_appearing_during_restore_cannot_be_replaced(self):
        make_tar(self.path, [("file", b"payload")])
        output = self.root / "output"
        review = reader.review_restore(self.path, "tar", output)

        def compete(phase, done, total, name):
            if phase == "Read member" and done == 0:
                output.mkdir()
                (output / "keep").write_bytes(b"original")

        with self.assertRaisesRegex(RecoveryError, "already exist") as result:
            reader.restore(self.path, "tar", output, approval=review["approval"], progress=compete)
        self.assertEqual((output / "keep").read_bytes(), b"original")
        self.assertFalse((output / "file").exists())
        self.assertTrue(Path(result.exception.partial_path).is_dir())

    def test_postpublication_sync_failure_names_the_published_destination(self):
        make_zip(self.path, [("file", b"payload")])
        output = self.root / "output"
        review = reader.review_restore(self.path, "zip", output)
        sync = reader.recovery.sync_directory

        def fail_parent(path):
            if Path(path) == self.root:
                raise OSError("final parent sync failed")
            return sync(path)

        with mock.patch.object(reader.recovery, "sync_directory", side_effect=fail_parent):
            with self.assertRaisesRegex(OSError, "final parent sync failed") as caught:
                reader.restore(self.path, "zip", output, approval=review["approval"])
        self.assertEqual(caught.exception.published_path, str(output))
        self.assertEqual((output / "file").read_bytes(), b"payload")
        self.assertEqual(list(self.root.glob(".output.partial-*")), [])

    def test_standalone_copied_reader_no_project_no_writes(self):
        make_zip(self.path, [("file", b"payload")])
        kit = self.root / "kit"
        kit.mkdir()
        for name in ("foreign_archive.py", "recovery.py"):
            shutil.copyfile(Path(reader.__file__).with_name(name), kit / name)
        prior = self.path.read_bytes()
        before = set(self.root.rglob("*"))
        result = subprocess.run(
            [
                sys.executable,
                "-E",
                str(kit / "foreign_archive.py"),
                str(self.path),
                "--format",
                "zip",
                "--verify",
                "--member",
                "file",
            ],
            cwd=self.root,
            env={**os.environ, "PYTHONPATH": ""},
            capture_output=True,
            check=True,
        )
        record = json.loads(result.stdout)
        self.assertEqual(record["entries"][0]["observed_sha256"], digest(b"payload"))
        self.assertEqual(self.path.read_bytes(), prior)
        self.assertEqual(set(self.root.rglob("*")), before)

        output = self.root / "restored"
        command = [
            sys.executable,
            "-E",
            str(kit / "foreign_archive.py"),
            str(self.path),
            "--format",
            "zip",
            "--to",
            str(output),
            "--data-only",
        ]
        denied = subprocess.run(
            command, cwd=self.root, stdin=subprocess.DEVNULL, capture_output=True
        )
        self.assertNotEqual(denied.returncode, 0)
        self.assertFalse(output.exists())
        self.assertEqual(set(self.root.rglob("*")), before)
        completed = subprocess.run(
            [*command, "--yes"], cwd=self.root, capture_output=True, check=True
        )
        self.assertEqual(json.loads(completed.stdout)["restore"]["state"], "DATA_READBACK_VERIFIED")
        displayed = json.loads(completed.stderr)
        self.assertNotIn("approval", displayed)
        self.assertNotIn("--yes", displayed["argv"])
        self.assertIn("--data-only", displayed["argv"])
        self.assertEqual((output / "file").read_bytes(), b"payload")
        self.assertEqual(self.path.read_bytes(), prior)
