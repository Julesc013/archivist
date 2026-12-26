"""Linux. Reopen the same offline plan with and without the replay cache after a forced exit."""

import argparse
import hashlib
import json
import os
from multiprocessing import get_context
from pathlib import Path
import resource
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from approval_helpers import approved_arguments, reviewed_app
from archivist import __commit__, __version__, membership, ram_recovery, resources
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.util import canonical, hash_file

EDITS = 64


def submit(app, action, **args):
    return Journal(app.workspace).run_session(
        app, action, approved_arguments(app, action, args), Progress()
    )


def groups(app, value):
    result = {}
    with app.trials.access_plan(value["plan_ref"], Progress()) as (store, plan):
        for (key,) in store.db.execute(
            "SELECT id FROM packages WHERE plan_id=? AND kind='data' ORDER BY id", (plan["id"],)
        ):
            with membership.identities(store, plan["id"], key) as rows:
                result[key] = [row["id"] for row in rows]
    return result


def check(app, value, expected):
    actual = groups(app, value)
    assert actual == expected and value["plan"]["counts"]["exact_once"]
    return dict(
        assignment=hashlib.sha256(canonical(actual)).hexdigest(),
        fingerprint=value["plan"]["fingerprint"],
        groups={key: len(rows) for key, rows in actual.items()},
    )


