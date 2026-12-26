"""Compare one automatic forecast with the archive and independent recovery on Linux."""

import argparse
import json
import resource
import sys
import time

from paged_catalogue import reader
from test_core import Fixture
from archivist import __commit__, recovery


def item(i):
    return f"index-{i:06}-" + "é" * 84, b"" if i % 5 == 0 else i.to_bytes(8, "little")


def exercise(case, count):
    payload = names = nonempty = 0
    for i in range(count):
        name, body = item(i)
        case.file(name, body)
        names += len(name.encode())
        payload += len(body)
        nonempty += bool(body)
    plan = case.plan(codec="gzip", level=6, target=64 << 20, maximum=64 << 20)
    args = dict(plan_id=plan["id"], package_id="P000001", planned=True)
    start = time.monotonic()
    review = case.app.call("preflight_sample", args)
    assert review["whole"] and review["files"] == nonempty and review["read_bytes"] == payload
    report = case.app.call("sample", dict(args, approval=review["approval"]))
    elapsed = time.monotonic() - start
    assert report["whole"] and report["total_files"] == count
    (measurement,) = report["results"]
    assert measurement["projection_method"] == "complete_tar"
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    root, index, refs = recovery.inspect(case.build(plan)["path"])
    ref = next(r for r in refs if r["package_id"] == args["package_id"])
    _, path, _ = recovery.validate_receipt(root, ref)
    actual = path.stat().st_size
    assert measurement["forecast_encoded_bytes"] == actual

    case.source.rename(case.base / "detached-source")
    case.workspace.rename(case.base / "detached-workspace")
    out = case.base / "result"
    restored = reader(root, case.standalone_scratch(), out)
    folder = out / index["sources"][0]["namespace"]
    assert sum(1 for _ in folder.iterdir()) == count
    for i in range(count):
        name, body = item(i)
        assert (folder / name).read_bytes() == body
    return dict(
        commit=__commit__,
        python=sys.version.split()[0],
        files=count,
        nonempty=nonempty,
        payload_bytes=payload,
        basename_bytes=names,
        estimated_working_bytes=review["estimated_working_bytes"],
        process_peak_through_trial_kib=peak,
        review_and_measure_seconds=round(elapsed, 3),
        framed_bytes=measurement["framed_input_bytes"],
        forecast_bytes=measurement["forecast_encoded_bytes"],
        archive_bytes=actual,
        restored=restored,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=int, nargs="?", default=1800)
    args = parser.parse_args()
    if not __debug__ or args.files < 2 or not sys.platform.startswith("linux"):
        parser.error("Use Linux with assertions enabled and at least two files")
    fixture = Fixture()
    fixture.setUp()
    try:
        result = exercise(fixture, args.files)
    finally:
        fixture.tearDown()
    assert not fixture.base.exists()
    print(json.dumps(dict(result, cleanup=True)))
