"""Exercise retained staging and independent recovery on a disposable 8 MiB Linux volume."""

import json
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from control_exhaustion import isolated, volume
from test_core import Fixture
from archivist import __commit__, kit_publication
from archivist.util import Problem
from paged_catalogue import reader


LIMIT = 8 * 1024**2


def trial(fixture, disk):
    for n in range(32):
        fixture.file(f"used & tested/file-{n:03d}", bytes([n]) * 18000)
    plan = fixture.plan(target=32768, maximum=32768)
    root = disk / "retained"
    args = dict(plan_id=plan["id"], output=str(root))
    review = fixture.app.call("preflight_build", args)
    required = review["estimated_required_bytes"]
    assert 0 < required < LIMIT
    reserve = disk / "temporary-filler"
    reserve.write_bytes(b"x" * (LIMIT - required + 1))
    try:
        fixture.app.call("build", dict(args, approval=review["approval"]))
    except Problem as exc:
        assert exc.code == "STAGING_SPACE", exc
        refused = exc.code
    else:
        raise AssertionError("Insufficient stage was accepted")
    assert not root.exists()
    reserve.unlink()
    before = shutil.disk_usage(disk).free
    observed = 0
    original = kit_publication._check_current

    def observe(*args, **kwargs):
        nonlocal observed
        observed = max(observed, before - shutil.disk_usage(disk).free)
        return original(*args, **kwargs)

    with patch.object(kit_publication, "_check_current", observe):
        result = fixture.app.call("build", dict(args, approval=review["approval"]))
    retained = before - shutil.disk_usage(disk).free
    assert result["state"] == "COMPLETE" and result["packages"] == 33
    assert retained <= observed <= required
    assert not list(root.glob(".archive-planner-kit*"))
    fixture.source.rename(fixture.base / "offline-source")
    fixture.workspace.rename(fixture.base / "offline-workspace")
    output = fixture.base / "restored"
    restored = reader(root, fixture.standalone_scratch(), output)
    (namespace,) = output.iterdir()
    expected = {f"file-{n:03d}": bytes([n]) * 18000 for n in range(32)}
    assert {p.name: p.read_bytes() for p in (namespace / "used & tested").iterdir()} == expected
    return dict(
        commit=__commit__,
        python=sys.version.split()[0],
        limit=LIMIT,
        estimated=required,
        controls=review["capacity_breakdown"]["set_allowance_bytes"],
        largest_observed_at_publication=observed,
        retained=retained,
        refused=refused,
        restored=restored,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    if len(sys.argv) == 1:
        isolated([sys.executable, "-B", str(Path(__file__).resolve())], limit=LIMIT)
    elif len(sys.argv) == 3 and sys.argv[1] == "isolated":
        target = volume(Path(sys.argv[2]), limit=LIMIT)
        case = Fixture()
        case.setUp()
        try:
            print(json.dumps(trial(case, target)))
        finally:
            case.tearDown()
