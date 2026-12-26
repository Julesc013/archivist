#!/usr/bin/env python3
"""Explicit Linux st adapter; no erase, format, density or encryption changes.

Standard library only. Native tape movement and writing are opt-in operations.
Reads can move tape and MTIOCGET consumes the driver's recovered-error counter.
This module's presence is not physical hardware qualification.
"""

from __future__ import annotations
import sys

# Standalone inspection must not create dependency bytecode before consent.
# ruff: noqa: E402
sys.dont_write_bytecode = True

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import tarfile
from pathlib import Path

RECORD_BYTES = 1024 * 1024
MAX_TAPE_FILE_BYTES = 256 * 1024**4
MAX_GROUPS = 99_999
MAX_CAPTURE_BYTES = (MAX_GROUPS + 2) * MAX_TAPE_FILE_BYTES
SG_IO = 0x2285
MTWEOF, MTREW, MTEOM, MTLOCK, MTUNLOCK = 5, 6, 12, 28, 29
# The sysfs options mask uses the public Linux MT_ST_* bits.
UNSAFE_OPTIONS = 0x2 | 0x1000 | 0x2000 | 0x8000
GMT_EOF, GMT_BOT, GMT_EOT = 0x80000000, 0x40000000, 0x20000000
GMT_EOD, GMT_WR_PROT, GMT_ONLINE, GMT_DR_OPEN = 0x08000000, 0x04000000, 0x01000000, 0x00040000


class NativeTapeError(Exception):
    def __init__(self, message, **detail):
        super().__init__(message)
        self.detail = detail


def check(ok, message, **detail):
    if not ok:
        raise NativeTapeError(message, **detail)


class MTGet(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_long)
        for name in ("mt_type", "mt_resid", "mt_dsreg", "mt_gstat", "mt_erreg")
    ] + [("mt_fileno", ctypes.c_int), ("mt_blkno", ctypes.c_int)]


class SGHeader(ctypes.Structure):
    _fields_ = [
        ("interface_id", ctypes.c_int),
        ("dxfer_direction", ctypes.c_int),
        ("cmd_len", ctypes.c_ubyte),
        ("mx_sb_len", ctypes.c_ubyte),
        ("iovec_count", ctypes.c_ushort),
        ("dxfer_len", ctypes.c_uint),
        ("dxferp", ctypes.c_void_p),
        ("cmdp", ctypes.c_void_p),
        ("sbp", ctypes.c_void_p),
        ("timeout", ctypes.c_uint),
        ("flags", ctypes.c_uint),
        ("pack_id", ctypes.c_int),
        ("usr_ptr", ctypes.c_void_p),
        ("status", ctypes.c_ubyte),
        ("masked_status", ctypes.c_ubyte),
        ("msg_status", ctypes.c_ubyte),
        ("sb_len_wr", ctypes.c_ubyte),
        ("host_status", ctypes.c_ushort),
        ("driver_status", ctypes.c_ushort),
        ("resid", ctypes.c_int),
        ("duration", ctypes.c_uint),
        ("info", ctypes.c_uint),
    ]


MTIOCTOP = 0x40000000 | (struct.calcsize("@hi") << 16) | (ord("m") << 8) | 1
MTIOCGET = 0x80000000 | (ctypes.sizeof(MTGet) << 16) | (ord("m") << 8) | 2


def abi_supported():
    if not sys.platform.startswith("linux"):
        return False
    try:
        machine = os.uname().machine.lower()
    except (AttributeError, OSError):
        return False
    return (
        machine in ("x86_64", "amd64", "aarch64", "arm64")
        and ctypes.sizeof(ctypes.c_long) == 8
        and sys.byteorder == "little"
    )


def capabilities():
    return {
        "adapter": "linux-st",
        "available_on_host": abi_supported(),
        "experimental": True,
        "record_bytes": RECORD_BYTES,
        "native_hardware_qualified": False,
        "automatic_device_discovery": False,
        "erase": False,
        "format": False,
        "append": False,
        "hardware_encryption_changes": False,
        "source": "https://docs.kernel.org/scsi/st.html",
    }


def _text(data, label):
    try:
        value = data.decode("ascii").strip(" \0")
    except UnicodeError as exc:
        raise NativeTapeError("Non-ASCII " + label) from exc
    check(
        0 < len(value) <= 128 and all(32 <= ord(c) < 127 for c in value),
        "Missing or invalid " + label,
    )
    return value


