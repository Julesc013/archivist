"""Complete manual-copy object closure and independent recovery."""

import hashlib
import shutil
import subprocess
import sys

from archivist.util import Problem
from approval_helpers import approved_call
from test_core import Fixture


class SealedCopyTests(Fixture):
    def test_manifest_copies_exact_closure_and_recovers_without_workspace(self):
        self.file("source files/A.txt", b"original bytes")
        (self.source / "empty").mkdir()
        built = self.build()
        root = self.base / "build"
        output = self.base / "complete.sha256"
        result = approved_call(
            self.app, "sealed_copy_manifest", {"bundle": built["path"], "output": str(output)}
        )
        self.assertEqual(result["state"], "OBJECT_DIGESTS_MATCH")
        self.assertFalse(result["payload_decoded"])
        manual = self.base / "manual-copy"
        manual.mkdir()
        total = 0
        lines = output.read_text(encoding="utf-8").splitlines()
        for line in lines:
            sha, name = line.split("  ", 1)
            source, destination = root / name, manual / name
            if sys.platform == "linux" and shutil.which("cp") and shutil.which("sha256sum"):
                copied = subprocess.run(
                    ["cp", "--parents", "--no-clobber", "--", name, str(manual)],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(copied.returncode, 0, copied.stderr)
            else:
                destination.parent.mkdir(exist_ok=True, parents=True)
                with source.open("rb") as inp, destination.open("xb") as out:
                    shutil.copyfileobj(inp, out)
            data = destination.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), sha)
            total += len(data)
        if sys.platform == "linux" and shutil.which("sha256sum"):
            checked = subprocess.run(
                ["sha256sum", "--check", "--strict", "--status", str(output)],
                cwd=manual,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(result["objects"], len(lines))
        self.assertEqual(result["stored_bytes"], total)
        scratch = self.base / "reader-scratch-new"
        scratch.mkdir()
        restored = self.base / "restore-manual"
        p = subprocess.run(
            [
                sys.executable,
                str(manual / "RESTORE.py"),
                str(manual),
                "--scratch",
                str(scratch),
                "--to",
                str(restored),
                "--yes",
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(next(restored.rglob("A.txt")).read_bytes(), b"original bytes")
        self.assertEqual(len(list(restored.rglob("empty"))), 1)
        self.assertEqual(len([p for p in manual.rglob("*") if p.is_file()]), len(lines))
        with self.assertRaises(Problem):
            approved_call(
                self.app, "sealed_copy_manifest", {"bundle": built["path"], "output": str(output)}
            )
