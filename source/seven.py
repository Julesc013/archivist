"""Streaming 7z output for independently recoverable ordinary files.

Use one raw liblzma LZMA2 stream (or Copy) per file. Only bounded header
fields are retained. The recovery manifest owns exact timestamps and modes.
"""

from __future__ import annotations

import binascii
import struct

from . import recovery
from .util import CHUNK, require


def uint(value):
    """7-Zip's variable-length UINT64, least-significant extra bytes first."""
    for extra in range(8):
        if value < 1 << (7 * (extra + 1)):
            marker = 256 - (256 >> extra)
            first = marker | (value >> (8 * extra))
            return bytes([first]) + value.to_bytes(8, "little")[:extra]
    return b"\xff" + value.to_bytes(8, "little")


def options(size, level):
    # A dictionary larger than the independent stream gives no extra history.
    # Cap even the highest preset at the independent reader's 64 MiB limit.
    exponent = min((0, 20, 21, 22, 22, 23, 23, 24, 25, 26)[level], max(12, (size - 1).bit_length()))
    module = recovery.wrapper_module("xz")
    return 2 * (exponent - 12), dict(id=module.FILTER_LZMA2, preset=level, dict_size=1 << exponent)


def copy_framing(files, streams, names, widths):
    """Byte length of the Copy profile's start and next headers.

    Count UTF-16LE names including terminators and variable-length stream
    sizes. Copy has identical packed and unpacked lengths, no dictionary.
    """
    total = 32 + 6 + len(uint(files)) + len(uint(1 + names)) + names
    if streams:
        total += 15 + 2 * len(uint(streams)) + 2 * widths + 7 * streams
    if files > streams:
        for count in (files, files - streams):
            flags = (count + 7) // 8
            total += 1 + len(uint(flags)) + flags
    return total


def header_cost(name):
    # Name, terminator, two nine-byte lengths, coder, CRC, flags and slack.
    return len(name.encode("utf-16-le")) + 40


class Writer:
    def __init__(self, raw, codec, level):
        self.raw = raw
        self.codec = codec
        self.level = level
        self.files = self.streams = 0
        self.bound = 128
        self.names = bytearray()
        self.empty = bytearray()
        self.packed = bytearray()
        self.coders = bytearray()
        self.sizes = bytearray()
        self.crcs = bytearray()
        raw.write(bytes(32))

    def add(self, name, size, reader):
        recovery.parts(name)
        self.bound += header_cost(name)
        require(
            self.bound <= recovery.MAX_SEVEN_HEADER
            and self.files < recovery.payload_member_limit(self.codec),
            "SEVEN_LIMIT",
            "7z header or member limit reached",
        )
        self.names.extend(name.encode("utf-16-le") + b"\x00\x00")
        if self.files % 8 == 0:
            self.empty.append(0)
        self.files += 1
        if not size:
            self.empty[-1] |= 128 >> ((self.files - 1) % 8)
            return
        self.streams += 1
        encoder = None
        if self.codec == "7z-lzma2":
            prop, settings = options(size, self.level)
            module = recovery.wrapper_module("xz")
            encoder = module.LZMACompressor(format=module.FORMAT_RAW, filters=[settings])
            self.coders.extend(bytes([1, 0x21, 0x21, 1, prop]))
        else:
            require(self.codec == "7z-copy", "CODEC", "Unsupported 7z method")
            self.coders.extend(b"\x01\x01\0")
        start = self.raw.tell()
        left, crc = size, 0
        while left:
            data = reader.read(min(CHUNK, left))
            require(data, "SOURCE_SHORT", "Source became shorter during 7z packaging")
            crc = binascii.crc32(data, crc)
            self.raw.write(encoder.compress(data) if encoder else data)
            left -= len(data)
        if encoder:
            self.raw.write(encoder.flush())
        self.packed.extend(uint(self.raw.tell() - start))
        self.sizes.extend(uint(size))
        self.crcs.extend(struct.pack("<I", crc))

    def finish(self):
        require(self.files, "SEVEN_LIMIT", "An empty 7z package has no members")
        offset = self.raw.tell() - 32
        header = bytearray(b"\x01")
        if self.streams:
            count = uint(self.streams)
            header.extend(b"\x04\x06\0" + count + b"\x09")
            header.extend(self.packed)
            header.extend(b"\0\x07\x0b" + count + b"\0")
            header.extend(self.coders)
            header.append(12)
            header.extend(self.sizes)
            header.extend(b"\0\x08\x0a\x01")
            header.extend(self.crcs)
            header.extend(b"\0\0")
        header.extend(b"\x05" + uint(self.files))
        blanks = self.files - self.streams
        if blanks:
            header.extend(b"\x0e" + uint(len(self.empty)))
            header.extend(self.empty)
            flags = bytearray(b"\xff" * ((blanks + 7) // 8))
            flags[-1] &= (255 << (-blanks % 8)) & 255
            header.extend(b"\x0f" + uint(len(flags)))
            header.extend(flags)
        header.extend(b"\x11" + uint(1 + len(self.names)) + b"\0")
        header.extend(self.names)
        header.extend(b"\0\0")
        require(len(header) <= self.bound, "SEVEN_LIMIT", "7z header exceeded its allowance")
        self.raw.write(header)
        start = struct.pack("<QQI", offset, len(header), binascii.crc32(header))
        self.raw.seek(0)
        self.raw.write(recovery.SEVEN_SIGNATURE + struct.pack("<I", binascii.crc32(start)) + start)
        self.raw.seek(0, 2)
