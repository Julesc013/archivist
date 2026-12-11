"""Explicit bounded data-only operation files; the existing parser is authoritative."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from . import operation_explanation, source_media
from .recovery import publish_new
from .util import canonical, digest, fsync_dir, no_links, require, uid

MAX_BYTES = 192 * 1024


def read_regular(path, maximum, *, code="INTENT_FILE"):
    path = no_links(Path(path))
    before = path.lstat()
    require(
        stat.S_ISREG(before.st_mode) and before.st_size <= maximum,
        code,
        "Choose a bounded ordinary file; links, devices and oversized files are refused",
    )
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(opened.st_mode)
            and (opened.st_dev, opened.st_ino) == (before.st_dev, before.st_ino),
            code,
            "File identity changed while opening",
        )
        data = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())

    def identity(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

    require(
        len(data) <= maximum
        and len(data) == before.st_size
        and identity(before) == identity(after) == identity(path.lstat()),
        code,
        "File changed or exceeded its limit while reading",
    )
    return data


def read(path):
    raw = read_regular(path, MAX_BYTES)
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        require(False, "INTENT_FORMAT", "Operation files require UTF-8")
    return operation_explanation.parse_intent(text)


def validate(store, intent):
    value = operation_explanation.parse_intent(canonical(intent).decode("ascii"))
    require(
        value["workspace"] == str(store.root),
        "INTENT_WORKSPACE",
        "Export only an intent for this open workspace",
    )
    current = source_media.read(store.root)
    require(
        value["source_policy"] == {"revision": current["revision"], "digest": digest(current)}
        and value["protected_sources"] == [item["root"] for item in current["assignments"]],
        "INTENT_PROTECTION",
        "Source protection changed; describe the operation again",
    )
    require(
        value["action"] != "export_intent",
        "INTENT_ACTION",
        "An operation file export cannot recursively export another intent",
    )
    return value


def publish(store, output, intent, progress):
    data = canonical(validate(store, intent)) + b"\n"
    output = no_links(Path(output), missing_ok=True)
    require(
        not output.exists() and output.parent.is_dir(),
        "INTENT_TARGET",
        "Choose a new operation file under an existing directory",
    )
    partial = output.with_name("." + output.name + ".partial-" + uid("intent"))
    progress.check()
    with partial.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    require(
        read_regular(partial, MAX_BYTES) == data,
        "INTENT_READBACK",
        "Operation file readback differs from the reviewed intent",
    )
    progress.check()
    publish_new(partial, output)
    fsync_dir(output.parent)
    return {
        "path": str(output),
        "bytes": len(data),
        "format": operation_explanation.INTENT_FORMAT,
        "intent_digest": intent["digest"],
        "execution_approved": False,
        "state": "EXPORTED",
    }