def attribute_cdb(first=0x400, service_action=0, length=4096):
    check(
        type(first) is int
        and 0 <= first <= 65535
        and service_action in (0, 2, 3)
        and 4 <= length <= 4096,
        "Invalid bounded READ ATTRIBUTE request",
    )
    cdb = bytearray(16)
    cdb[0], cdb[1] = 0x8C, service_action
    cdb[8:10], cdb[10:14] = first.to_bytes(2, "big"), length.to_bytes(4, "big")
    return bytes(cdb)


def attributes(data):
    check(len(data) >= 4, "Truncated MAM attribute header")
    end = min(len(data), 4 + int.from_bytes(data[:4], "big"))
    offset, result = 4, {}
    while offset + 5 <= end:
        ident = int.from_bytes(data[offset : offset + 2], "big")
        kind = data[offset + 2] & 3
        length = int.from_bytes(data[offset + 3 : offset + 5], "big")
        offset += 5
        if offset + length > end:
            break  # bounded allocation may truncate a later unrequested attribute
        check(ident not in result, "Duplicate MAM attribute")
        result[ident] = {"kind": kind, "value": data[offset : offset + length]}
        offset += length
    return result


def _identity_fields(observation):
    return {
        "node": observation["node"],
        "drive": observation["drive"],
        "medium": observation["medium"],
        "partitions": observation["partitions"],
        "block_limits": observation["block_limits"],
        "configuration": {
            "block_bytes": observation["status"]["block_bytes"],
            "density": observation["status"]["density"],
            "driver_options": observation.get("driver_options"),
            "driver_defaults": observation.get("driver_defaults"),
            "encryption_mode": observation.get("encryption", {}).get("encryption_mode"),
        },
    }


def readiness(observation, *, writing=False, require_bot=False, require_position=True):
    reasons = []
    status = observation["status"]
    if not status["online"] or status["door_open"]:
        reasons.append("Drive is not online with a loaded medium")
    if observation["position_lost_in_reset"] != "0":
        reasons.append("Reset/position-loss state is unknown or active")
    if status["block_bytes"] != 0:
        reasons.append(
            "Select variable-block mode outside Archivist; automatic mode changes are disabled"
        )
    limits = observation["block_limits"]
    if limits["maximum"] not in (0,) and limits["maximum"] < RECORD_BYTES:
        reasons.append("Drive cannot accept/read the required 1 MiB records")
    if limits["minimum"] > 512 or 512 % limits["granularity"]:
        reasons.append(
            "Record-size granularity is incompatible with the 512-byte transport framing"
        )
    if observation["partitions"] != {"first": 0, "count": 1}:
        reasons.append(
            "Only an observed single-partition medium is supported; do not use LTFS-formatted media"
        )
    if require_bot and not (status["bot"] and status["file"] == 0 and status["block"] == 0):
        reasons.append("A freshly observed beginning-of-tape position is required")
    if require_position and (status["file"] < 0 or status["block"] < 0):
        reasons.append("Native tape position is unknown")
    if status.get("partition") != 0:
        reasons.append("The active tape partition must be observed as zero")
    try:
        options = int(observation.get("driver_options", "unknown"), 0)
    except (TypeError, ValueError):
        options = -1
    if options < 0 or options & UNSAFE_OPTIONS:
        reasons.append(
            "Known synchronous BSD driver modes are required; asynchronous writes, "
            "SysV close movement and immediate rewind/filemarks are unsupported"
        )
    defaults = observation.get("driver_defaults", {})
    if defaults.get("defined") != 1:
        reasons.append("The selected Linux tape mode must be observed defined")
    if writing:
        if defaults.get("block_bytes") not in (-1, 0):
            reasons.append("A write-time default could change variable-block mode")
        if defaults.get("density") not in (-1, status["density"]):
            reasons.append("A write-time default could change the observed recording density")
        if defaults.get("compression") != -1:
            reasons.append("Automatic write-time compression changes must be disabled externally")
        if status["write_protected"]:
            reasons.append("Medium is write protected")
        if observation["medium"]["type"] != 0:
            reasons.append("Only observed ordinary rewritable data media are writable")
        if observation.get("encryption", {}).get("encryption_mode") != 0:
            reasons.append(
                "Hardware encryption must be observed disabled; this adapter does not manage keys"
            )
    return reasons


