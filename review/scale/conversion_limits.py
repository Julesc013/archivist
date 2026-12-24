"""Standalone 64/65 archive boundary exercise. Use the kit and its matching tests on PYTHONPATH."""

import json
import os
import time
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch

from approval_helpers import approved_call
from test_conversion_v3 import Conversion
from archivist import __commit__, recovery
from archivist.store import Store
from archivist.util import hash_file


def run(case):
    begin = time.monotonic()
    n = 65
    case.files = {f"g{i:02d}/f{j:02d}": bytes([i, j]) * 7 for i in range(n) for j in range(n)}
    for name, data in case.files.items():
        case.file(name, data)
    (case.source / "Empty").mkdir()
    plan = case.plan(codec="gzip", maximum=64000000, target=32000000)

    def request(task, **kw):
        return approved_call(case.app, task, dict(plan_id=plan["id"], **kw))

    ids = {
        p["anchor"]: p["id"]
        for p in case.app.call("packages", dict(plan_id=plan["id"], kind="data", limit=100))[
            "packages"
        ]
    }
    assert len(ids) == n, len(ids)
    order = {name: [] for name in ids}
    with Store(case.workspace) as store:
        for row in store.rows("SELECT * FROM nodes WHERE kind='file' ORDER BY id"):
            order[store.observed_path(row).split("/")[0]].append(row["id"])
    first = min(order, key=lambda k: order[k][-1])
    rest = sorted(set(ids) - {first})
    for node, group in zip(order[first][:-1], rest):
        plan = request("revise", move={"node_ids": [node], "target": ids[group]})
    case.parent = Path(case.build(plan)["path"])

    def inventory():
        return {
            str(p.relative_to(case.parent)): hash_file(p)
            for p in case.parent.rglob("*")
            if p.is_file()
        }

    expected = inventory()
    case.source.rename(case.base / "offline")
    case.output = case.base / "merged"

    def merge(count):
        merged = request("revise", merge=[ids[x] for x in ([first] + rest)[:count]])
        return dict(plan_id=merged["id"], from_archive=str(case.parent), output=str(case.output))

    refusal = case.assert_problem(
        "CONVERSION_FAN_IN", "preflight_build", dict(merge(65), conversion_scratch=1000000)
    )
    assert refusal.detail["maximum"] == 64
    args = merge(64)
    err = case.assert_problem(
        "CONVERSION_SCRATCH", "preflight_build", dict(args, conversion_scratch=1)
    )
    size = err.detail["required_bytes"]
    case.assert_problem(
        "CONVERSION_SCRATCH", "preflight_build", dict(args, conversion_scratch=size - 1)
    )
    assert not case.output.exists()
    args["conversion_scratch"] = size
    review = case.app.call("preflight_build", args)
    report = review["conversion_reads"]
    assert report["scratch"]["maximum_open_manifests"] == 64
    assert len(report["scratch"]["inputs"]) == 60
    original = recovery.decoded_members
    live = peak = 0

    @contextmanager
    def observed(*args):
        nonlocal live, peak
        live += 1
        peak = max(live, peak)
        try:
            with original(*args) as members:
                yield members
        finally:
            live -= 1

    with patch.object(recovery, "decoded_members", observed):
        result = case.app.call("build", dict(args, approval=review["approval"]))
        assert result["state"] == "COMPLETE"
    assert peak == 4 and live == 0
    assert not list(case.workspace.glob("archivist-conversion-*"))
    assert inventory() == expected
    case.restore_without_parent(recovery.validate_kit(case.output)["index"])
    return dict(
        commit=__commit__,
        source_files=len(case.files),
        placement_revisions=len(rest),
        over_limit_65=refusal.code,
        short_one_byte="CONVERSION_SCRATCH",
        manifests=64,
        scratch_count=60,
        scratch_size=size,
        peak_live_decoders=peak,
        parent_unchanged=True,
        restore="independent, exact payload bytes and empty directory",
        seconds=round(time.monotonic() - begin, 3),
        status="PASS",
    )


if __name__ == "__main__":
    assert __debug__
    case = Conversion()
    case.setUp()
    try:
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(case.base / "settings")
        print(json.dumps(run(case), indent=2))
    finally:
        case.tearDown()
