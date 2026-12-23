"""Linux fixture only. Exercise repeated names, long paths, a loop and a refused directory.
Use one fresh process per depth. No arguments accepting a real source path.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from archivist.application import Application  # noqa: E402
from archivist import issue_schema  # noqa: E402
from scripts.qualified_operations import approved_call  # noqa: E402


def observe(home, depth, width):
    source = home / "tree"
    work = home / "workspace"
    source.mkdir()
    (source / "readable").write_bytes(b"ok")
    (source / "link").symlink_to(source, target_is_directory=True)
    denied = source / "denied"
    denied.mkdir()
    (denied / "hidden").write_bytes(b"unreadable")
    denied.chmod(0)
    entry = "d" * width
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(source, flags)
    levels = 0
    wrote = False
    try:
        while levels < depth:
            os.mkdir(entry, dir_fd=fd)
            child = os.open(entry, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            levels += 1
        with os.fdopen(
            os.open("leaf", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd), "wb"
        ) as f:
            f.write(b"leaf")
        wrote = True
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        real = Path.lstat
        counter = [0]

        def counted(path):
            counter[0] += 1
            return real(path)

        start = time.perf_counter()
        with patch.object(Path, "lstat", counted):
            scan = approved_call(
                app, "scan", {"root": str(source), "backend": "filesystem", "hash_files": False}
            )
        elapsed = time.perf_counter() - start
        db = sqlite3.connect((work / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
        db.execute(issue_schema.VIEW)
        issues = dict(db.execute("SELECT code,COUNT(*) FROM issues GROUP BY code"))
        leaf = db.execute("SELECT count(*) FROM nodes WHERE name='leaf' AND eligible=1").fetchone()[
            0
        ]
        db.close()
        proposal = approved_call(
            app, "plan", {"snapshots": [scan["snapshot_id"]], "policy": {"codec": "none"}}
        )
        print(
            json.dumps(
                dict(
                    depth=depth,
                    width=width,
                    path_bytes=len(os.fsencode(source)) + depth * (width + 1) + 5,
                    elapsed_seconds=round(elapsed, 6),
                    lstat_calls=counter[0],
                    leaf=leaf,
                    issues=issues,
                    eligible=scan["counts"]["eligible_files"],
                    errors=scan["counts"]["errors"],
                    plan=proposal["state"],
                ),
                sort_keys=True,
            ),
            flush=True,
        )
        if proposal["state"] != "BLOCKED" or not scan["counts"]["errors"]:
            raise RuntimeError("Unresolved access error must block a complete plan")
    finally:
        denied.chmod(0o700)
        if wrote:
            os.unlink("leaf", dir_fd=fd)
        # Only remove the private fixture we created, bottom up with bounded descriptors.
        while levels:
            parent = os.open("..", flags, dir_fd=fd)
            os.close(fd)
            os.rmdir(entry, dir_fd=parent)
            fd = parent
            levels -= 1
        os.close(fd)


if __name__ == "__main__":
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise SystemExit("Unprivileged Linux fixture required")
    depth, width = map(int, sys.argv[1:])
    if not (1 <= depth <= 1100 and 1 <= width <= 230 and (width + 1) * depth <= 4700):
        raise ValueError("Outside the bounded test")
    with tempfile.TemporaryDirectory(dir=Path.cwd().parent) as name:
        observe(Path(name), depth, width)