class LinuxTape:
    """One non-rewinding mode-0 st attachment, held for one explicit session."""

    def __init__(self, device, *, writing=False, controls=False, check_cancel=None):
        check(
            type(writing) is bool and type(controls) is bool,
            "Tape write and control authority must be explicit boolean choices",
        )
        check(
            abi_supported(),
            "Native tape ABI is unavailable on this host; Linux little-endian x86_64/aarch64 is required",
        )
        import fcntl

        self.fcntl = fcntl
        self.check_cancel = check_cancel
        self.path = Path(device)
        check(
            self.path.is_absolute() and re.fullmatch(r"/dev/nst[0-9]+", str(self.path)),
            "Select an explicit non-rewinding mode-0 /dev/nstN device",
        )
        node = self.path.lstat()
        check(
            stat.S_ISCHR(node.st_mode)
            and os.major(node.st_rdev) == 9
            and os.minor(node.st_rdev) & 128,
            "Selected node is not a Linux non-rewinding st character device",
        )
        self.sysfs = Path("/sys/class/scsi_tape") / self.path.name
        check(
            (self.sysfs / "dev").read_text(encoding="ascii").strip()
            == "%d:%d" % (os.major(node.st_rdev), os.minor(node.st_rdev)),
            "Device node and st sysfs attachment differ",
        )
        # Linux st permits read/movement/session controls on O_RDONLY. Its
        # st_open marks this descriptor write-protected, and st_write and
        # filemark ioctls refuse writes. CAP_SYS_RAWIO is still required for
        # this adapter's bounded SG_IO observations/reservations; it is not a
        # sandbox against arbitrary privileged passthrough commands.
        flags = (
            (os.O_RDWR if writing else os.O_RDONLY) | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
        )
        self.fd = os.open(str(self.path), flags)
        self.writing, self.reserved, self.locked = writing, False, False
        self.controls = writing or controls
        self.uncertain, self.active, self.position = False, False, 0
        self.bound = None
        try:
            actual = os.fstat(self.fd)
            check(
                actual.st_rdev == node.st_rdev and actual.st_ino == node.st_ino,
                "Tape node changed during open",
            )
            self.node = {
                "path": str(self.path),
                "major": os.major(actual.st_rdev),
                "minor": os.minor(actual.st_rdev),
                "inode": actual.st_ino,
            }
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(self.fd)
            raise

    def _command(self, cdb, length=0):
        # Only fixed-purpose inquiry/read and session-reservation commands exist.
        check(
            isinstance(cdb, (bytes, bytearray)) and 6 <= len(cdb) <= 16,
            "Invalid bounded SCSI command",
        )
        check(
            cdb[0] in (0x12, 0x05, 0x8C, 0xA2, 0x16, 0x17, 0x34),
            "SCSI opcode is outside the adapter allowlist",
        )
        check(6 <= len(cdb) <= 16 and 0 <= length <= 4096, "Unbounded SCSI command")
        if cdb[0] in (0x16, 0x17):
            check(
                self.controls and self.bound is not None and length == 0,
                "Tape reservation requires an explicitly controlled, identity-bound session",
            )
        if self.check_cancel and cdb[0] not in (0x17,):
            self.check_cancel()
        command = ctypes.create_string_buffer(cdb, len(cdb))
        data = ctypes.create_string_buffer(max(1, length))
        sense = ctypes.create_string_buffer(96)
        header = SGHeader()
        header.interface_id, header.dxfer_direction = ord("S"), -3 if length else -1
        header.cmd_len, header.mx_sb_len, header.dxfer_len = len(cdb), 96, length
        header.dxferp, header.cmdp, header.sbp = (
            ctypes.addressof(data),
            ctypes.addressof(command),
            ctypes.addressof(sense),
        )
        header.timeout = 15000
        raw = bytearray(bytes(header))
        self.fcntl.ioctl(self.fd, SG_IO, raw, True)
        response = SGHeader.from_buffer_copy(raw)
        check(
            not (
                response.status
                or response.host_status
                or response.driver_status
                or response.info & 1
            ),
            "SCSI observation/session command failed",
            opcode=hex(cdb[0]),
            status=response.status,
            host_status=response.host_status,
            driver_status=response.driver_status,
            sense=bytes(sense)[: min(response.sb_len_wr, 96)].hex(),
        )
        check(0 <= response.resid <= length, "Invalid SCSI residual count")
        return bytes(data)[: length - response.resid]

    def status(self):
        node = self.path.lstat()
        check(
            stat.S_ISCHR(node.st_mode)
            and node.st_ino == self.node["inode"]
            and os.major(node.st_rdev) == self.node["major"]
            and os.minor(node.st_rdev) == self.node["minor"],
            "Tape attachment changed during the session",
        )
        raw = bytearray(ctypes.sizeof(MTGet))
        self.fcntl.ioctl(self.fd, MTIOCGET, raw, True)
        value = MTGet.from_buffer_copy(raw)
        flags = value.mt_gstat
        return {
            "file": value.mt_fileno,
            "block": value.mt_blkno,
            "partition": value.mt_resid,
            "block_bytes": value.mt_dsreg & 0xFFFFFF,
            "density": (value.mt_dsreg >> 24) & 255,
            "online": bool(flags & GMT_ONLINE),
            "door_open": bool(flags & GMT_DR_OPEN),
            "bot": bool(flags & GMT_BOT),
            "eof": bool(flags & GMT_EOF),
            "eod": bool(flags & GMT_EOD),
            "eot": bool(flags & GMT_EOT),
            "write_protected": bool(flags & GMT_WR_PROT),
            "recovered_errors_since_query": value.mt_erreg & 0xFFFF,
        }

    def observe(self):
        standard = self._command(bytes([0x12, 0, 0, 0, 96, 0]), 96)
        check(
            len(standard) >= 36 and standard[0] & 0x1F == 1,
            "SCSI peripheral is not a sequential-access tape device",
        )
        serial = self._command(bytes([0x12, 1, 0x80, 0, 255, 0]), 255)
        check(
            len(serial) >= 4
            and serial[1] == 0x80
            and 4 + int.from_bytes(serial[2:4], "big") <= len(serial),
            "Invalid drive serial page",
        )
        mam = attributes(self._command(attribute_cdb(), 4096))
        check(
            0x400 in mam and 0x401 in mam and 0x408 in mam,
            "Medium manufacturer/serial/type attributes are required",
        )
        check(
            mam[0x400]["kind"] == 1
            and mam[0x401]["kind"] == 1
            and mam[0x408]["kind"] == 0
            and len(mam[0x408]["value"]) == 1,
            "Invalid medium identity attribute types",
        )
        partitions = self._command(attribute_cdb(0, 3, 16), 16)
        check(
            len(partitions) >= 4 and int.from_bytes(partitions[:2], "big") == 2,
            "Partition inventory is unavailable",
        )
        limits = self._command(bytes([0x05, 0, 0, 0, 0, 0]), 6)
        check(len(limits) == 6, "Missing READ BLOCK LIMITS response")
        try:
            cdb = bytearray(12)
            cdb[0], cdb[1], cdb[3] = 0xA2, 0x20, 0x20
            cdb[6:10] = (4096).to_bytes(4, "big")
            encrypted = self._command(bytes(cdb), 4096)
            check(
                len(encrypted) >= 13 and encrypted[:2] == b"\0\x20",
                "Invalid encryption status page",
            )
            encryption = {
                "encryption_mode": encrypted[5],
                "decryption_mode": encrypted[6],
                "source": "SPIN 20h/0020h; modes only, no key material",
            }
        except (NativeTapeError, OSError) as exc:
            encryption = {"encryption_mode": None, "error": str(exc)}
        try:
            reset = (self.sysfs / "position_lost_in_reset").read_text(encoding="ascii").strip()
        except OSError:
            reset = "unknown"
        try:
            options = (self.sysfs / "options").read_text(encoding="ascii").strip()
        except OSError:
            options = "unknown"
        defaults = {}
        for key, filename in (
            ("defined", "defined"),
            ("block_bytes", "default_blksize"),
            ("density", "default_density"),
            ("compression", "default_compression"),
        ):
            try:
                defaults[key] = int((self.sysfs / filename).read_text(encoding="ascii").strip(), 0)
            except (OSError, ValueError):
                defaults[key] = None
        observed = {
            "adapter": "linux-st",
            "node": dict(self.node),
            "status": self.status(),
            "drive": {
                "vendor": _text(standard[8:16], "drive vendor"),
                "model": _text(standard[16:32], "drive model"),
                "firmware": _text(standard[32:36], "drive firmware"),
                "serial": _text(serial[4 : 4 + int.from_bytes(serial[2:4], "big")], "drive serial"),
            },
            "medium": {
                "manufacturer": _text(mam[0x400]["value"], "medium manufacturer"),
                "serial": _text(mam[0x401]["value"], "medium serial"),
                "type": mam[0x408]["value"][0],
            },
            "partitions": {"first": partitions[2], "count": partitions[3]},
            "block_limits": {
                "minimum": int.from_bytes(limits[4:6], "big"),
                "maximum": int.from_bytes(limits[1:4], "big"),
                "granularity": 2 ** (limits[0] & 31),
            },
            "encryption": encryption,
            "position_lost_in_reset": reset,
            "driver_options": options,
            "driver_defaults": defaults,
            "hardware_compression": "unchanged; capacity credit is always 1.0",
            "physical_tape_qualified": False,
            "query_effects": "INQUIRY/MAM/partition/block-limit/encryption-status queries; MTIOCGET consumes recovered-error counter; no TapeAlert query",
        }
        observed["read_blockers"] = readiness(observed)
        observed["write_blockers"] = readiness(observed, writing=True, require_bot=True)
        return observed

    def bind(
        self, expected_drive_serial, expected_medium_serial, *, writing=False, require_bot=True
    ):
        observed = self.observe()
        check(observed["drive"]["serial"] == expected_drive_serial, "Wrong drive serial")
        check(observed["medium"]["serial"] == expected_medium_serial, "Wrong loaded medium serial")
        reasons = readiness(observed, writing=writing, require_bot=require_bot)
        check(not reasons, "Native tape is not ready for this operation", reasons=reasons)
        self.bound = _identity_fields(observed)
        self.position = observed["status"]["file"]
        return observed

    def acquire(self):
        check(self.controls, "Tape ownership requires explicit control or write authority")
        check(self.bound is not None, "Bind observed identities before acquiring device ownership")
        self._command(bytes([0x16, 0, 0, 0, 0, 0]))  # RESERVE(6), never preempt another owner
        self.reserved = True
        self._motion(MTLOCK)
        self.locked = True
        self.recheck()

    def _motion(self, operation):
        check(
            operation in (MTWEOF, MTREW, MTEOM, MTLOCK, MTUNLOCK),
            "Tape operation is outside the allowlist",
        )
        if operation in (MTWEOF, MTREW, MTEOM):
            check(
                not self.uncertain,
                "Uncertain tape position; no automatic mark/rewind/rewrite is allowed",
            )
        check(
            self.controls and self.bound is not None and self.reserved,
            "Tape movement requires an explicitly controlled, identity-bound owned session",
        )
        if operation == MTWEOF:
            check(
                self.writing and self.active,
                "Tape filemarks require explicit active write authority",
            )
        self.fcntl.ioctl(self.fd, MTIOCTOP, struct.pack("@hi", operation, 1))

    def recheck(self):
        check(not self.uncertain, "Tape session is uncertain")
        observed = self.observe()
        check(
            self.bound == _identity_fields(observed),
            "Drive or loaded medium changed during the session",
        )
        check(
            not readiness(observed, writing=self.writing),
            "Tape configuration/readiness changed during the session",
        )
        return observed

    def rewind(self):
        check(
            self.reserved and not self.active, "Rewind requires owned session with no active write"
        )
        self.recheck()
        self._motion(MTREW)
        status = self.status()
        check(
            status["bot"] and status["file"] == 0 and status["block"] == 0,
            "Rewind did not establish BOT",
        )
        self.position = 0

    def logical_position(self):
        # READ POSITION long form reports logical objects, including filemarks.
        # Unlike MTIOCGET's cached file/block counters, it stays authoritative
        # after spacing to EOD. EOP is physical early warning, not logical EOD.
        data = self._command(bytes([0x34, 0x06, 0, 0, 0, 0, 0, 0, 0, 0]), 32)
        check(len(data) == 32, "Truncated READ POSITION long-form response")
        return {
            "bop": bool(data[0] & 0x80),
            "eop": bool(data[0] & 0x40),
            "file_unknown": bool(data[0] & 0x08),
            "object_unknown": bool(data[0] & 0x04),
            "partition": int.from_bytes(data[4:8], "big"),
            "object": int.from_bytes(data[8:16], "big"),
            "file": int.from_bytes(data[16:24], "big"),
        }

    def prove_blank(self):
        check(
            self.writing
            and self.bound is not None
            and self.reserved
            and not self.active
            and not self.uncertain,
            "Blank-medium proof requires explicit owned write intent",
        )
        observed = self.recheck()
        check(
            not readiness(observed, writing=True, require_bot=True),
            "Blank proof must start at known BOT",
        )
        try:
            # st returns EIO/unknown block for a normal blank-check read at BOT.
            # An error or zero-length read is therefore never proof of emptiness.
            # MTEOM performs only positioning; require exact zero objects at the
            # established logical EOD, then restore BOT through the st driver.
            self._motion(MTEOM)
            at_end = self.observe()
            check(
                self.bound == _identity_fields(at_end)
                and not readiness(at_end, writing=True, require_position=False)
                and at_end["status"]["eod"],
                "Empty-medium proof lost identity, readiness or logical EOD",
            )
            position = self.logical_position()
            check(
                position["bop"]
                and not position["object_unknown"]
                and not position["file_unknown"]
                and position["partition"] == 0
                and position["object"] == 0
                and position["file"] == 0,
                "Medium is not proven empty at logical EOD; existing objects are never overwritten",
                logical_position=position,
            )
            self._motion(MTREW)
            after = self.recheck()
            check(
                not readiness(after, writing=True, require_bot=True),
                "Empty-medium proof did not restore known BOT",
            )
            self.position = 0
        except BaseException:
            self.uncertain = True
            raise
        return {
            "state": "EMPTY_AT_BOT",
            "method": "Owned MTEOM, exact zero logical objects/filemarks in partition zero, verified MTREW to BOT",
            "logical_eod_position": position,
        }

    def begin_file(self):
        check(
            self.writing
            and self.bound is not None
            and self.reserved
            and not self.active
            and not self.uncertain,
            "Native write session is not ready",
        )
        observed = self.recheck()
        check(
            observed["status"]["file"] == self.position and observed["status"]["block"] == 0,
            "Unexpected tape-file position",
        )
        self.active = True

    def write_record(self, data):
        check(
            self.writing
            and self.bound is not None
            and self.reserved
            and self.active
            and not self.uncertain
            and 0 < len(data) <= RECORD_BYTES
            and len(data) % 512 == 0,
            "Invalid tape record or uncertain session",
        )
        try:
            written = os.write(self.fd, data)
            if written != len(data):
                self.uncertain = True
            return written
        except BaseException:
            self.uncertain = True
            raise

    def filemark(self, length, sha):
        check(
            self.writing
            and self.bound is not None
            and self.reserved
            and self.active
            and not self.uncertain,
            "Filemark requires an explicitly authorized active tape write",
        )
        try:
            self._motion(MTWEOF)
            status = self.status()
            check(
                status["file"] == self.position + 1 and status["block"] == 0,
                "Filemark did not establish the expected tape-file boundary",
            )
            self.recheck()
        except BaseException:
            self.uncertain = True
            raise
        self.active = False
        mark = {"position": self.position, "bytes": length, "sha256": sha}
        self.position += 1
        return mark

    def read_record(self):
        check(
            self.reserved and not self.active and not self.uncertain,
            "Native read needs owned, known position",
        )
        try:
            return os.read(self.fd, RECORD_BYTES)
        except BaseException:
            self.uncertain = True
            raise

    def close(self):
        """Release ownership without issuing positioning/repair commands.

        Linux st may itself flush/write a filemark on close after a write. Such
        a close is not promoted to a verified boundary after any failure.
        """
        errors = []
        if self.locked:
            try:
                self._motion(MTUNLOCK)
            except BaseException as exc:
                errors.append(str(exc))
        if self.reserved:
            try:
                self._command(bytes([0x17, 0, 0, 0, 0, 0]))
            except BaseException as exc:
                errors.append(str(exc))
        try:
            os.close(self.fd)
        except BaseException as exc:
            errors.append(str(exc))
        if errors:
            raise NativeTapeError("Native tape session cleanup failed", errors=errors)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.close()
        except BaseException as cleanup:
            if exc is None:
                raise
            exc.native_cleanup_error = str(cleanup)
        return False


