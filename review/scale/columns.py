"""Disposable binary observation-block comparison. No application or archive reader use."""

from __future__ import annotations

import hashlib
import struct


# The comparison fixture has one immutable observation. The first two
# columns (ordinal and directory) are shared by the whole consecutive block.
FIELDS = (
    "size",
    "mtime_ns",
    "ctime_ns",
    "mode",
    "device",
    "inode",
    "attributes",
    "eligible",
    "inferred",
    "sha256",
)
LIMIT = 4096
MAX_BYTES = 8 * 1024**2
HEADER = struct.Struct("<4sQQII")
MAGIC = b"COL1"
ABSENT, REPEAT, FULL, OPTIONAL = range(4)


def check(ok):
    if not ok:
        raise ValueError("invalid binary observation block")


def number(buf, value):
    check(0 <= value < 1 << 65)
    while value >= 128:
        buf.append((value & 127) | 128)
        value >>= 7
    buf.append(value)


class Cursor:
    def __init__(self, data):
        self.data, self.at = data, 0

    def read(self, size):
        start = self.at
        self.at += size
        check(self.at <= len(self.data))
        return self.data[start : self.at]

    def uint(self):
        result = 0
        for shift in range(0, 70, 7):
            check(self.at < len(self.data))
            value = self.data[self.at]
            self.at += 1
            result |= (value & 127) << shift
            if value < 128:
                check(result < 1 << 65 and (shift == 0 or value))
                return result
        raise ValueError("unterminated integer")


def encode_column(buf, field, values):
    first = values[0]
    if values.count(first) == len(values):
        if first is None:
            buf.append(ABSENT)
            return
        buf.append(REPEAT)
        values = (first,)
    elif None not in values:
        buf.append(FULL)
    else:
        buf.append(OPTIONAL)
        flags = sum(1 << i for i, v in enumerate(values) if v is not None)
        buf.extend(flags.to_bytes((len(values) + 7) // 8, "little"))
        values = [v for v in values if v is not None]
    if field == "sha256":
        for value in values:
            raw = bytes.fromhex(value)
            check(len(raw) == 32 and raw.hex() == value)
            buf.extend(raw)
        return
    if field in ("device", "inode"):
        # Preserve leading zeroes, unsigned values and non-numeric identities.
        integer = all(
            len(s) <= 20 and s.isascii() and s.isdecimal() and str(int(s)) == s and int(s) < 1 << 64
            for s in values
        )
        buf.append(int(integer))
        if integer:
            values = map(int, values)
        else:
            field = "name"
    if field == "name":
        for value in values:
            raw = value.encode("utf-8")
            number(buf, len(raw))
            buf.extend(raw)
        return
    previous = 0
    for value in values:
        delta = value - previous
        number(buf, 2 * delta if delta >= 0 else -2 * delta - 1)
        previous = value


def decode_column(reader, field, n):
    kind = reader.uint()
    if kind == ABSENT:
        return [None] * n
    check(kind in (REPEAT, FULL, OPTIONAL))
    count = 1 if kind == REPEAT else n
    if kind == OPTIONAL:
        bits = int.from_bytes(reader.read((n + 7) // 8), "little")
        check(0 < bits < (1 << n) - 1)
        count = bin(bits).count("1")
    as_string = field in ("device", "inode")
    if as_string:
        marker = reader.uint()
        check(marker in (0, 1))
        if not marker:
            field = "name"
    if field == "name":
        values = [reader.read(reader.uint()).decode("utf-8") for _ in range(count)]
    elif field == "sha256":
        values = [reader.read(32).hex() for _ in range(count)]
    else:
        previous = 0
        values = []
        for _ in range(count):
            delta = reader.uint()
            previous += (delta >> 1) ^ -(delta & 1)
            if as_string:
                check(0 <= previous < 1 << 64)
            else:
                check(-(1 << 63) <= previous < 1 << 63)
            values.append(str(previous) if as_string else previous)
    if kind == REPEAT:
        return values * n
    if kind == OPTIONAL:
        stream = iter(values)
        return [next(stream) if bits & 1 << i else None for i in range(n)]
    return values


class Binary:
    """Bind identity and decoded bytes. A checksum cannot authenticate a store."""

    def __init__(self, zstd):
        self.zstd = zstd

    def encode(self, batch):
        first, parent = batch[0][:2]
        check(0 < len(batch) <= LIMIT and first > 0 and parent > 0)
        check(
            all(
                len(r) == len(FIELDS) + 3 and r[:2] == (first + i, parent)
                for i, r in enumerate(batch)
            )
        )
        # Keep the filename column first. A lookup verifies the entire block
        # but need not expand thousands of unrelated timestamp or digest fields.
        names = [r[2].encode("utf-8") for r in batch]
        widths = list(map(len, names))
        wide = max(widths) > 255
        raw = bytearray([int(wide)])
        raw.extend(struct.pack(f"<{len(names)}I", *widths) if wide else bytes(widths))
        raw.extend(b"".join(names))
        for field, values in zip(FIELDS, zip(*(r[3:] for r in batch))):
            encode_column(raw, field, values)
        check(len(raw) <= MAX_BYTES)
        header = HEADER.pack(MAGIC, first, parent, len(batch), len(raw))
        payload = self.zstd.compress(bytes(raw), level=1)
        return first, parent, len(batch), header + payload, hashlib.sha256(header + raw).digest()

    def open(self, block):
        first, parent, count, payload, seal = block
        check(HEADER.size < len(payload) <= MAX_BYTES + 65536)
        header = payload[: HEADER.size]
        magic, ordinal, directory, entries, length = HEADER.unpack(header)
        check(
            magic == MAGIC
            and first > 0
            and parent > 0
            and 0 < count <= LIMIT
            and (ordinal, directory, entries) == (first, parent, count)
            and 0 < length <= MAX_BYTES
        )
        decoder = self.zstd.ZstdDecompressor()
        raw = decoder.decompress(payload[HEADER.size :], max_length=length + 1)
        check(len(raw) == length and decoder.eof and not decoder.unused_data)
        check(hashlib.sha256(header + raw).digest() == seal)
        reader = Cursor(raw)
        wide = reader.uint()
        check(wide in (0, 1))
        widths = struct.unpack(f"<{count}I", reader.read(4 * count)) if wide else reader.read(count)
        return reader, widths

    def name(self, block, ordinal):
        reader, widths = self.open(block)
        i = ordinal - block[0]
        check(0 <= i < len(widths))
        reader.read(sum(widths[:i]))
        return reader.read(widths[i]).decode("utf-8")

    def decode(self, block):
        first, parent, count = block[:3]
        reader, widths = self.open(block)
        names = [reader.read(n).decode("utf-8") for n in widths]
        fields = [names] + [decode_column(reader, f, count) for f in FIELDS]
        check(reader.at == len(reader.data))
        for i, row in enumerate(zip(*fields)):
            yield (first + i, parent) + row
