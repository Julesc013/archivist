"""Short-lived Linux POSIX shared memory for cooperative AP2 admission.

A byte-range lock owns each slot for the life of the claiming process.
The kernel drops these locks on exit, including SIGKILL. The first byte
serializes changes. Only a pool digest and a byte count cross processes.
The single descriptor must be shared by all threads in this process:
closing *any* descriptor for the same object drops POSIX record locks.
"""

from __future__ import annotations

from contextlib import contextmanager, suppress
import errno
import hashlib
import os
import stat
import sys
import threading
import time

if sys.platform.startswith("linux"):
    try:
        import _posixshmem as shm
        import fcntl
    except ImportError:
        shm = None
else:
    shm = None

MAGIC = b"Archivist capacity v1\n"
SIZE = 32 + 16


def identity(kind, pool):
    return hashlib.sha256((kind + "\0" + pool).encode()).digest()


def _take(fd, offset):
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, offset)
        return True
    except OSError as error:
        if error.errno not in (errno.EACCES, errno.EAGAIN):
            raise
        return False


def _release(fd, offset):
    fcntl.lockf(fd, fcntl.LOCK_UN, 1, offset)


def _write(fd, value, offset):
    if os.pwrite(fd, value, offset) != len(value):
        raise OSError("Incomplete capacity record")


class Ledger:
    def __init__(self, name):
        self.name = name
        self.lock = threading.Lock()
        self.fd = None
        self.slots = {}
        self.error = None

    def after_fork(self):
        # Record locks belong to the parent. Never adjust them from the child.
        self.lock = threading.Lock()
        self.slots.clear()
        self._close()

    def _close(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            with suppress(OSError):
                os.close(fd)

    def _open(self, create):
        try:
            self.fd = shm.shm_open(self.name, os.O_RDWR)
        except FileNotFoundError:
            if not create:
                return
            # Only the exclusive creator can initialise a new object. Never
            # adopt an unrelated empty name or write to a malformed header.
            self.fd = shm.shm_open(self.name, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                _write(self.fd, MAGIC, 0)
            except OSError:
                with suppress(OSError):
                    if os.fstat(self.fd).st_nlink == 1:
                        shm.shm_unlink(self.name)
                raise

    def _ready(self, fd):
        info = os.fstat(fd)
        if not info.st_nlink and not self.slots:
            # The last owner retired this object while we waited.
            return False
        if (
            info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
        ):
            raise OSError("Unrecognised capacity object")
        if not info.st_size:
            return False  # A peer may still be initialising the header.
        if (
            os.pread(fd, len(MAGIC), 0) != MAGIC
            or (info.st_size - len(MAGIC)) % SIZE
            or info.st_size > info.st_blocks * 512
        ):
            raise OSError("Invalid capacity layout")
        return True

    @contextmanager
    def _transaction(self, create):
        # Do not wait indefinitely for a suspended process or a replaced name.
        deadline = time.monotonic() + 0.25
        held = False
        try:
            while True:
                if self.fd is None:
                    try:
                        self._open(create)
                    except FileExistsError:
                        pass  # Lost exclusive creation. Reopen the winner below.
                    else:
                        if self.fd is None:
                            yield None
                            return
                if self.fd is not None and _take(self.fd, 0):
                    held = True
                    if self._ready(self.fd):
                        yield self.fd
                        return
                    if self.slots:
                        raise OSError("Lost capacity records")
                    self._close()
                    held = False
                    if time.monotonic() >= deadline:
                        raise OSError("Unavailable capacity object")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Capacity ledger is busy")
                time.sleep(0.001)
        finally:
            if not self.slots:
                self._close()
            elif held:
                _release(self.fd, 0)

    def _scan(self, fd, key):
        """Ignore abandoned records. Remember a vacant slot for the next write."""
        end = os.fstat(fd).st_size
        vacant = end
        other_live = False
        others = 0
        own = set(self.slots.values())
        for offset in range(len(MAGIC), end, SIZE):
            if offset in own:
                if offset != self.slots.get(key):
                    other_live = True
            elif _take(fd, offset):
                _release(fd, offset)
                vacant = min(vacant, offset)
            else:
                data = os.pread(fd, SIZE, offset)
                if len(data) != SIZE:
                    raise OSError("Incomplete capacity record")
                other_live = True
                if data[:32] == key:
                    others += int.from_bytes(data[32:], "big")
        return others, vacant, other_live

    def peers(self, key):
        """A read never creates a shared object or changes its records."""
        with self.lock:
            try:
                with self._transaction(False) as fd:
                    return self._scan(fd, key)[0] if fd is not None else 0
            except OSError as exc:
                self.error = type(exc).__name__
                return 0

    def replace(self, key, total, available):
        """Replace the whole local promise for one pool in one transaction."""
        with self.lock:
            if total.bit_length() > 128 or (available is not None and total > available):
                return False
            if not total and key not in self.slots:
                return True
            try:
                with self._transaction(True) as fd:
                    others, vacant, other_live = self._scan(fd, key)
                    if not total:
                        _release(fd, self.slots.pop(key))
                        # Reuse idle slots up to peak concurrency. Resizing a
                        # shared object mid-operation needs separate file-write
                        # authority and must never prevent release of a claim.
                        if not other_live:
                            shm.shm_unlink(self.name)
                    elif available is not None and others + total > available:
                        return False
                    else:
                        offset = self.slots.get(key, vacant)
                        _write(fd, key + total.to_bytes(16, "big"), offset)
                        if key not in self.slots:
                            if not _take(fd, offset):
                                raise OSError("Capacity slot unavailable")
                            self.slots[key] = offset
                    self.error = None
                    return True
            except OSError as exc:
                self.error = type(exc).__name__
                if not total:
                    # Closing the last descriptor also releases a busy slot.
                    self._drop(key)
                    return True
                # A peer holding the gate must not be bypassed. If the host
                # lacks shared memory entirely, retain local admission.
                return not self.slots and not isinstance(exc, TimeoutError)

    def _drop(self, key):
        offset = self.slots.pop(key, None)
        if not self.slots:
            self._close()
        elif offset is not None:
            with suppress(OSError):
                _release(self.fd, offset)


def current_user():
    if shm is None:
        return None
    return Ledger("/archivist-capacity-v1-" + str(os.geteuid()))


def _after_fork():
    if host is not None:
        host.after_fork()


host = current_user()
if host is not None and hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)
