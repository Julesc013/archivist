"""Exercise the extracted portable launcher without stdin or repository cwd."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux default path qualification")
class DesktopStartupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="archivist-desktop-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.program = self.base / "portable"
        self.program.mkdir()
        shutil.copy2(ROOT / "archivist.py", self.program)
        for folder in ("source", "launchers"):
            shutil.copytree(ROOT / folder, self.program / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        self.env = os.environ.copy()
        self.env.pop("ARCHIVIST_WORKSPACE", None)
        self.env.update(
            HOME=str(self.base),
            XDG_DATA_HOME=str(self.base / "data"),
            XDG_CONFIG_HOME=str(self.base / "config"),
            ARCHIVIST_CONFIG_HOME=str(self.base / "config"),
            ARCHIVIST_PYTHON=sys.executable,
        )
        self.expected = self.base / "data" / "archivist" / "v3"
        self.media = self.base / "source-disk"
        self.media.mkdir()
        (self.media / "data.txt").write_text("untouched", encoding="utf-8")
        self.cwd = self.base / "unrelated"
        self.cwd.mkdir()

    def launch(self, *args, alias=False):
        command = ([sys.executable, str(self.program / "archivist.py"), "gui"]
                   if alias else [str(self.program / "launchers" / "GUI.sh")])
        output = tempfile.TemporaryFile()
        self.addCleanup(output.close)
        child = subprocess.Popen(
            command + ["--no-browser", "--port", "0", *args],
            stdin=subprocess.DEVNULL, stdout=output, stderr=output,
            cwd=self.cwd, env=self.env,
        )
        def stop():
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        self.addCleanup(stop)
        deadline = time.monotonic() + 20
        while True:
            output.seek(0)
            log = output.read().decode(errors="replace")
            match = re.search(r"GUI: (http://127\.0\.0\.1:\d+/)", log)
            if match:
                break
            self.assertIsNone(child.poll(), log)
            self.assertLess(time.monotonic(), deadline, log)
            time.sleep(0.05)
        url = match.group(1)
        with urllib.request.urlopen(url, timeout=5) as response:
            html = response.read().decode()
        headers = {}
        for name, header in (("ap20-token", "X-AP20-Token"),
                             ("ap20-workspace", "X-AP20-Workspace")):
            headers[header] = re.search(r'name="' + name + r'" content="([^"]+)"', html)[1]
        def request(path, body=None):
            payload = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(url + path, data=payload,
                                         headers={**headers, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.load(response)
        def finish():
            if child.poll() is not None:
                return
            try:
                request("api/stop", {})
                child.wait(timeout=10)
            finally:
                stop()
        self.addCleanup(finish)
        return request("api/session"), finish

    def test_extracted_launcher_opens_default_without_source_or_media_operations(self):
        before = hashlib.sha256((self.media / "data.txt").read_bytes()).digest()
        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        self.assertEqual(Path(session["workspace"]), self.expected)
        finish()
        with closing(sqlite3.connect(self.expected / "workspace.sqlite")) as db:
            for table in ("sources", "snapshots", "plans", "builds", "destinations", "jobs"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(hashlib.sha256((self.media / "data.txt").read_bytes()).digest(), before)
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_custom_path_and_environment_override_stay_pending(self):
        custom = self.base / "explicit"
        session, finish = self.launch("--workspace", str(custom))
        self.assertFalse(session["workspace_approved"])
        self.assertEqual(Path(session["workspace"]), custom)
        self.assertFalse(custom.exists())
        finish()
