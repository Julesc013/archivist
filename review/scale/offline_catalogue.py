"""Use real packages with deep Unicode paths to exercise offline catalogue storage."""

import argparse
import hashlib
import json
import platform
import resource
import time
from pathlib import Path

from approval_helpers import reviewed_app
from test_core import Fixture
from archivist import __commit__, archive_catalogues, recovery
from archivist.store import Store
from archivist.util import hash_file, canonical
from build_publication import body


def exercise(case, count):
    prefix = "/".join(f"{i:02}-" + "é" * 92 for i in range(16))
    for i in range(count):
        case.file(f"{prefix}/part-{i}/item", body(i))
    plan = case.plan(target=65536, maximum=65536, outer_depth=16)
    start = time.monotonic()
    root = Path(case.build(plan)["path"])
    seal = hash_file(root / "ARCHIVE.json")
    print(
        json.dumps(
            dict(
                stage="build",
                commit=__commit__,
                python=platform.python_version(),
                files=count,
                seconds=time.monotonic() - start,
                catalogue_bytes=(root / "ARCHIVE.json").stat().st_size,
            )
        ),
        flush=True,
    )
    case.source.rename(case.base / "offline-source")
    case.workspace.rename(case.base / "offline-workspace")
    fresh = reviewed_app(case.base / "fresh")
    start = time.monotonic()
    result = fresh.call("catalogue_adopt", {"bundle": str(root)})
    elapsed = time.monotonic() - start
    assert result["catalogue_sha256"] == seal and hash_file(root / "ARCHIVE.json") == seal
    assert result["verification"]["state"] == "CONTENTS_VERIFIED"
    assert result["verification"]["logical_bytes"] == len(body(0)) * count
    key = result["catalogue_id"]
    rows = result["packages"]
    assert rows > count
    last = None
    with Store(fresh.workspace) as store:
        total = store.db.execute(
            "SELECT sum(length(CAST(record AS BLOB))) FROM archive_catalogue_packages WHERE catalogue_id=?",
            (key,),
        ).fetchone()[0]
        canonical_bytes = sum(
            len(canonical(json.loads(raw)))
            for (raw,) in store.db.execute(
                "SELECT record FROM archive_catalogue_packages WHERE catalogue_id=?", (key,)
            )
        )
        sizes = dict(
            store.db.execute(
                "SELECT name, SUM(pgsize) FROM dbstat WHERE name IN "
                "('archive_catalogue_packages','archive_member_indexes','archive_member_names','archive_member_parts') GROUP BY name"
            )
        )
        assert (
            sizes.get("archive_member_parts", sizes.get("archive_member_names", 0)) > 0
            and result["indexed_members"] >= count
        )
        header = archive_catalogues.get(store, key)["detail"]
        assert header["package_count"] == rows and "packages" not in header
    with recovery.scratch_scope(fresh.workspace):
        _, _, refs = recovery.inspect(root)
        for ref in refs:
            if last is None or ref["package_id"] > last["package_id"]:
                last = ref
    root.rename(case.base / "detached")
    start = time.monotonic()
    tail = fresh.call("catalogue_packages", dict(catalogue_id=key, limit=1, offset=rows - 1))
    lookup = time.monotonic() - start
    assert len(tail["rows"]) == 1 and tail["total"] == rows and not tail["source_accessed"]
    assert tail["rows"][0]["package_id"] == last["package_id"]
    assert tail["rows"][0]["receipt_sha256"] == last["receipt_sha256"]
    start = time.monotonic()
    cursor = ""
    found = []
    examined = pages = 0
    digest = hashlib.sha256(body(count - 1)).hexdigest()
    while True:
        page = fresh.call(
            "catalogue_members", dict(catalogue_id=key, criteria={"sha256": digest}, after=cursor)
        )
        assert not page["source_accessed"]
        pages += 1
        examined += page["examined"]
        found.extend(page["rows"])
        if not page["next_after"]:
            break
        assert cursor < page["next_after"]
        cursor = page["next_after"]
    elapsed_search = time.monotonic() - start
    assert examined == result["indexed_members"] and len(found) == 1
    target = found[0]
    assert target["sha256"] == digest
    assert target["name"].endswith(f"/{prefix}/part-{count - 1}/item")
    prefix_start = time.monotonic()
    exact = fresh.call("catalogue_members", dict(catalogue_id=key, prefix=target["name"]))
    prefix_seconds = time.monotonic() - prefix_start
    assert exact["rows"] == [target] and exact["examined"] == 1 and not exact["next_after"]
    return dict(
        stage="adopt",
        cache_table_bytes=sizes,
        member_names=examined,
        search_pages=pages,
        offline_digest_seconds=elapsed_search,
        offline_prefix_seconds=prefix_seconds,
        packages=rows,
        package_record_bytes=total,
        canonical_package_bytes=canonical_bytes,
        above_previous_limit=canonical_bytes > 64 * 1024**2,
        seconds=elapsed,
        offline_tail_seconds=lookup,
        peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=int)
    args = parser.parse_args()
    if not __debug__ or platform.system() != "Linux" or args.files < 1:
        parser.error("Run on Linux with assertions enabled and a positive file count")
    fixture = Fixture()
    fixture.setUp()
    try:
        report = exercise(fixture, args.files)
    finally:
        fixture.tearDown()
    assert not fixture.base.exists()
    print(json.dumps(dict(report, cleanup=True)))
