"""Runtime-checked report and compression-evidence boundaries.

This narrow module is checked with strict mypy for Python 3.8. That qualification
is intentionally not a claim that every historical application module is typed.
"""

from __future__ import annotations

from dataclasses import dataclass
from . import recovery
from .util import require


@dataclass(frozen=True)
class Page:
    """Checked boundary shared by review, estimation and duplicate reports."""

    limit: int = 100
    offset: int = 0

    def __post_init__(self) -> None:
        require(
            type(self.limit) is int
            and 1 <= self.limit <= 1000
            and type(self.offset) is int
            and self.offset >= 0,
            "PAGE",
            "Require an integer limit from 1 to 1000 and a nonnegative offset",
        )


@dataclass(frozen=True)
class CompressionMeasurement:
    artifact_sha256: str
    codec: str
    level: int
    preservation: str
    data_class: str
    logical_bytes: int
    tar_bytes: int
    encoded_bytes: int

    def __post_init__(self) -> None:
        require(recovery.sha_text(self.artifact_sha256), "MEASUREMENT", "Invalid artifact hash")
        require(
            self.codec in ("none", "gzip", "zstd")
            and type(self.level) is int
            and 1 <= self.level <= (9 if self.codec == "gzip" else 19),
            "MEASUREMENT",
            "Invalid measured codec parameters",
        )
        require(
            self.data_class in ("text", "compressed", "unknown", "mixed", "empty")
            and isinstance(self.preservation, str)
            and 0 < len(self.preservation) <= 128,
            "MEASUREMENT",
            "Invalid measured data basis",
        )
        require(
            all(
                type(value) is int and 0 <= value <= recovery.MAX_BYTES
                for value in (self.logical_bytes, self.tar_bytes, self.encoded_bytes)
            )
            and self.tar_bytes >= 1024
            and self.encoded_bytes > 0,
            "MEASUREMENT",
            "Invalid measured byte lengths",
        )

    @property
    def ratio(self) -> float:
        return self.encoded_bytes / self.tar_bytes

    @property
    def key(self) -> tuple[str, int, str, str]:
        return self.codec, self.level, self.preservation, self.data_class
