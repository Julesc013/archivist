"""Validate complete-frame estimates against actual archived bytes, including empty members."""

from pathlib import Path
import json
import shutil
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import sampling, recovery
from archivist.store import Store
from archivist.util import canonical


class WholeTrials(Fixture):
    def test_match_decoded_archives_without_extra_source_reads(self):
        for name, data in (
            ("a.json", b"hello" * 23000),
            ("b.mp4", bytes(range(256)) * 340),
            ("e", b""),
            ("c.txt", b"text" * 20),
            ("é.txt", b"repr" * 2050),
        ):
            self.file(name, data)
        sid = self.scan()["snapshot_id"]
        choices = [
            ("gzip", "pax"),
            ("gzip", "gnu"),
            ("gzip", "ustar"),
            ("none", "pax"),
            ("xz", "pax"),
            ("bzip2", "pax"),
            ("zip-deflate", "pax"),
            ("zip-store", "pax"),
            ("7z-lzma2", "pax"),
            ("7z-copy", "pax"),
        ]
        if shutil.which("zstd"):
            choices.append(("zstd", "pax"))
        for codec, dialect in choices:
            with self.subTest(codec=codec, dialect=dialect):
                plan = self.plan(sid, codec=codec, tar_format=dialect)
                args = dict(plan_id=plan["id"], package_id="P000001")
                before = self.app.call("preflight_sample", args)
                with mock.patch.object(
                    sampling, "regular_source", wraps=sampling.regular_source
                ) as opens, mock.patch.object(
                    sampling, "_measure", wraps=sampling._measure
                ) as runs:
                    result = approved_call(self.app, "sample", args)
                self.assertEqual(opens.call_count, before["files"])
                self.assertEqual(runs.call_count, len(before["experiments"]))
                self.assertEqual(before["read_bytes"], result["logical_bytes"])
                found = next(row for row in result["results"] if row["planned"])
                method = (
                    "complete_container" if codec in recovery.CONTAINER_METHODS else "complete_tar"
                )
                self.assertEqual(found["projection_method"], method)
                self.assertEqual(found["roundtrip_sha256"], result["sample_sha256"])
                if codec not in recovery.CONTAINER_METHODS:
                    self.assertEqual(found["framed_input_bytes"] % 10240, 0)
                a = self.app.call("estimates", dict(plan_id=plan["id"]))
                predicted = next(r for r in a["rows"] if r["package_id"] == "P000001")
                self.assertFalse(predicted["capacity_guarantee"])
                self.assertEqual(predicted["projection_method"], method)
                build = self.build(plan, output=str(self.base / (codec + "-" + dialect)))
                archive, _, refs = recovery.inspect(Path(build["path"]))
                _, artifact, _ = recovery.validate_receipt(
                    archive, next(r for r in refs if r["package_id"] == "P000001")
                )
                self.assertEqual(artifact.stat().st_size, found["forecast_encoded_bytes"])

    def test_partial_sample_does_not_claim_complete_replay(self):
        self.file("doc", b"x" * 3000)
        self.file("other.log", b"log" * 3000)
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=1024)
        result = approved_call(self.app, "sample", args)
        self.assertLess(result["sample_bytes"], result["logical_bytes"])
        self.assertFalse(any("projection_method" in row for row in result["results"]))

    def test_rejects_an_inconsistent_saved_forecast(self):
        self.file("x.csv", b"foo" * 300)
        plan = self.plan(codec="gzip")
        result = approved_call(self.app, "sample", dict(plan_id=plan["id"], package_id="P000001"))
        with Store(self.workspace) as store:
            saved = json.loads(
                store.one("SELECT report FROM measurements WHERE id=?", (result["id"],))["report"]
            )
            next(row for row in saved["results"] if row["planned"])["forecast_encoded_bytes"] += 1
            store.db.execute(
                "UPDATE measurements SET report=? WHERE id=?",
                (canonical(saved).decode(), result["id"]),
            )
            store.commit()
        self.assert_problem("MEASUREMENT", "estimates", dict(plan_id=plan["id"]))
