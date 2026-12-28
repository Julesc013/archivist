"""Live headroom and lazy working allowances. No host values are plan inputs."""

from __future__ import annotations

from contextlib import contextmanager
import math
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import claim_ledger

KIB = 1024
MIB = KIB**2
# Avoid accidental wrap in OS buffer lengths and SQLite integer bindings.
ADDRESSABLE = min(sys.maxsize, (1 << 63) - 1)
SQLITE_PAGES = (1 << 32) - 2
SQLITE_PAGE_SIZE = 65536


def _read(path):
    try:
        with open(path, encoding="ascii", errors="replace") as stream:
            return stream.read(65536)
    except (OSError, ValueError):
        return ""


def _remaining(group):
    current = _read(group / "memory.current").strip()
    if current.isdecimal():
        for field in ("memory.high", "memory.max"):
            value = _read(group / field).strip()
            if value.isdecimal():
                yield max(0, int(value) - int(current))


def _ancestors(root, parts):
    for part in parts:
        root /= part
        yield root


def _legacy_groups(controller, member):
    """Follow the actual v1 mount, including combined controllers and subtree mounts."""
    from . import recovery

    try:
        for mounted, fields, tail in recovery.linux_mount_rows():
            if tail[0] != "cgroup" or controller not in tail[2].split(","):
                continue
            subtree = PurePosixPath(recovery._mount_escape(fields[3]))
            try:
                relative = member.relative_to(subtree)
            except ValueError:
                continue
            root = PurePosixPath(mounted)
            yield root
            yield from _ancestors(root, relative.parts)
    except (OSError, ValueError):
        # Unavailable mount information must not suppress other headroom probes.
        return


def _linux_groups(controller):
    # Probe the unified namespace root even without readable membership data.
    root = PurePosixPath("/sys/fs/cgroup")
    yield root, False
    for row in _read("/proc/self/cgroup").splitlines():
        parts = row.split(":", 2)
        if len(parts) != 3:
            continue
        hierarchy, names, raw = parts
        member = PurePosixPath(raw)
        if not member.is_absolute() or ".." in member.parts:
            continue
        if hierarchy == "0" and not names:
            for group in _ancestors(root, member.parts[1:]):
                yield group, False
        elif controller in names.split(","):
            for group in _legacy_groups(controller, member):
                yield group, True


def _legacy_remaining(group):
    import mmap

    limit = _read(group / "memory.limit_in_bytes").strip()
    used = _read(group / "memory.usage_in_bytes").strip()
    if limit.isdecimal() and used.isdecimal():
        # A page-rounded LONG_MAX is an unbounded controller, not observed RAM.
        ceiling = int(limit)
        if ceiling < ((1 << 63) - 1) // mmap.PAGESIZE * mmap.PAGESIZE:
            yield max(0, ceiling - int(used))


def _linux():
    for line in _read("/proc/meminfo").splitlines():
        if line.startswith("MemAvailable:"):
            yield int(line.split()[1]) * KIB
            break
    for group, legacy in _linux_groups("memory"):
        yield from (_legacy_remaining(group) if legacy else _remaining(group))


