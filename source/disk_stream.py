"""One resumable ordinary-disk copy stream per approved, unpublished replica.

Keep the working file beside the incoming tree so even a crash before the
ownership record is durable cannot promote an abandoned stream into a replica.
All paths come from the reviewed destination and package list.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys
import uuid

from . import recovery
from .util import CHUNK, atomic_json, fsync_dir, no_links, require


def _identity(value):
    return [sys.platform, str(value.st_dev), str(value.st_ino)]


def _owned(path, claim, opened=None):
    visible = no_links(path).lstat()
    require(
        stat.S_ISREG(visible.st_mode)
        and visible.st_nlink == 1
        and visible.st_ino != 0
        and _identity(visible) == claim.get("identity")
        and (opened is None or (os.path.samestat(visible, opened) and opened.st_nlink == 1)),
        "COPY_CONFLICT",
        "Interrupted stream identity changed or is unavailable. Inspect the destination.",
        path=str(path),
    )
    return visible


def _compare(inp, stream, path, claim, progress, hashed):
    before = _owned(path, claim, os.fstat(stream.fileno()))
    length = before.st_size
    require(length <= claim["size"], "COPY_CONFLICT", "Interrupted stream is too long")
    progress.phase("Check interrupted copy", length, "bytes")
    remaining = length
    while remaining:
        progress.check()
        block = stream.read(min(remaining, CHUNK))
        require(
            block and block == inp.read(len(block)),
            "COPY_CONFLICT",
            "Interrupted bytes differ from staging. Nothing was overwritten.",
            path=str(path),
        )
        hashed.update(block)
        remaining -= len(block)
        progress.advance(len(block), str(path))
    after = _owned(path, claim, os.fstat(stream.fileno()))
    require(
        (length, before.st_mtime_ns, before.st_ctime_ns)
        == (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
        "COPY_CONFLICT",
        "Interrupted copy changed while checking its contents",
    )
    if length == claim["size"]:
        require(hashed.hexdigest() == claim["sha256"], "COPY_HASH", "Complete stream differs")
    return length


def _open_existing(name, flags):
    # Never truncate or re-create a missing stream during a checked retry.
    return os.open(
        name, flags | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )


class DiskStream:
    def __init__(self, partial):
        self.tree = partial
        self.marker = partial / "COPY.json"
        self.claim = None
        self.length = 0

    def scratch_example(self):
        """Representative sibling for read-only destination name checks."""
        return self._path("0" * 32)

    def _path(self, token):
        require(
            isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token),
            "COPY_CONFLICT",
            "Invalid copy stream identifier",
        )
        return self.tree.with_name(self.tree.name + "-" + token)

    def inspect(self, state, root, files, kit, progress):
        """Read-only. A stale claim after object publication carries no credit."""
        claim = state.get("stream")
        if claim is None:
            return
        require(
            isinstance(claim, dict) and state["state"] == "INCOMPLETE",
            "COPY_CONFLICT",
            "Invalid copy stream claim",
        )
        name = claim.get("name")
        require(
            isinstance(name, str) and (name in files or name == "RESTORE.py"),
            "COPY_CONFLICT",
            "Unexpected interrupted object",
        )
        source = no_links(root.joinpath(*name.split("/")))
        expected = (
            files[name]
            if name in files
            else {"size": source.stat().st_size, "sha256": kit["files"][name]}
        )
        require(
            claim.get("size") == expected["size"] and claim.get("sha256") == expected["sha256"],
            "COPY_CONFLICT",
            "Interrupted copy no longer matches its receipt",
        )
        path = no_links(self._path(claim.get("token")), missing_ok=True)
        target = no_links(self.tree.joinpath(*name.split("/")), missing_ok=True)
        if target.exists():
            require(
                not path.exists(),
                "COPY_CONFLICT",
                "Both installed and unfinished versions of a copied object exist",
            )
            return
        require(
            path.exists(),
            "COPY_CONFLICT",
            "Interrupted copy is missing. Check the attached medium.",
        )
        _owned(path, claim)
        with source.open("rb") as inp, path.open("rb") as stream:
            self.length = _compare(inp, stream, path, claim, progress, hashlib.sha256())
        self.claim = claim

    def transfer(self, source, target, expected, progress, state):
        name = target.relative_to(self.tree).as_posix()
        claim = self.claim
        # A single chunk, its hash and its exclusive rename are one safe unit
        # inside the unpublished tree. Report it only once it can be reused.
        single = claim is None and expected["size"] <= CHUNK
        progress.check()
        if claim:
            require(
                name == claim["name"] and state.get("stream") == claim,
                "COPY_CONFLICT",
                "Interrupted copy changed since review",
            )
            path = self._path(claim["token"])
            _owned(path, claim)
            output = open(path, "r+b", opener=_open_existing)
        else:
            token = uuid.uuid4().hex
            path = self._path(token)
            output = path.open("xb")
        hashed = hashlib.sha256()
        with output as out, source.open("rb") as inp:
            before = os.fstat(inp.fileno())
            if claim:
                length = _compare(inp, out, path, claim, progress, hashed)
                require(
                    length == self.length,
                    "COPY_CONFLICT",
                    "Interrupted length changed since review",
                )
                out.seek(0, os.SEEK_END)
            else:
                length = 0
                claim = {
                    "token": token,
                    "name": name,
                    "identity": _identity(os.fstat(out.fileno())),
                    "size": expected["size"],
                    "sha256": expected["sha256"],
                }
                if not single:
                    _owned(path, claim, os.fstat(out.fileno()))
                    state["stream"] = claim
                    atomic_json(self.marker, state)
            progress.phase("Copy archive object", expected["size"] - length, "bytes")
            remaining = expected["size"] - length
            while remaining:
                if not single:
                    progress.check()
                block = inp.read(min(remaining, CHUNK))
                require(block, "ARTIFACT_CHANGED", "Staged file ended before its recorded size")
                out.write(block)
                remaining -= len(block)
                hashed.update(block)
                if not single:
                    progress.advance(len(block), str(source))
            require(not inp.read(1), "ARTIFACT_CHANGED", "Staged file exceeds its recorded size")
            out.flush()
            os.fsync(out.fileno())
            after = os.fstat(inp.fileno())
        require(
            (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
            "ARTIFACT_CHANGED",
            "Archive changed during copy",
        )
        if not single:
            progress.check()
        require(
            _owned(path, claim).st_size == expected["size"]
            and hashed.hexdigest() == expected["sha256"],
            "COPY_HASH",
            "Read bytes differ from the package receipt",
        )
        no_links(target, missing_ok=True)
        require(
            not target.exists(), "COPY_CONFLICT", "Output appeared during copy. Refusing overwrite"
        )
        recovery.publish_new(path, target)
        fsync_dir(target.parent)
        fsync_dir(path.parent)
        self.claim = None
        self.length = 0
        if single:
            progress.advance(expected["size"], str(source))
            progress.check()
