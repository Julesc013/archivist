"""Explicit bounded data-only operation files; the existing parser is authoritative."""

from __future__ import annotations

import contextlib
import os
import sys
import stat
from pathlib import Path

from . import operation_explanation, resources, source_media
from .recovery import publish_new
from .util import (
    canonical,
    digest,
    fsync_dir,
    no_links,
    regular_identity,
    require,
    root_identity,
    uid,
)


def _identity(value):
    return (
        value.st_dev,
        value.st_ino,
        stat.S_IFMT(value.st_mode),
        value.st_size,
        value.st_mtime_ns,
    )


def _state(value):
    return (*_identity(value), value.st_ctime_ns)


def archive_selection(bundle):
    """Bind attached media without reading any archive content during enqueue."""
    root = no_links(Path(bundle), missing_ok=True)
    try:
        identity = root_identity(root)
    except FileNotFoundError:
        # Pending requests for a yet-to-be-attached volume carry no identity.
        return None
    controls = {}
    for name in ("ARCHIVE.json", "SHA256SUMS"):
        try:
            info = (root / name).lstat()
        except FileNotFoundError:
            controls[name] = None
        else:
            controls[name] = regular_identity(
                info, "ARCHIVE_SELECTION_CHANGED", "Expected an ordinary archive control file"
            )
    return digest({"root": identity, "controls": controls})


def bind_archive(bundle, expected=None):
    """Identify attached media, or check the selection already made by the caller."""
    selected = archive_selection(bundle)
    require(
        expected is None or selected == expected,
        "ARCHIVE_SELECTION_CHANGED",
        "The selected archive changed. Check the medium and submit a new job.",
    )
    return selected


@contextlib.contextmanager
def checked_archive(bundle, expected):
    """Bridge a direct or queued selection to the reader's verified kit."""
    selected = bind_archive(bundle, expected)
    yield selected
    if selected is not None:
        bind_archive(bundle, selected)


@contextlib.contextmanager
def checked_input(path, maximum, *, code="INTENT_FILE", nonempty=False):
    """Pin an ordinary input, compare like stat APIs, and recheck after reading.

    Windows Python path stat may report creation time as ctime while fstat
    reports change time (the scanner already handles this distinction).
    Compare native identity, type, length and mtime across APIs. Compare the
    complete ctime-inclusive state within each API before/after; do not discard
    descriptor change-time evidence.
    """
    path = no_links(Path(path))
    before = path.lstat()
    parent = path.parent
    parent_before = parent.stat()
    require(
        stat.S_ISREG(before.st_mode)
        and not (nonempty and before.st_size == 0)
        and before.st_size <= maximum,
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
            and _identity(opened) == _identity(before)
            and (sys.platform == "win32" or opened.st_ctime_ns == before.st_ctime_ns),
            code,
            "File identity, length or timestamps changed while opening",
        )
        yield stream, before
        after = os.fstat(stream.fileno())
        visible = no_links(path).lstat()
        parent_after = parent.stat()
        require(
            _state(opened) == _state(after)
            and _state(before) == _state(visible)
            and _identity(after) == _identity(visible)
            and (parent_before.st_dev, parent_before.st_ino)
            == (parent_after.st_dev, parent_after.st_ino),
            code,
            "File or parent changed while reading",
        )


def read_regular(path, maximum, *, code="INTENT_FILE"):
    with checked_input(path, maximum, code=code) as (stream, before):
        # A working allowance can be much larger than this file. Read the
        # observed length plus one byte to catch growth without reserving it.
        data = stream.read(before.st_size + 1)
        require(
            len(data) <= maximum and len(data) == before.st_size,
            code,
            "File length changed or exceeded its limit while reading",
        )
    return data


def read(path):
    raw = read_regular(path, resources.window(fresh=True).queue)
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
    budget = resources.window(fresh=True).queue
    data = canonical(validate(store, intent)) + b"\n"
    require(
        len(data) <= budget,
        "INTENT_LIMIT",
        "Free memory before exporting the complete operation file",
        requested=len(data),
        allowance=budget,
    )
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
        read_regular(partial, budget) == data,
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