def _address_room():
    """Only allocations in this process consume its address-space allowance."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import resource

        limit = resource.getrlimit(resource.RLIMIT_AS)[0]
        if 0 <= limit < ADDRESSABLE:
            statm = _read("/proc/self/statm").split()
            if statm:
                return max(0, limit - int(statm[0]) * os.sysconf("SC_PAGE_SIZE"))
    except (ImportError, OSError, AttributeError, ValueError, OverflowError):
        pass
    return None


def _effective_room(shared):
    local = _address_room()
    if local is None:
        return shared
    return local if shared is None else min(local, shared)


def _windows():
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("load", ctypes.c_uint32),
            ("physical", ctypes.c_uint64),
            ("available", ctypes.c_uint64),
            ("commit", ctypes.c_uint64),
            ("uncommitted", ctypes.c_uint64),
            ("virtual", ctypes.c_uint64),
            ("addressable", ctypes.c_uint64),
            ("reserved", ctypes.c_uint64),
        ]

    status = Status()
    status.length = ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        yield from (status.available, status.uncommitted, status.addressable)


def _mac():
    # The Mach port acquired for the sample belongs to this process.
    import ctypes as c

    system = c.CDLL("/usr/lib/libSystem.B.dylib")
    task = c.c_uint.in_dll(system, "mach_task_self_").value
    host = system.mach_host_self()
    try:
        words = (c.c_uint * 64)()
        count = c.c_uint(len(words))
        # HOST_VM_INFO returns 32-bit page counts. Exclude speculative
        # reclamation of compressed or purgeable memory from this estimate.
        if system.host_statistics(host, 2, words, c.byref(count)) == 0 and count.value >= 3:
            yield (words[0] + words[2]) * os.sysconf("SC_PAGE_SIZE")
    finally:
        system.mach_port_deallocate(task, host)


def headroom(*, include_process=True):
    """Observe host and container limits, optionally including this process."""
    readings = []
    try:
        if sys.platform.startswith("linux"):
            readings.extend(_linux())
        elif sys.platform == "win32":
            readings.extend(_windows())
        elif sys.platform == "darwin":
            readings.extend(_mac())
        if not readings and hasattr(os, "sysconf"):
            pages = os.sysconf("SC_AVPHYS_PAGES")
            if pages >= 0:
                readings.append(pages * os.sysconf("SC_PAGE_SIZE"))
    except (ImportError, OSError, AttributeError, ValueError, IndexError, OverflowError):
        pass
    shared = min([ADDRESSABLE] + readings) if readings else None
    return _effective_room(shared) if include_process else shared


def release_unused_memory():
    """Let a supporting allocator return free pages after a RAM project closes."""
    if sys.platform != "linux":
        return
    try:
        import ctypes

        # Resolve in this process only. Other C libraries and restricted
        # runtimes can lack the hint. Allocated pages remain owned by callers.
        trim = ctypes.CDLL(None)["malloc_trim"]
        trim.argtypes = [ctypes.c_size_t]
        trim.restype = ctypes.c_int
        trim(0)
    except Exception:
        # An optional allocator hint must never mask the operation's outcome.
        pass


@dataclass(frozen=True)
class MemoryLimit:
    """Maximum outstanding claims in this process and across cooperating processes."""

    local: int
    shared: int

    def remaining(self, local, peers):
        return max(0, min(self.local - local, self.shared - local - peers))


class Capacity:
    """Promises against observed free space, grouped by pool.

    Only the check and adjustment run under the lock. Never call a progress
    observer, probe the host or perform the actual allocation while holding it.
    """

    def __init__(self, kind=None):
        self.kind = kind
        self._reset()
        if kind and hasattr(os, "register_at_fork"):
            os.register_at_fork(after_in_child=self._reset)

    def _reset(self):
        self._lock = threading.Lock()
        self._totals = {}

    def _key(self, pool):
        if self.kind and claim_ledger.host is not None:
            return claim_ledger.identity(self.kind, pool)
        return None

    def pending(self, pool):
        return sum(self.usage(pool))

    def usage(self, pool):
        with self._lock:
            key = self._key(pool)
            peers = claim_ledger.host.peers(key) if key is not None else 0
            return self._totals.get(pool, 0), peers

    @contextmanager
    def claim(self, pool):
        ticket = _Claim(self, pool)
        try:
            yield ticket
        finally:
            ticket.close()


class _Claim:
    """One operation's remaining demand. A refused resize leaves it intact."""

    def __init__(self, capacity, pool):
        self.capacity = capacity
        self.pool = pool
        self.key = capacity._key(pool)
        self.owner = os.getpid()
        self.amount = 0

    def close(self):
        with self.capacity._lock:
            if self.amount is not None and self.owner == os.getpid():
                self._replace(0, None)
                self.amount = None

    def resize(self, amount, available):
        if type(amount) is not int or amount < 0:
            raise ValueError("Expected nonnegative byte count")
        with self.capacity._lock:
            if self.amount is None or self.owner != os.getpid():
                raise RuntimeError("Capacity claim is closed")
            return self._replace(amount, available)

    def _replace(self, amount, available):
        totals = self.capacity._totals
        total = totals.get(self.pool, 0) - self.amount + amount
        # Filesystem claims have one shared ceiling. A private virtual
        # address limit must never be charged for a sibling's allocations.
        if isinstance(available, MemoryLimit):
            if total > available.local:
                return False
            available = available.shared
        if available is not None and total > available:
            return False
        if self.key is not None and not claim_ledger.host.replace(self.key, total, available):
            # An unavailable peer gate may delay publishing a decrease.
            # Always retire our local share and let the next update reconcile.
            if available is not None or amount > self.amount:
                return False
        if total:
            totals[self.pool] = total
        else:
            totals.pop(self.pool, None)
        self.amount = amount
        return True


image_claims = Capacity("image")


