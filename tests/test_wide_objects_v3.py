"""Real catalogue and reader boundaries without manufacturing petabytes of data."""

from __future__ import annotations

from test_core import Fixture
from approval_helpers import approved_call
from archivist import (
    artifacts,
    foreign_archive,
    linux_tape,
    planning,
    recovery,
    transport_reader,
    web,
)
from archivist.util import Problem


class WideObjects(Fixture):
    def test_one_500_tb_file_and_the_cost_of_framing(self):
        size = 500 * 10**12
        sid = self.import_rows([["D:\\image.raw", size, "133000000000000000", 32]])["snapshot_id"]
        auto = approved_call(self.app, "plan", dict(snapshots=[sid], policy={"codec": "none"}))
        self.assertNotEqual(auto["state"], "BLOCKED", auto)
        self.assertTrue(auto["counts"]["exact_once"])
        page = self.app.call("packages", {"plan_id": auto["id"], "kind": "data"})
        self.assertEqual(page["total"], 1)
        group = page["packages"][0]
        self.assertEqual(group["logical_bytes"], size)
        self.assertGreater(group["estimated_bytes"], size)
        too_small = self.plan(sid, target=size, maximum=size)
        self.assertEqual(too_small["state"], "BLOCKED")
        fits = self.plan(sid, target=size, maximum=group["estimated_bytes"])
        self.assertNotEqual(fits["state"], "BLOCKED")

    def test_signed_lengths_and_exact_desktop_values(self):
        last = (1 << 63) - 1
        self.assertEqual(linux_tape.MAX_TAPE_FILE_BYTES, last)
        self.assertEqual(foreign_archive.MAX_LOGICAL_BYTES, 1 << 48)
        for n in (1 << 48, (1 << 48) + 1, 500 * 10**12, 2**53 + 1, last):
            self.assertEqual(recovery.number(n, "object"), n)
            self.assertEqual(transport_reader.number(n), n)
            policy = dict(target=n, maximum=n)
            planning.Policy(**policy).validate()
            for action, arguments in (
                ("preflight_plan", dict(policy=policy)),
                ("transport_write", dict(media=[dict(capacity=n, reserve=n - 1)])),
                ("tape_capture", dict(max_bytes=n)),
            ):
                self.assertEqual(
                    web.desktop_arguments(action, web.desktop_values(arguments)), arguments
                )
        with self.assertRaises(Problem):
            planning.Policy(maximum=last + 1).validate()
        with self.assertRaises(recovery.RecoveryError):
            recovery.number(last + 1, "object")
        with self.assertRaises(transport_reader.TransportError):
            transport_reader.number(last + 1)

    def test_old_reader_can_still_finish_small_objects_only(self):
        new = dict(helper_capabilities=list(recovery.HELPER_CAPABILITIES))
        legacy = artifacts._reader_limit(dict(helper_capabilities=[recovery.LARGE_PLAN_CAPABILITY]))
        self.assertEqual(legacy, artifacts._reader_limit({}))
        self.assertEqual(artifacts._reader_limit(None), artifacts._reader_limit(new))
        record = dict(artifact_bytes=1, logical_bytes=1, manifest_bytes=1, tar_bytes=1)
        for field in record:
            artifacts._check_receipt_lengths(legacy, {**record, field: 1 << 48})
            wide = {**record, field: (1 << 48) + 1}
            with self.assertRaises(Problem):
                artifacts._check_receipt_lengths(legacy, wide)
            artifacts._check_receipt_lengths(artifacts._reader_limit(new), wide)