def inspect(device):
    with LinuxTape(device) as session:
        return session.observe()


def _canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def capture_space_required(max_bytes):
    check(
        type(max_bytes) is int and 10240 <= max_bytes <= MAX_CAPTURE_BYTES,
        "Choose a bounded positive capture byte budget",
    )
    # Valid tape files are 10240-byte TAR records. The bootstrap permits at
    # most 99999 groups plus bootstrap/terminal. Each mark is bounded below
    # 1 KiB; include control records and an explicit filesystem allowance.
    maximum_files = min(MAX_GROUPS + 2, max_bytes // 10240)
    return max_bytes + maximum_files * 1024 + 65536


def _output_review(path, required_bytes=None):
    target = Path(os.path.abspath(str(path)))
    for parent in [*reversed(target.parents), target]:
        try:
            value = parent.lstat()
        except FileNotFoundError:
            continue
        check(
            not stat.S_ISLNK(value.st_mode)
            and not (getattr(value, "st_file_attributes", 0) & 0x400),
            "Symlink or reparse point in native recovery output path",
        )
    check(not target.exists(), "Recovery image output must be a new directory")
    check(target.parent.is_dir(), "Recovery image parent must exist")
    parent = target.parent.stat()
    read_only = None
    if hasattr(os, "statvfs"):
        read_only = bool(os.statvfs(target.parent).f_flag & getattr(os, "ST_RDONLY", 1))
    check(read_only is not True, "Recovery image volume is read-only")
    if required_bytes is not None:
        check(
            shutil.disk_usage(target.parent).free >= required_bytes,
            "Capture data and bounded sidecars exceed observed destination free space",
        )
    return {
        "path": str(target),
        "role": "native-tape-capture",
        "anchor": str(target.parent),
        "identity": {
            "device": str(parent.st_dev),
            "inode": str(parent.st_ino),
            "platform": sys.platform,
        },
        "storage_identity": {"device": str(parent.st_dev)},
        "read_only": read_only,
        "scope": "This capture and its image files only; no permanent media unlock",
    }


def write_review(session, output, max_bytes, expected_volume=None):
    """Bind a new output and byte limit to the already observed tape identity."""
    required = capture_space_required(max_bytes)
    target = _output_review(output, required)
    check(isinstance(session.bound, dict), "Bind observed tape identities before capture review")
    value = {
        "format": "ArchivistNativeCaptureWriteApproval/1",
        "source_identity": session.bound,
        "expected_volume": expected_volume,
        "max_bytes": max_bytes,
        "required_bytes": required,
        "default_access": "read-only",
        "tape_data_write_requested": False,
        "write_targets": [target],
    }
    return {**value, "approval": hashlib.sha256(_canonical(value)).hexdigest()}


def _new_output(review):
    selected = review["write_targets"][0]
    check(
        _output_review(selected["path"], review["required_bytes"]) == selected,
        "Recovery image destination changed before creation; review and approve again",
    )
    target = Path(selected["path"])
    target.mkdir(mode=0o700)
    (target / "tape").mkdir(mode=0o700)
    return target


def _bootstrap(path):
    # The version-1 first member always has a short ASCII name and small size;
    # reject extension headers here rather than feeding untrusted PAX to an
    # unbounded tarfile extractor. Full framing is checked by READ_TAPE.py.
    with path.open("rb") as stream:
        header = stream.read(512)
        try:
            info = tarfile.TarInfo.frombuf(header, "ascii", "strict")
        except (tarfile.TarError, UnicodeError, ValueError) as exc:
            raise NativeTapeError("Invalid bootstrap header") from exc
        check(
            info.name == "VOLUME.json"
            and info.type in (tarfile.REGTYPE, tarfile.AREGTYPE)
            and 0 < info.size <= 16 * 1024 * 1024,
            "Invalid first bootstrap member",
        )
        data = stream.read(info.size)
        check(len(data) == info.size, "Truncated bootstrap record")

    def unique(pairs):
        value = {}
        for key, item in pairs:
            check(key not in value, "Duplicate bootstrap key")
            value[key] = item
        return value

    value = json.loads(data.decode("ascii"), object_pairs_hook=unique)
    check(
        isinstance(value, dict)
        and value.get("format") == "ArchivistTransportVolume/1"
        and value.get("required_features") in ([], ["portable-object-paths-v1"])
        and value.get("record_bytes") == RECORD_BYTES,
        "Unsupported transport bootstrap",
    )
    check(
        isinstance(value.get("volume_id"), str)
        and re.fullmatch(r"[0-9a-f]{32}", value["volume_id"]),
        "Invalid recorded volume identity",
    )
    groups = value.get("groups")
    check(
        isinstance(groups, list)
        and 1 <= len(groups) <= MAX_GROUPS
        and all(isinstance(item, str) and re.fullmatch(r"[0-9a-f]{64}", item) for item in groups)
        and len(groups) == len(set(groups)),
        "Invalid bootstrap group inventory",
    )
    return value


def capture(
    session, output, max_bytes, expected_volume=None, progress=None, *, write_approval=None
):
    """Preserve native file boundaries in a NEW image, including uncertain tails.

    No original application or workspace is needed. The independent transport
    reader checks the captured image after this bounded, non-mutating tape read.
    """
    check(write_approval is not None, "Capture output requires explicit write approval")
    review = write_review(session, output, max_bytes, expected_volume)
    check(
        write_approval == review["approval"],
        "Tape identity or capture output changed; review and approve again",
    )
    session.recheck()
    target = _new_output(review)
    volume, expected_files, total, position = None, None, 0, 0
    while expected_files is None or position < expected_files:
        session.recheck()
        filename = target / "tape" / ("%06d.tar" % position)
        length, sha = 0, hashlib.sha256()
        with filename.open("xb") as stream:
            while True:
                if progress:
                    progress("Capture native tape", total, max_bytes, str(filename))
                data = session.read_record()
                if not data:
                    break
                check(
                    total + len(data) <= max_bytes
                    and (position != 0 or length + len(data) <= 32 * 1024 * 1024),
                    "Capture exceeded its reviewed byte limit; retain the incomplete image",
                )
                check(
                    length + len(data) <= MAX_TAPE_FILE_BYTES,
                    "Captured tape file exceeds the reader limit; retain the incomplete image",
                )
                stream.write(data)
                total += len(data)
                length += len(data)
                sha.update(data)
            stream.flush()
            os.fsync(stream.fileno())
        if not length:
            return {
                "state": "INCOMPLETE",
                "image": str(target),
                "captured_bytes": total,
                "volume_id": volume,
                "reason": "End of data before the planned terminal file",
            }
        check(
            length >= 10240 and length % 10240 == 0,
            "Captured tape file is not a complete TAR record; retain the incomplete image",
        )
        if position == 0:
            bootstrap = _bootstrap(filename)
            volume, expected_files = bootstrap["volume_id"], len(bootstrap["groups"]) + 2
            check(
                expected_files * 10240 <= max_bytes,
                "Recorded tape-file inventory exceeds the reviewed capture byte budget",
            )
            check(
                expected_volume is None or volume == expected_volume,
                "Wrong recorded volume identity",
            )
            with (target / "DEVICE.json").open("xb") as marker:
                marker.write(
                    _canonical(
                        {
                            "format": "ArchivistTapeImage/1",
                            "volume_id": volume,
                            "origin": "linux-st-capture",
                            "medium": session.bound["medium"],
                            "drive": session.bound["drive"],
                        }
                    )
                )
                marker.flush()
                os.fsync(marker.fileno())
        status = session.status()
        check(
            status["file"] == position + 1 and status["block"] == 0,
            "Read did not establish the expected filemark boundary",
        )
        mark = {
            "format": "ArchivistTapeFilemark/1",
            "volume_id": volume,
            "position": position,
            "bytes": length,
            "sha256": sha.hexdigest(),
        }
        with (target / "tape" / ("%06d.mark.json" % position)).open("xb") as marker:
            marker.write(_canonical(mark))
            marker.flush()
            os.fsync(marker.fileno())
        position += 1
    # A final recorded mark may be followed by the driver's second EOF/EOD
    # report. No trailing payload is ignored as a successful volume.
    for _ in range(2):
        data = session.read_record()
        if data:
            retained = data[: max(0, max_bytes - total)]
            with (target / "tape" / ("%06d.tar" % position)).open("xb") as extra:
                extra.write(retained)
            return {
                "state": "INCOMPLETE",
                "image": str(target),
                "captured_bytes": total + len(retained),
                "volume_id": volume,
                "reason": "Unexpected payload after terminal inventory",
            }
        if session.status()["eod"]:
            return {
                "state": "CAPTURED",
                "image": str(target),
                "captured_bytes": total,
                "volume_id": volume,
                "content_verified": False,
            }
    raise NativeTapeError("End-of-data status was not established after terminal inventory")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device", help="Explicit /dev/nstN path")
    parser.add_argument("--output", help="NEW capture image directory; omit for status only")
    parser.add_argument("--expected-drive-serial")
    parser.add_argument("--expected-medium-serial")
    parser.add_argument("--expected-volume")
    parser.add_argument("--max-bytes", type=int)
    parser.add_argument(
        "--yes", action="store_true", help="Approve this capture output and selected tape movement"
    )
    parser.add_argument(
        "--rewind",
        action="store_true",
        help="Explicitly rewind the selected read-only medium before capture",
    )
    args = parser.parse_args(argv)
    try:
        if args.output:
            check(
                args.expected_drive_serial and args.expected_medium_serial and args.max_bytes,
                "Capture requires both observed serials and a byte limit",
            )
            with LinuxTape(args.device) as session:
                session.bind(
                    args.expected_drive_serial,
                    args.expected_medium_serial,
                    require_bot=not args.rewind,
                )
                review = write_review(session, args.output, args.max_bytes, args.expected_volume)
            print(
                json.dumps(
                    {**review, "rewind_requested": args.rewind, "position_changes": True},
                    sort_keys=True,
                    indent=2,
                ),
                file=sys.stderr,
            )
            if not args.yes:
                check(
                    sys.stdin.isatty(),
                    "Capture output requires explicit approval; review and repeat with --yes",
                )
                check(
                    input("Type YES to approve this capture output and tape movement: ").strip()
                    == "YES",
                    "Capture output and tape movement were not approved",
                )
            with LinuxTape(args.device, controls=True) as session:
                session.bind(
                    args.expected_drive_serial,
                    args.expected_medium_serial,
                    require_bot=not args.rewind,
                )
                check(
                    write_review(session, args.output, args.max_bytes, args.expected_volume)[
                        "approval"
                    ]
                    == review["approval"],
                    "Tape attachment or capture output changed; review and approve again",
                )
                session.acquire()
                if args.rewind:
                    session.rewind()
                result = capture(
                    session,
                    args.output,
                    args.max_bytes,
                    args.expected_volume,
                    write_approval=review["approval"],
                )
        else:
            result = inspect(args.device)
        print(json.dumps(result, sort_keys=True, indent=2))
        return 2 if result.get("state") == "INCOMPLETE" else 0
    except (NativeTapeError, OSError, ValueError) as exc:
        print("Native tape operation failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