@dataclass(frozen=True)
class Window:
    available: int | None
    shared_available: int | None = None

    @property
    def working(self):
        # Leave half of newly observed room for the host, concurrent work,
        # transient objects and estimation error. Never allocate the allowance.
        return self.available // 2 if self.available is not None else 16 * MIB

    @property
    def database(self):
        return max(MIB, self.working // 2)

    @property
    def report_rows(self):
        # The 1,000-job control peaked at 4.7 KiB/row including encoding.
        # Reserve 8 KiB/row for planning a page, not as a record-size limit.
        return min(ADDRESSABLE, self.database) // (8 * KIB)

    @property
    def queue(self):
        return max(KIB, self.working // 8)

    @property
    def cache(self):
        # Grow sublinearly. A larger machine should not make a short scan
        # retain a fixed fraction of all free memory for each path cache.
        return min(self.working // 16, math.isqrt(self.working * 16384))

    def memory_limit(self, *, explicit=False):
        # Retain the ordinary half-room margin. Explicit RAM-only saves
        # already use the full observation and allow unknown headroom.
        local = self.available if explicit else self.working
        if local is None:
            return None
        shared = self.shared_available
        if shared is None:
            shared = local
        elif not explicit:
            shared //= 2
        return MemoryLimit(min(ADDRESSABLE, local), min(ADDRESSABLE, shared))

    @property
    def image(self):
        return self.image_limit(*image_claims.usage("ram"))

    def image_limit(self, local, peers):
        # Serialization and the returned Python bytes may coexist.
        if self.available is None:
            return 0
        return self.memory_limit().remaining(local, peers) // 2


_last = None
_sampled = 0.0


def window(*, fresh=False):
    """Share short-lived observations across the caches of one operation."""
    global _last, _sampled
    now = time.monotonic()
    if fresh or _last is None or not 0 <= now - _sampled < 0.25:
        shared = headroom(include_process=False)
        _last = Window(
            _effective_room(shared), shared if sys.platform.startswith("linux") else None
        )
        _sampled = now
    return _last


def configure_cache(db, previous=None):
    """Size an on-demand SQLite page cache. Never reserve the allowance."""
    kib = max(1, min((1 << 31) - 1, window().cache // KIB))
    # Avoid repeated page eviction as free memory jitters around a boundary.
    if previous is not None and previous < 2 * kib and kib < 2 * previous:
        return previous
    db.execute("PRAGMA cache_size=-" + str(kib))
    return kib


def observed_window():
    """Reuse the latest sample in passive code that must not probe the host."""
    return _last if _last is not None else Window(None)


def fits_database(value):
    # Actual page size and minimum schema footprint are checked on open.
    return type(value) is int and 512 <= value <= ADDRESSABLE


def fits_queue(value):
    return type(value) is int and 1 <= value <= ADDRESSABLE


def _cpu_count():
    try:
        count = getattr(os, "process_cpu_count", os.cpu_count)() or 1
        if hasattr(os, "sched_getaffinity"):
            count = min(count, len(os.sched_getaffinity(0)))
        if sys.platform.startswith("linux"):
            for group, legacy in _linux_groups("cpu"):
                if legacy:
                    quota = _read(group / "cpu.cfs_quota_us").strip()
                    period = _read(group / "cpu.cfs_period_us").strip()
                else:
                    fields = _read(group / "cpu.max").split()
                    if len(fields) != 2:
                        continue
                    quota, period = fields
                if quota.isdecimal() and period.isdecimal() and int(period) > 0:
                    count = min(count, int(quota) // int(period))
        return max(1, count)
    except (OSError, ValueError):
        return 1


def zstd_threads(length, level):
    """Use the synchronous encoder when the stream cannot justify workers."""
    if level > 19 or not length:
        return 1
    # Heuristics for streaming input, buffers and worker contexts. Actual
    # use depends on the installed encoder. Never preallocate this amount.
    jobs = length // (16 * MIB)
    if jobs < 2:
        return 1
    room = window(fresh=True)
    per_worker = (128 + 16 * level) * MIB
    return max(1, min(_cpu_count(), jobs, room.working // per_worker))


def transfer_bytes():
    # Leave room for overlapping input, decoder, output and hashing buffers.
    return max(8192, window().cache // 4)


def report():
    import sqlite3

    budget = window(fresh=True)
    local, peers = image_claims.usage("ram")
    ledger = claim_ledger.host
    serialize = callable(getattr(sqlite3.Connection, "serialize", None))
    return {
        "headroom_bytes": budget.available,
        "shared_headroom_bytes": budget.shared_available,
        "available_cpus": _cpu_count(),
        "database_allowance_bytes": budget.database,
        "report_page_rows": budget.report_rows,
        "private_queue_bytes": budget.queue,
        "cache_hint_bytes": budget.cache,
        "transfer_hint_bytes": max(8192, budget.cache // 4),
        "pending_image_bytes": local + peers,
        "local_pending_image_bytes": local,
        "claim_coordination": {
            "scope": "same-user Linux shared memory, when available" if ledger else "process",
            "last_error": ledger.error if ledger else None,
        },
        "automatic_image_bytes": budget.image_limit(local, peers) if serialize else 0,
        "can_serialize": serialize,
        "can_reopen_private": callable(getattr(sqlite3.Connection, "deserialize", None)),
        "basis": "Live headroom"
        if budget.available is not None
        else "Unknown headroom, conservative fallback",
        "scope": "Lazy estimates. SQLite page limits, temporary copies and other processes affect actual capacity.",
    }
