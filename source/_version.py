"""One version for the checkout, portable kit, private install and Python package."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

BASE_VERSION = "3.0.0-beta.2"
# git archive expands this line. Our other builders freeze it in their output only.
STAMP = "$Format:%H$"
_OID = r"[0-9a-f]{40}(?:[0-9a-f]{24})?"


def revision(root: Path) -> str:
    if not STAMP.startswith("$"):
        if not re.fullmatch(_OID + r"(?:\.dirty)?|unknown", STAMP):
            raise ValueError("Invalid Archivist source revision")
        return STAMP
    if not (root / ".git").exists():
        return "unknown"
    # No parent repository, caller-provided Git directory, CI variable or network.
    # Ignore unrelated untracked output, but flag new code and portable inputs.
    try:
        status = (
            subprocess.check_output(
                [
                    "git",
                    "--no-optional-locks",
                    "-c",
                    "core.fsmonitor=false",
                    "status",
                    "--porcelain=v2",
                    "--branch",
                    "--untracked-files=normal",
                ],
                cwd=root,
                env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
            .decode("utf-8", "replace")
            .splitlines()
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    oid = next((line[13:] for line in status if line.startswith("# branch.oid ")), "")
    if not re.fullmatch(_OID, oid):
        return "unknown"
    dirty = any(
        line.startswith(("1 ", "2 ", "u "))
        or line.startswith(
            (
                "? source/",
                "? scripts/",
                "? launchers/",
                "? tests/",
                "? docs/",
                "? examples/",
                "? .github/",
            )
        )
        or (line.startswith("? ") and line.endswith(".py"))
        for line in status
    )
    return oid + (".dirty" if dirty else "")


def product_version(base: str, value: str) -> str:
    if not base.endswith("-alpha"):
        return base
    oid, _, flag = value.partition(".")
    label = "unknown" if oid == "unknown" else "g" + oid[:12]
    return base + "." + label + ("." + flag if flag else "")


def package_version(version: str) -> str:
    """Use a PEP 440 local identifier for the non-publishable development series."""
    name, sep, build = version.partition("-alpha.")
    if sep and not build.isdecimal():
        return name + "a0+" + build
    return version.replace("-alpha.", "a").replace("-beta.", "b").replace("-rc.", "rc")


def freeze(data: bytes, value: str) -> bytes:
    """Stamp only the literal placeholder, never edit the input checkout."""
    if not re.fullmatch(_OID + r"(?:\.dirty)?|unknown", value):
        raise ValueError("Invalid Archivist source revision")
    marker = b"$" + b"Format:%H$"
    return data.replace(marker, value.encode("ascii"), 1)


REVISION = revision(Path(__file__).resolve().parents[1])
__version__ = product_version(BASE_VERSION, REVISION)
__package_version__ = package_version(__version__)
__commit__ = REVISION.split(".")[0] if REVISION != "unknown" else None
