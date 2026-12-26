"""Measure cumulative control-file publication on real, independently restored packages."""

import argparse
import hashlib
import json
from pathlib import Path
import resource
import sys
import time
from unittest.mock import patch

from test_core import Fixture
from paged_catalogue import reader
from archivist import __commit__, artifacts, recovery


def body(number):
    return hashlib.sha256(str(number).encode()).digest() * 563


def exercise(fixture, count):
    for number in range(count):
        fixture.file(f"item-{number:05d}.bin", body(number))
    plan = fixture.plan(target=32768, maximum=32768)
    checkpoints = []
    reads = 0
    publish = artifacts.publish_bundle
    decode = recovery._receipt_json

    def observe_publish(output, store, plan, sources, refs, *args, **kwargs):
        checkpoints.append(len(refs))
        return publish(output, store, plan, sources, refs, *args, **kwargs)

    def observe_decode(*args, **kwargs):
        nonlocal reads
        reads += 1
        return decode(*args, **kwargs)

    with patch.object(artifacts, "publish_bundle", observe_publish), patch.object(
        recovery, "_receipt_json", observe_decode
    ):
        start = time.perf_counter()
        root = Path(fixture.build(plan)["path"])
        elapsed = time.perf_counter() - start
    before_restore = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    index = recovery.validate_kit(root)["index"]
    assert len(index["packages"]) == count + 1 and index["scope"] == "COMPLETE_PLAN"
    fixture.source.rename(fixture.base / "offline-source")
    fixture.workspace.rename(fixture.base / "offline-workspace")
    scratch = fixture.standalone_scratch()
    namespace = index["sources"][0]["namespace"]
    last = next(ref for ref in reversed(index["packages"]) if ref["logical_bytes"])
    subset = fixture.base / "subset"
    selected = reader(root, scratch, subset, "--package", last["package_id"])
    (item,) = (subset / namespace).iterdir()
    assert selected["packages"] == 1 and item.read_bytes() == body(int(item.stem[5:]))
    full = fixture.base / "full"
    restored = reader(root, scratch, full)
    assert restored["packages"] == count + 1
    assert len(list((full / namespace).iterdir())) == count
    for number in range(count):
        assert (full / namespace / f"item-{number:05d}.bin").read_bytes() == body(number)
    return dict(
        commit=__commit__,
        python=sys.version.split()[0],
        files=count,
        packages=len(index["packages"]),
        input_bytes=count * len(body(0)),
        catalogue_bytes=(root / "ARCHIVE.json").stat().st_size,
        build_seconds=round(elapsed, 3),
        process_peak_kib=before_restore,
        publications=len(checkpoints),
        references_submitted=sum(checkpoints),
        receipt_reads=reads,
        selected=selected,
        full=restored,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=int)
    args = parser.parse_args()
    if not __debug__ or sys.platform != "linux" or args.files < 1:
        parser.error("Use Linux Python with assertions enabled and a positive file count")
    case = Fixture()
    case.setUp()
    try:
        print(json.dumps(exercise(case, args.files)))
    finally:
        case.tearDown()
