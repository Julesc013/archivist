"""Compression choices shared by planning, workspace defaults and both clients."""

from __future__ import annotations

from .util import require

# Zero on a slider stores bytes in the same container. Automatic is a planning
# rule only. It picks Zstandard or plain PAX from the observed file classes.
PROFILES = {
    "zstd": dict(label="TAR + Zstandard", default=3, maximum=22, store="none"),
    "gzip": dict(label="TAR + gzip", default=6, maximum=9, store="none"),
    "bzip2": dict(label="TAR + bzip2", default=9, maximum=9, store="none"),
    "xz": dict(label="TAR + XZ", default=6, maximum=9, store="none"),
    "none": dict(label="Plain TAR", default=0, maximum=0, store="none"),
    "zip-deflate": dict(label="ZIP Deflate", default=6, maximum=9, store="zip-store"),
    "zip-store": dict(label="ZIP Store", default=0, maximum=0, store="zip-store"),
    "7z-lzma2": dict(label="7z LZMA2 · non-solid", default=6, maximum=9, store="7z-copy"),
    "7z-copy": dict(label="7z Copy", default=0, maximum=0, store="7z-copy"),
    "auto": dict(
        label="Automatic · Zstandard for text-dominant groups", default=3, maximum=22, store="none"
    ),
}
DEFAULT = "zstd"


def valid_level(codec: str, level: int) -> bool:
    if type(level) is not int or not isinstance(codec, str) or codec not in PROFILES:
        return False
    if codec == "7z-copy":
        return level == 0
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
    if type(level) is int and (level == 0 or (not profile["maximum"] and 1 <= level <= 22)):
        return profile["store"], 0
    require(
        valid_level(codec, level),
        "CODEC_LEVEL",
        "Compression level outside supported range",
        codec=codec,
        level=level,
    )
    return codec, level if profile["maximum"] else 0


def replacement(row, setting):
    """Resolve exactly one explicit edit. Never clamp a mixed selection."""
    require(
        isinstance(setting, dict) and setting and set(setting) <= {"codec", "level", "keep_level"},
        "EDIT_CODEC",
        "Choose a method or a level",
    )
    codec = setting.get("codec", row["codec"])
    require(
        isinstance(codec, str) and codec in PROFILES and codec != "auto",
        "EDIT_CODEC",
        "A package override must select an explicit encoding",
    )
    keep = setting.get("keep_level", False)
    require(
        type(keep) is bool
        and ("codec" in setting or "level" in setting)
        and not (keep and ("level" in setting or "codec" not in setting))
        and ("level" not in setting or type(setting["level"]) is int),
        "EDIT_CODEC",
        "Supply a whole level or keep existing levels when changing method",
    )
    if "codec" not in setting and not PROFILES[codec]["maximum"]:
        require(0 <= setting["level"] <= 22, "CODEC_LEVEL", "Invalid level")
        return row["codec"], row["level"]
    level = setting.get("level")
    if keep and PROFILES[row["codec"]]["maximum"] and PROFILES[codec]["maximum"]:
        level = row["level"]
    return recipe(codec, level)


def optional_modules():
    """Probe the same Python providers as the writer and sealed reader without touching media."""
    from . import recovery

    found = {}
    for codec, name in (("xz", "lzma"), ("bzip2", "bz2")):
        try:
            recovery.wrapper_module(codec)
        except recovery.RecoveryError:
            found[name] = False
        else:
            found[name] = True
    return found
