"""Exercise same-name subtrees on detached Linux sources through a saved AP2 round trip."""

import argparse
import hashlib
from itertools import zip_longest
import json
import os
import platform
import resource
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from approval_helpers import approved_call, reviewed_app
from replay_edits import create_tree, deep_requests

from archivist import __commit__, __version__, membership, planning
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical, hash_file


def grouped(store, plan_id):
    return dict(
        store.db.execute(
            "SELECT id,snapshot_id FROM packages WHERE plan_id=? AND kind='data' ORDER BY id",
            (plan_id,),
        )
    )


def inspect(app, plan, expected):
    """Check the independent filename rule, all ordered assignments and both ends of each page."""
    digests = {}
    with Store(app.workspace) as store:
        key = plan["id"]
        stored, _, counts = planning.validate_plan(store, key, Progress())
        assert counts["exact_once"] and stored["fingerprint"] == plan["fingerprint"]
        assert grouped(store, key) == {pid: scan for pid, (scan, _) in expected.items()}
        for pid, (_, ids) in expected.items():
            with membership.identities(store, key, pid) as rows:
                assert all(a == b for a, b in zip_longest(ids, (row["id"] for row in rows)))
            digests[pid] = hashlib.sha256(canonical(ids)).hexdigest()
    for pid, (_, ids) in expected.items():
        for offset in (0, len(ids) // 2, max(0, len(ids) - 3)):
            page = app.call("members", dict(plan_id=key, package_id=pid, offset=offset, limit=7))
            assert page["total"] == len(ids)
            assert [row["id"] for row in page["rows"]] == ids[offset : offset + 7]
    return dict(fingerprint=plan["fingerprint"], assignments=digests)


def exercise(root, sources, count):
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(root / "config")
    app = reviewed_app(root / "Control")
    started = time.monotonic()
    scans = []
    for index in range(sources):
        source = root / f"source-{index}"
        create_tree(source, count, exceptions=True, long_components=True)
        scan = approved_call(app, "scan", dict(root=str(source), backend="filesystem"))
        assert (
            scan["counts"]["eligible_files"] == count
            and scan["counts"]["eligible_bytes"] == 9 * count
        )
        scans.append(scan["snapshot_id"])
        source.rename(root / f"offline-{index}")
    detached = time.monotonic()
    initial = approved_call(
        app,
        "plan",
        dict(
            snapshots=scans,
            policy=dict(
                minimum=0, target=4_000_000_000, maximum=4_000_000_000, codec="none", group_depth=1
            ),
        ),
    )
    requests = {}
    expected = {}
    splits = {}
    with Store(app.workspace) as store:
        packages = grouped(store, initial["id"])
        assert sorted(packages.values()) == sorted(scans)
        for pid, snapshot in packages.items():
            changes, ids = deep_requests(store, snapshot, count)
            requests[pid] = dict(
                node_ids=[i for x in changes for i in x["node_ids"]],
                keep_node_ids=[i for x in changes for i in x["keep_node_ids"]],
            )
            expected[pid] = (snapshot, sorted(ids))
            splits[pid] = sorted(ids[1::2]), sorted(ids[::2])
    first, second = list(packages)[:2]
    try:
        app.call(
            "preflight_revise",
            dict(
                plan_id=initial["id"],
                move=dict(node_ids=requests[first]["node_ids"][:1], target=second),
            ),
        )
    except Problem as error:
        assert error.code == "MOVE_SCOPE", error
    else:
        raise AssertionError("Cross-source move accepted")
    assert len(app.call("plans")) == 1
    revisions = [(initial, expected)]
    plan = initial
    for pid, snapshot in packages.items():
        plan = approved_call(app, "revise", dict(plan_id=plan["id"], move=requests[pid]))
        with Store(app.workspace) as store:
            (new,) = set(grouped(store, plan["id"])) - set(expected)
        kept, moved = splits[pid]
        expected = expected.copy()
        expected[pid] = (snapshot, kept)
        expected[new] = (snapshot, moved)
        revisions.append((plan, expected))
    plan = approved_call(
        app, "revise", dict(plan_id=plan["id"], codec_changes={first: dict(codec="gzip")})
    )
    revisions.append((plan, expected))
    edited = time.monotonic()
    before = [inspect(app, *pair) for pair in revisions]
    checked = time.monotonic()
    archive = root / "Offline.ap2"
    receipt = approved_call(app, "export", dict(output=str(archive)))
    assert receipt["readback"] and receipt["sha256"] == hash_file(archive)
    copy = root / "Reopened"
    loaded = approved_call(app, "import", dict(input=str(archive), output=str(copy)))
    assert loaded["state"] == "IMPORTED_UNBOUND"
    reopened = reviewed_app(copy)
    assert len(reopened.call("plans")) == len(revisions)
    saved = time.monotonic()
    after = [inspect(reopened, *pair) for pair in revisions]
    assert before == after and hash_file(archive) == receipt["sha256"]
    assert all(not (root / f"source-{n}").exists() for n in range(sources))
    return dict(
        revisions=after,
        cross_source="MOVE_SCOPE",
        state=loaded["state"],
        archive_bytes=archive.stat().st_size,
        archive_sha256=receipt["sha256"],
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        seconds=dict(
            create_and_scan=detached - started,
            offline_plan_and_edits=edited - detached,
            first_check=checked - edited,
            save_and_import=saved - checked,
            recheck=time.monotonic() - saved,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=int, default=2)
    parser.add_argument("--files-per-source", type=int, default=4096)
    args = parser.parse_args()
    n = args.files_per_source
    if (
        not __debug__
        or platform.system() != "Linux"
        or args.sources < 2
        or n % 128
        or not 128 <= n <= 262144
    ):
        parser.error(
            "Use Linux with assertions, at least two sources and 128 to 262144 files each in multiples of 128"
        )
    with TemporaryDirectory() as folder:
        root = Path(folder)
        report = exercise(root, args.sources, n)
    assert not root.exists()
    print(
        json.dumps(
            dict(
                commit=__commit__,
                version=__version__,
                platform=platform.platform(),
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                sources=args.sources,
                files_per_source=n,
                cleanup=True,
                **report,
            )
        )
    )


if __name__ == "__main__":
    main()
