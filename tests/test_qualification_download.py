"""Bound transport retries while preserving all qualification pins."""

import hashlib
import io
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from scripts import fetch_qualification_tools as tools


class BrokenStream(io.BytesIO):
    def read(self, size):
        if self.tell():
            raise TimeoutError("read timed out")
        return super().read(size)


class QualificationDownloads(unittest.TestCase):
    def test_timeouts_restart_the_download_and_its_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "download"
            payload = b"complete"
            expected = hashlib.sha256(payload).hexdigest()
            responses = [
                urllib.error.URLError(TimeoutError("timed out")),
                BrokenStream(b"partial"),
                io.BytesIO(payload),
            ]
            with patch.object(
                tools.urllib.request, "urlopen", side_effect=responses
            ) as urlopen, patch.object(tools.time, "sleep") as wait:
                self.assertEqual(
                    tools._download(None, target, dict(sha256=expected, max_download_bytes=8)),
                    (8, expected),
                )
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual((urlopen.call_count, wait.call_count), (3, 2))

    def test_never_retry_a_bad_digest_size_nontransient_failure_or_fourth_request(self):
        for value, expected, attempts in (
            (io.BytesIO(b"bad"), ValueError, 1),
            (io.BytesIO(b"large"), ValueError, 1),
            (urllib.error.URLError("not a timeout"), urllib.error.URLError, 1),
            (TimeoutError(), TimeoutError, 3),
        ):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp, patch.object(
                tools.urllib.request, "urlopen", side_effect=[value] * 3
            ) as read, patch.object(tools.time, "sleep"):
                with self.assertRaises(expected):
                    tools._download(
                        None, Path(temp) / "download", dict(sha256="0" * 64, max_download_bytes=3)
                    )
                self.assertEqual(read.call_count, attempts)
