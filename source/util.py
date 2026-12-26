"""Small shared primitives. No filesystem mutation at import time."""

from __future__ import annotations
import contextlib
import errno
import hashlib
import io
import json
import os
import re
import stat
import sys
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Iterator
from . import resources
from .recovery import (
    transfer_blocks,
    MAX_MEMBER_PATH_BYTES,
    normalize_system_path,
    paths_disjoint,
    root_to_leaf,
)

CHUNK = 1024 * 1024
APP_ID = 0x41503230


class Problem(Exception):
    def __init__(self, code: str, message: str, **detail: Any):
        super().__init__(message)
        self.code, self.detail = code, detail

    def record(self) -> dict:
        return {"code": self.code, "message": str(self), "detail": self.detail}


def require(condition: bool, code: str, message: str, **detail: Any) -> None:
    if not condition:
        raise Problem(code, message, **detail)


def now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def streamed_digest(value: Any, *, sort_keys=True, newline=False) -> str:
    """Hash compact ASCII JSON without constructing a second document in memory."""
    hashed = hashlib.sha256()
    encoder = json.JSONEncoder(
        ensure_ascii=True, sort_keys=sort_keys, separators=(",", ":"), allow_nan=False
    )
    for fragment in encoder.iterencode(value):
        hashed.update(fragment.encode("ascii"))
    if newline:
        hashed.update(b"\n")
    return hashed.hexdigest()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def uid(prefix: str) -> str:
    return prefix + "-" + uuid.uuid4().hex[:16]


def json_read(path: Path, limit: int = 16 * 1024 * 1024) -> Any:
    require(
        path.is_file() and path.stat().st_size <= limit,
        "JSON_SIZE",
        "Missing or oversized JSON document",
        path=str(path),
    )

    with path.open("r", encoding="utf-8-sig") as stream:
        return parse_json(stream.read())


def parse_json(text):
    """Parse a bounded document without silently choosing between contradictory keys."""

    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "JSON_DUPLICATE", "Duplicate JSON key", key=key)
            result[key] = value
        return result

    def invalid_number(value):
        raise Problem("JSON_NUMBER", "Non-finite JSON number")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid_number)