def branches(count):
    # One large folder can cover many ownership spans. Keep every range
    # even so a filename alone tells the independent oracle where it belongs.
    smaller = max(2, 2 * (count // (4 * EDITS)))
    end = 0
    for n in range(EDITS):
        start = end
        end = start + (smaller if n else count - smaller * (EDITS - 1))
        yield f"branch-{n:02}", range(start, end)


def deep_requests(store, snapshot, count):
    directories = dict(
        store.db.execute(
            "SELECT name,id FROM observed_nodes WHERE snapshot_id=? AND kind='directory' AND name LIKE 'branch-%'",
            (snapshot,),
        )
    )
    identities = {
        int(name[6:-4].split("-", 1)[0]): ident
        for name, ident in store.db.execute(
            "SELECT name,id FROM observed_nodes WHERE snapshot_id=? AND kind='file'", (snapshot,)
        )
    }
    assert len(identities) == count and len(directories) == EDITS
    requests = [
        dict(node_ids=[directories[name]], keep_node_ids=[identities[i] for i in entries[1::2]])
        for name, entries in branches(count)
    ]
    return requests, [identities[i] for i in range(count)]


def create_tree(source, count, *, exceptions, long_components):
    folders = branches(count) if exceptions else [("scattered", range(count))]
    suffix = "-" + "é" * 119 if long_components else ""
    for name, entries in folders:
        folder = source / name
        if exceptions:
            levels = ["nested"] * (96 if not entries.start else 4)
            if long_components:
                levels[:4] = ["nested-" + "é" * 124] * 4
            folder = (source / "collection" / name).joinpath(*levels)
        folder.mkdir(parents=True)
        for i in entries:
            leaf = f"entry-{i:06}{suffix}.txt"
            if long_components:
                assert len(os.fsencode(leaf)) == 255
            (folder / leaf).write_bytes(f"{i:08}\n".encode())


def edit(root, count, *, exceptions=False, long_components=False):
    source = root / "Source"
    create_tree(source, count, exceptions=exceptions, long_components=long_components)
    app = reviewed_app(root / "Control")
    first = submit(
        app,
        "export",
        root=str(source),
        retain=True,
        output=str(root / "Start.ap2"),
        policy=dict(
            minimum=0, target=4_000_000_000, maximum=4_000_000_000, codec="none", group_depth=1
        )
        if exceptions
        else dict(minimum=0, target=200_000_000, maximum=800_000_000, codec="none"),
    )
    source.rename(root / "Detached")
    ((initial, ids),) = groups(app, first).items()
    assert ids == sorted(set(ids)) and len(ids) == count
    requests = None
    if exceptions:
        with app.trials.access_plan(first["plan_ref"], Progress()) as (store, _):
            requests, by_name = deep_requests(store, first["scan"]["snapshot_id"], count)
        assert sorted(by_name) == ids
        ids = by_name
    current = first
    other = None
    start = time.monotonic()
    for n in range(EDITS):
        current = submit(
            app,
            "revise",
            plan_id=current["plan_ref"],
            move=dict(requests[n], target=other)
            if exceptions
            else dict(node_ids=ids[2 * n :: 2 * EDITS], target=other),
        )
        assert current["checkpoint"]["changes"] == n + 1
        if n == 0:
            (other,) = set(groups(app, current)) - {initial}
    if exceptions:
        print(
            json.dumps(
                dict(
                    edit_seconds=time.monotonic() - start,
                    largest_branch=len(requests[0]["keep_node_ids"]) * 2,
                    retained_exceptions=sum(len(x["keep_node_ids"]) for x in requests),
                )
            ),
            flush=True,
        )
    expected = {initial: sorted(ids[1::2]), other: sorted(ids[::2])}
    result = check(app, current, expected)
    (root / "expected.json").write_bytes(
        canonical(
            dict(
                job=current["checkpoint"]["job"],
                expected=expected,
                result=result,
                original=first["export"]["sha256"],
            )
        )
    )
    os._exit(71)


def reopen(root, mode):
    state = json.loads((root / "expected.json").read_bytes())
    assert not (root / "Source").exists()
    job = state["job"] if mode != "saved" else json.loads((root / "new.json").read_bytes())["job"]
    before = time.monotonic()
    app = reviewed_app(root / "Control")
    observed = []
    seal = ram_recovery._ReplayFiles.seal

    pressure = {}
    admission = {}
    packages = 0
    budget = ram_recovery._ReplayFiles.check_budget

    def constrain(cache):
        nonlocal packages
        if not cache.ready:
            return budget(cache)
        packages += 1
        # Let the first package finish on the normal cache. Keep the new soft
        # limit for all remaining revisions in this disposable child.
        if packages == 1:
            return budget(cache)
        assert packages == 2
        used = cache.allowance - cache.remaining
        current = int(Path("/proc/self/statm").read_text().split()[0]) * os.sysconf("SC_PAGE_SIZE")
        limit = current + 8 * used
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        assert soft == resource.RLIM_INFINITY or limit < soft
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
        room = resources.window(fresh=True)
        pressure.update(cache_bytes=used, address_limit=limit, headroom=room.available)
        assert room.working // 8 < used
        budget(cache)
        assert not cache.ready and cache.files is None

    def observe(cache, expected):
        seal(cache, expected)
        admission.update(
            allowance=cache.allowance,
            share=cache.body_share if cache.files is not None else None,
            eligible=expected,
            accepted=cache.count,
            retained=cache.allowance - cache.remaining if cache.ready else 0,
        )
        observed.append(cache.ready)

    with patch.object(ram_recovery._ReplayFiles, "seal", observe), patch.object(
        ram_recovery, "FRAME_ENTRIES", 0 if mode == "stream" else ram_recovery.FRAME_ENTRIES
    ), patch.object(
        ram_recovery._ReplayFiles, "check_budget", constrain if mode == "pressure" else budget
    ):
        value = app.call("ram_plan", dict(retain=True, recover_job=job))
    seconds = time.monotonic() - before
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert value["checkpoint"]["changes"] == (0 if mode == "saved" else EDITS)
    assert value["proposals"] == EDITS + 1
    proof = check(app, value, state["expected"])
    assert proof == state["result"] and hash_file(root / "Start.ap2") == state["original"]
    if mode == "automatic":
        result = submit(app, "export", project=value["project"], output=str(root / "Latest.ap2"))
        (root / "new.json").write_bytes(canonical(dict(job=result["checkpoint"]["job"])))
    elif mode == "pressure":
        assert pressure and observed == [True] and packages == 2
    else:
        assert not observed
    app.trials.close()
    print(
        json.dumps(
            dict(
                mode=mode,
                cached=any(observed),
                admission=admission,
                seconds=seconds,
                peak_rss_kib=peak,
                pressure=pressure,
                **proof,
            )
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=4096)
    parser.add_argument(
        "--folder-exceptions",
        action="store_true",
        help="Move 64 subtrees and retain alternate filenames at depths up to 96",
    )
    parser.add_argument(
        "--long-components",
        action="store_true",
        help="Use 255-byte UTF-8 filenames and four equally long nested names per subtree",
    )
    parser.add_argument(
        "--pressure",
        action="store_true",
        help="Also shrink the Linux child address limit after a cached package and check the remaining edits",
    )
    args = parser.parse_args()
    n = args.files
    if (
        not __debug__
        or not 128 <= n <= 262144
        or n % 128
        or not hasattr(sqlite3.Connection, "deserialize")
    ):
        parser.error(
            "Use assertions, SQLite deserialize and a multiple of 128 files from 128 to 262144"
        )
    print(
        json.dumps(
            dict(
                commit=__commit__,
                version=__version__,
                files=n,
                changes=EDITS,
                folder_exceptions=args.folder_exceptions,
                long_components=args.long_components,
                pressure=args.pressure,
                python=sys.version.split()[0],
                sqlite=sqlite3.sqlite_version,
            )
        ),
        flush=True,
    )
    with TemporaryDirectory() as temp:
        root = Path(temp)
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(root / "config")
        for action, arg, expected in [
            (edit, n, 71),
            (reopen, "automatic", 0),
            *([(reopen, "pressure", 0)] if args.pressure else []),
            (reopen, "stream", 0),
            (reopen, "saved", 0),
        ]:
            kwargs = (
                dict(exceptions=args.folder_exceptions, long_components=args.long_components)
                if action is edit
                else {}
            )
            child = get_context("spawn").Process(target=action, args=(root, arg), kwargs=kwargs)
            child.start()
            child.join()
            assert child.exitcode == expected, (arg, child.exitcode)


if __name__ == "__main__":
    main()
