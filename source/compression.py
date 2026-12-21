"""Compression choices shared by planning, workspace defaults and both clients."""

from __future__ import annotations

from .util import require

# Zero on a slider stores bytes in the same container. Automatic is a planning
# rule only. It picks Zstandard or plain PAX from the observed file classes.
PROFILES = {
    "zstd": dict(label="PAX TAR + Zstandard", default=3, maximum=22, store="none"),
    "gzip": dict(label="PAX TAR + gzip", default=6, maximum=9, store="none"),
    "none": dict(label="Plain PAX TAR", default=0, maximum=0, store="none"),
    "zip-deflate": dict(label="ZIP Deflate", default=6, maximum=9, store="zip-store"),
    "zip-store": dict(label="ZIP Store", default=0, maximum=0, store="zip-store"),
    "auto": dict(
        label="Automatic · Zstandard for text-dominant groups", default=3, maximum=22, store="none"
    ),
}
DEFAULT = "zstd"


def valid_level(codec: str, level: int) -> bool:
    if type(level) is not int or not isinstance(codec, str) or codec not in PROFILES:
        return False
    maximum = PROFILES[codec]["maximum"]
    # Old plain/Store packages retain an unused positive level in their
    # fingerprints and receipts. Never normalise an already frozen package.
    return 1 <= level <= maximum if maximum else 0 <= level <= 19


def recipe(codec, level=None):
    """Resolve a new request, never a previously frozen plan."""
    require(isinstance(codec, str) and codec in PROFILES, "CODEC", "Unknown compression method")
    profile = PROFILES[codec]
    if level is None:
        level = profile["default"]
    if type(level) is int and level == 0:
        return profile["store"], 0
    require(
        valid_level(codec, level),
        "CODEC_LEVEL",
        "Compression level outside supported range",
        codec=codec,
        level=level,
    )
    return codec, level if profile["maximum"] else 0
