"""Independent destination readback precedes ordinary restore publication."""

import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import reviewed_restore
import test_recovery_v2
from archivist import recovery
from archivist.util import Problem, atomic_json, canonical, hash_file, json_read


class RestoreReadbackTests(Fixture):
    def archive(self, codec="none"):
        self.file("nested/file.bin", b"expected archival bytes\n")
        self.file("empty", b"")
        return Path(self.build(self.plan(codec=codec))["path"])

    def inject_flush_fault(self, mutate):
        original_open, original_fsync = Path.open, os.fsync
        handles, injections = {}, []

        def opened(path, *args, **kwargs):
            stream = original_open(path, *args, **kwargs)
            mode = args[0] if args else kwargs.get("mode", "r")
            if mode == "xb" and path.name == "file.bin":
                handles[stream.fileno()] = path
            return stream

        def flushed(descriptor):
            original_fsync(descriptor)
            path = handles.get(descriptor)
            if path is not None and not injections:
                mutate(descriptor, path)
                original_fsync(descriptor)
                injections.append(str(path))

        return (
            mock.patch.object(Path, "open", opened),
            mock.patch.object(recovery.os, "fsync", flushed),
            injections,
        )

    def test_destination_mutation_at_flush_is_refused_and_partial_retained(self):
        root = self.archive()
        output = self.base / "restored"

        def corrupt(descriptor, _path):
            os.lseek(descriptor, 0, os.SEEK_SET)
            os.write(descriptor, b"!")

        opened, flushed, injections = self.inject_flush_fault(corrupt)
        with opened, flushed:
            with self.assertRaisesRegex(
                recovery.RecoveryError,
                "Restored file checksum",
                msg="[oracle:destination-readback-checksum]",
            ):
                reviewed_restore(root, output)
        self.assertEqual(len(injections), 1)
        self.assertFalse(output.exists())
        partial = next(self.base.glob(".restored.partial-*"))
        self.assertTrue(next(partial.rglob("file.bin")).read_bytes().startswith(b"!"))
        self.assertEqual(recovery.run(root)["state"], "CONTENTS_VERIFIED")

    def test_destination_truncation_at_flush_is_refused(self):
        root = self.archive()
        output = self.base / "restored"
        opened, flushed, injections = self.inject_flush_fault(
            lambda descriptor, _path: os.ftruncate(descriptor, 1)
        )
        with opened, flushed:
            with self.assertRaisesRegex(recovery.RecoveryError, "Restored file.*length"):
                reviewed_restore(root, output)
        self.assertEqual(len(injections), 1)
        self.assertFalse(output.exists())

    def test_same_bytes_replacement_after_writer_close_is_not_accepted(self):
        root = self.archive()
        output = self.base / "restored"
        original = recovery.verify_package
        replacements = []

        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            if not replacements and args[3] is not None:
                files = list(args[3].rglob("file.bin"))
                if files:
                    target = files[0]
                    other = target.with_name("replacement")
                    other.write_bytes(target.read_bytes())
                    os.replace(other, target)
                    replacements.append(target)
            return result

        with mock.patch.object(recovery, "verify_package", replace):
            with self.assertRaisesRegex(recovery.RecoveryError, "Restored file identity"):
                reviewed_restore(root, output)
        self.assertEqual(len(replacements), 1)
        self.assertFalse(output.exists())

    def test_cancellation_during_destination_readback_does_not_publish(self):
        root = self.archive()
        output = self.base / "restored"
        observed = []

        def stop(phase, done, total, path):
            if phase == "Read back restored files":
                observed.append((done, total, path))
                if done:
                    raise Problem("CANCELLED", "Controlled destination readback cancellation")

        with self.assertRaises(Problem) as error:
            reviewed_restore(root, output, progress=stop)
        self.assertEqual(error.exception.code, "CANCELLED")
        self.assertTrue(observed)
        self.assertFalse(output.exists())
        self.assertTrue(list(self.base.glob(".restored.partial-*")))

    def test_mutation_during_destination_readback_is_refused(self):
        self.file("file.bin", b"a" * (2 * recovery.CHUNK))
        root = Path(self.build()["path"])
        output = self.base / "restored"
        changed = []

        def mutate(phase, done, _total, path):
            if phase == "Read back restored files" and done and not changed:
                partial = next(self.base.glob(".restored.partial-*"))
                target = partial.joinpath(*recovery.parts(path))
                with target.open("r+b") as stream:
                    stream.seek(recovery.CHUNK)
                    stream.write(b"!")
                changed.append(target)

        with self.assertRaisesRegex(recovery.RecoveryError, "Restored file.*readback|checksum"):
            reviewed_restore(root, output, progress=mutate)
        self.assertEqual(len(changed), 1)
        self.assertFalse(output.exists())

    @unittest.skipIf(os.name == "nt", "Mode-000 fixture requires POSIX permissions")
    def test_mode_zero_file_and_directory_are_verified_before_final_directory_modes(self):
        payload = io.BytesIO()
        rows = []
        content = b"private bytes"
        with tarfile.open(fileobj=payload, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for name, kind, value in (
                ("private", "directory", b""),
                ("private/secret", "file", content),
            ):
                entry = tarfile.TarInfo(name)
                entry.type = tarfile.DIRTYPE if kind == "directory" else tarfile.REGTYPE
                entry.mode = entry.mtime = 0
                entry.size = len(value)
                tar.addfile(entry, io.BytesIO(value) if kind == "file" else None)
                row = {"name": name, "kind": kind, "size": len(value), "mode": 0, "mtime_ns": 0}
                if kind == "file":
                    row["sha256"] = hashlib.sha256(value).hexdigest()
                rows.append(row)
        fixture = test_recovery_v2.RecoveryV2Tests()
        fixture.base = self.base
        root = fixture.bundle(payload=payload.getvalue())
        with gzip.open(root / "members.jsonl.gz", "wb") as stream:
            for row in rows:
                stream.write(canonical(row) + b"\n")
        receipt = json_read(root / "receipt.json")
        receipt.update(
            member_count=2,
            logical_bytes=len(content),
            manifest_bytes=(root / "members.jsonl.gz").stat().st_size,
            manifest_sha256=hash_file(root / "members.jsonl.gz"),
        )
        atomic_json(root / "receipt.json", receipt)
        fixture.reseal(root)
        output = self.base / "restored"
        try:
            result = reviewed_restore(root, output, permissions=True)
            self.assertEqual(result["destination_readback"]["logical_bytes"], len(content))
            self.assertEqual((output / "private").stat().st_mode & 0o777, 0)
            (output / "private").chmod(0o700)
            self.assertEqual((output / "private/secret").stat().st_mode & 0o777, 0)
            (output / "private/secret").chmod(0o600)
            self.assertEqual((output / "private/secret").read_bytes(), content)
        finally:
            for parent in [output] + list(self.base.glob(".restored.partial-*")):
                if (parent / "private").exists():
                    (parent / "private").chmod(0o700)

    def roundtrip(self, codec):
        root = self.archive(codec)
        output = self.base / "restored"
        phases = []
        result = reviewed_restore(root, output, progress=lambda *args: phases.append(args[0]))
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(
            result["destination_readback"],
            {
                "state": "DESTINATION_READBACK_VERIFIED",
                "files": 2,
                "logical_bytes": len(b"expected archival bytes\n"),
            },
        )
        self.assertIn("Read back restored files", phases)
        self.assertEqual(recovery.run(root)["destination_readback"], {"state": "NOT_REQUESTED"})

    def test_none_roundtrip(self):
        self.roundtrip("none")

    def test_gzip_roundtrip(self):
        self.roundtrip("gzip")

    @unittest.skipUnless(shutil.which("zstd"), "Optional zstd executable unavailable")
    def test_zstd_roundtrip(self):
        self.roundtrip("zstd")

    def test_generated_standalone_helper_reads_output_without_original_workspace(self):
        root = self.archive("gzip")
        self.source.rename(self.base / "source-offline")
        self.workspace.rename(self.base / "workspace-offline")
        output = self.base / "standalone"
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(root / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(root),
                "--to",
                str(output),
            ],
            cwd=self.base,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["destination_readback"]["state"], "DESTINATION_READBACK_VERIFIED")
        self.assertEqual(next(output.rglob("file.bin")).read_bytes(), b"expected archival bytes\n")
