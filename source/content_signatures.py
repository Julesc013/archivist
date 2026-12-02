"""Bounded header hints for explicit samples; never decode or trust a filename."""

from __future__ import annotations


MAX_PREFIX = 4096
SIGNATURES = (
    (b"\x1f\x8b\x08", "gzip", "compressed"),
    (b"\x28\xb5\x2f\xfd", "zstd", "compressed"),
    (b"\xfd7zXZ\x00", "xz", "compressed"),
    (b"7z\xbc\xaf\x27\x1c", "7z", "archive"),
    (b"Rar!\x1a\x07", "rar", "archive"),
    (b"PK\x03\x04", "zip", "archive"),
    (b"PK\x05\x06", "zip", "archive"),
    (b"\x89PNG\r\n\x1a\n", "png", "compressed"),
    (b"\xff\xd8\xff", "jpeg", "compressed"),
    (b"fLaC", "flac", "compressed"),
    (b"OggS", "ogg", "container"),
    (b"%PDF-", "pdf", "container"),
)


def inspect_prefix(data):
    """A header match is advisory: malformed/polyglot/renamed data remains ordinary bytes."""
    prefix = bytes(data[:MAX_PREFIX])
    result = {
        "kind": "unknown",
        "format": None,
        "bytes_inspected": len(prefix),
        "basis": "bounded header signature; contents not decoded or validated",
    }
    for magic, name, kind in SIGNATURES:
        if prefix.startswith(magic):
            result.update(kind=kind, format=name)
            return result
    if len(prefix) >= 4 and prefix[:3] == b"BZh" and prefix[3:4] in b"123456789":
        result.update(kind="compressed", format="bzip2")
        return result
    if not prefix:
        result.update(kind="empty", basis="empty prefix")
        return result
    # Only a text hint. Do not classify invalid UTF-8 or NUL-bearing binary as text.
    try:
        import codecs

        text = codecs.getincrementaldecoder("utf-8")("strict").decode(prefix, final=False)
    except UnicodeDecodeError:
        return result
    if text and all(c.isprintable() or c in "\t\r\n\f\ufeff" for c in text):
        result.update(
            kind="text",
            format="utf-8-like",
            basis="bounded printable UTF-8 prefix; remaining bytes unexamined",
        )
    return result