def fsync_dir(path: Path) -> None:
    # Windows has no equivalent to POSIX directory fsync in the standard library.
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def partial_sibling(path: Path, *, hidden=False, preview=False) -> Path:
    """Reserve the same basename width in preflight as in the writer."""
    suffix = "00000000" if preview else uuid.uuid4().hex[:8]
    return path.with_name(("." if hidden else "") + path.name + ".partial-" + suffix)


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = partial_sibling(path)
    try:
        with temp.open("xb") as out:
            out.write(canonical(value) + b"\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        fsync_dir(path.parent)
    except BaseException:
        # A partial is retained as failure evidence; no completed file is advertised.
        raise


class DigestReader(io.RawIOBase):
    """Hash the exact bytes supplied to a decoder without closing its source."""

    def __init__(self, stream, length, progress, code):
        self.code = code
        self.stream = stream
        self.remaining = length
        self.progress = progress
        self.checksum = hashlib.sha256()

    def readable(self):
        return True

    def readinto(self, buffer):
        if not self.remaining or not buffer:
            return 0
        self.progress.check()
        view = memoryview(buffer)[: self.remaining]
        count = self.stream.readinto(view)
        require(count, self.code, "Input ended before its recorded length")
        self.checksum.update(view[:count])
        self.remaining -= count
        return count


def hash_file(path: Path, progress=None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in transfer_blocks(stream, lambda: min(CHUNK, resources.transfer_bytes())):
            h.update(block)
            if progress:
                progress.advance(len(block), str(path))
    return h.hexdigest()


MAX_AGGREGATE = ((1 << 63) - 1) ** 2  # Signed row count times signed object length.


def aggregate_bytes(value: str | int | float) -> int:
    return bytes_value(value, maximum=MAX_AGGREGATE)


def bytes_value(value: str | int | float, *, maximum=(1 << 63) - 1) -> int:
    if type(value) is int:
        require(0 <= value <= maximum, "SIZE_RANGE", "Byte size is out of range")
        return value
    text = str(value).strip()
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([KMGTPEZY]?i?B)?", text, re.I)
    if m is None:
        raise Problem(
            "SIZE_FORMAT", "Use integer bytes or a unit such as 100GB or 100GiB", value=text
        )
    from decimal import Decimal, localcontext

    unit = (m[2] or "B").upper()
    power = "BKMGTPEZY".index(unit[0]) if unit[0] != "B" else 0
    with localcontext() as context:
        context.prec = len(m[1]) + 25
        result = int(Decimal(m[1]) * ((1024 if "I" in unit else 1000) ** power))
    require(0 <= result <= maximum, "SIZE_RANGE", "Byte size is out of range")
    return result


def add_allocated_bytes(total, info):
    """Accumulate observed 512-byte block counts, retaining unknown allocation."""
    blocks = getattr(info, "st_blocks", None)
    if total is None or type(blocks) is not int or blocks < 0:
        return None
    return total + blocks * 512


def sizes(n: int) -> str:
    def one(base, units):
        x = float(n)
        i = 0
        while abs(x) >= base and i < len(units) - 1:
            x /= base
            i += 1
        return f"{x:,.2f} {units[i]}" if i else f"{n:,} B"

    return (
        one(1000, ["B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB"])
        + " / "
        + one(1024, ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB", "ZiB", "YiB"])
    )


def rel_parts(value: str, root_ok: bool = False, *, max_bytes=MAX_MEMBER_PATH_BYTES) -> list[str]:
    require(isinstance(value, str), "PATH_TYPE", "Path must be a string")
    if value == "" and root_ok:
        return []
    require(
        value and len(value.encode("utf-8", "strict")) <= max_bytes,
        "PATH_LENGTH",
        "Empty or excessively long member path",
    )
    parts = value.split("/")
    require(
        not value.startswith(("/", "\\"))
        and "\\" not in value
        and "\0" not in value
        and not re.match(r"^[A-Za-z]:", value),
        "UNSAFE_PATH",
        "Unsafe archive member path",
        path=value,
    )
    require(
        all(p not in ("", ".", "..") for p in parts),
        "UNSAFE_PATH",
        "Empty or traversing path component",
        path=value,
    )
    return parts


def portable_name(name: str) -> bool:
    stem = name.split(".")[0].upper()
    return not (
        re.search(r'[<>:"|?*\\\x00-\x1f]', name)
        or name.endswith((" ", "."))
        or stem
        in {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
    )


def collision_key(name: str) -> str:
    # Conservative interchange collision detector, NOT a filesystem identity rule.
    return unicodedata.normalize("NFC", name).casefold()


@contextlib.contextmanager
def draft_file(temp, *, changed, replace_to=None):
    """Exclusively create this attempt's output. Never sweep by name."""
    stream = temp.open("x+b")
    try:
        created = os.fstat(stream.fileno())

        def owned():
            item = no_links(temp).lstat()
            return (
                created.st_ino
                and stat.S_ISREG(item.st_mode)
                and item.st_nlink == 1
                and os.path.samestat(item, created)
            )

        try:
            yield stream
            stream.close()  # required before publishing on Windows
            require(owned(), changed, "The temporary file changed before publication")
            if replace_to is not None:
                os.replace(temp, replace_to)
        except BaseException as error:
            if isinstance(error, Problem) and error.code == changed:
                raise
            # On uncertainty retain the file. A cleanup failure must not hide
            # the original I/O, readback or cancellation error.
            with contextlib.suppress(Exception):
                if owned():
                    # A full filesystem can fail again flushing buffered data
                    # on close, even though the descriptor was released.
                    with contextlib.suppress(OSError):
                        stream.close()
                    if stream.closed and owned():
                        temp.unlink()
                        fsync_dir(temp.parent)
            raise
    finally:
        with contextlib.suppress(Exception):
            stream.close()


@contextlib.contextmanager
def kit_file(path, *, replace=False):
    """Sync a control, then publish it under the same draft ownership checks."""
    draft = path.with_name(path.name + ".kit-" + uuid.uuid4().hex) if replace else path
    with draft_file(
        draft, changed="KIT_DRAFT_CHANGED", replace_to=path if replace else None
    ) as stream:
        yield stream
        stream.flush()
        os.fsync(stream.fileno())
    if replace:
        fsync_dir(path.parent)


def regular_identity(st, code, message):
    """Portable review fields using path stat on both sides of approval."""
    require(stat.S_ISREG(st.st_mode) and not is_link(st), code, message)
    return {
        "device": str(st.st_dev),
        "inode": str(st.st_ino),
        "bytes": st.st_size,
        "mtime_ns": str(st.st_mtime_ns),
        "ctime_ns": str(st.st_ctime_ns),
    }


def is_link(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def no_links(path: Path, missing_ok: bool = False) -> Path:
    path = normalize_system_path(os.path.expanduser(str(path)))
    for p in root_to_leaf(path):
        try:
            st = p.lstat()
        except FileNotFoundError:
            require(missing_ok, "MISSING_PATH", "Path does not exist", path=str(p))
            continue
        require(
            not is_link(st),
            "LINK_PATH",
            "Symbolic links and reparse points are not permitted here",
            path=str(p),
        )
    return path


def ensure_directories(path: Path) -> None:
    """Create missing directories in order, independent of the Python recursion limit."""
    path = normalize_system_path(path)
    for directory in root_to_leaf(path):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            directory.mkdir(exist_ok=True)
            info = directory.lstat()
        require(
            stat.S_ISDIR(info.st_mode) and not is_link(info),
            "LINK_PATH",
            "Expected a directory without links or reparse points",
            path=str(directory),
        )


def within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def disjoint(a: Path, b: Path) -> bool:
    return paths_disjoint(a, b)


def root_identity(path: Path) -> dict:
    st = path.stat()
    return {"device": str(st.st_dev), "inode": str(st.st_ino), "platform": sys.platform}


def _lock_identity(path: Path, value) -> None:
    require(not is_link(value), "LOCK_LINK", "Lock path is a link or reparse point", path=str(path))
    require(
        stat.S_ISREG(value.st_mode) and value.st_nlink == 1,
        "LOCK_TYPE",
        "Lock path must be an ordinary file with one link",
        path=str(path),
    )


def _check_lock_binding(path: Path, fd: int, parent: dict) -> None:
    observed = path.lstat()
    opened = os.fstat(fd)
    _lock_identity(path, observed)
    _lock_identity(path, opened)
    require(
        (observed.st_dev, observed.st_ino) == (opened.st_dev, opened.st_ino)
        and root_identity(no_links(path.parent)) == parent,
        "LOCK_CHANGED",
        "Lock file or parent identity changed",
        path=str(path),
    )


@contextlib.contextmanager
def locked(path: Path) -> Iterator[None]:
    path = no_links(Path(path), missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    parent = root_identity(no_links(path.parent))
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = None
    acquired = False
    primary = None
    try:
        # Exclusive creation and post-open identity checks avoid mutating a link,
        # special object or a replaced file before it has been validated.
        for _ in range(3):
            try:
                before = path.lstat()
            except FileNotFoundError:
                try:
                    fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    continue
            else:
                _lock_identity(path, before)
                fd = os.open(path, flags)
                opened = os.fstat(fd)
                require(
                    (before.st_dev, before.st_ino) == (opened.st_dev, opened.st_ino),
                    "LOCK_CHANGED",
                    "Lock identity changed before it was opened",
                    path=str(path),
                )
            break
        require(
            fd is not None, "BUSY", "Lock file kept changing during acquisition", path=str(path)
        )
        _check_lock_binding(path, fd, parent)
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"0")
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            busy = exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK)
            raise Problem(
                "BUSY" if busy else "LOCK_UNAVAILABLE",
                "Another operation owns this workspace or destination"
                if busy
                else "The host could not establish the required exclusive file lock",
                path=str(path),
                errno=exc.errno,
            ) from exc
        acquired = True
        _check_lock_binding(path, fd, parent)
        yield
    except BaseException as exc:
        primary = exc
        raise
    finally:
        failures = []
        if acquired:
            try:
                _check_lock_binding(path, fd, parent)
            except Exception as exc:
                failures.append({"step": "identity", "error": str(exc)})
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception as exc:
                failures.append({"step": "unlock", "error": str(exc)})
        if fd is not None:
            try:
                os.close(fd)
            except Exception as exc:
                failures.append({"step": "close", "error": str(exc)})
        if failures:
            if primary is not None:
                primary.lock_cleanup_errors = failures
                if isinstance(primary, Problem):
                    primary.detail["lock_cleanup_errors"] = failures
            else:
                raise Problem(
                    "LOCK_CLEANUP",
                    "The operation ended but lock cleanup or identity checks failed",
                    path=str(path),
                    errors=failures,
                )


@contextlib.contextmanager
def regular_source(root: Path, relative: str, *, max_bytes=MAX_MEMBER_PATH_BYTES, buffering=-1):
    """No-follow descriptor traversal on POSIX; checked path traversal on Windows.

    Windows path validation is best effort against concurrent hostile replacement;
    this is not a sandbox for an attacker controlling the source directory.
    """
    parts = rel_parts(relative, max_bytes=max_bytes)
    root = no_links(root)
    directory_fd = None
    try:
        if os.name != "nt" and os.open in os.supports_dir_fd:
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            directory_fd = os.open(root, flags)
            for part in parts[:-1]:
                child_fd = os.open(part, flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = child_fd
            final = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
                dir_fd=directory_fd,
            )
        else:
            target = no_links(root.joinpath(*parts))
            final = os.open(target, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        with os.fdopen(final, "rb", buffering=buffering) as stream:
            st = os.fstat(stream.fileno())
            require(
                stat.S_ISREG(st.st_mode) and not is_link(st),
                "NOT_REGULAR",
                "Source is not an ordinary regular file",
                path=relative,
            )
            yield stream, st
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
