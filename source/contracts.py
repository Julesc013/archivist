"""Runtime-checked report and compression-evidence boundaries.

This narrow module is checked with strict mypy for Python 3.8. That qualification
is intentionally not a claim that every historical application module is typed.
"""

from __future__ import annotations

from dataclasses import dataclass
from . import compression, recovery, resources
from .util import require


@dataclass(frozen=True)
class Page:
    """Validate a requested page without silently moving or shortening it."""

    limit: int = 100
    offset: int = 0

    def __post_init__(self) -> None:
        require(
            type(self.limit) is int
            and self.limit > 0
            and type(self.offset) is int
            and 0 <= self.offset < (1 << 63),
            "PAGE",
            "Use a positive integer limit and a nonnegative SQLite offset below 2^63",
        )
        # The default page fits the minimum window. Descriptions and other
        # passive requests using it must never trigger a host probe.
        if self.limit > Page.limit:
            available = resources.window().report_rows
            require(
                self.limit <= available,
                "PAGE",
                f"Request up to {available} rows per page with current memory",
                requested_rows=self.limit,
                available_rows=available,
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
            self.codec in ("none", "gzip", "zstd", "bzip2", "xz")
            and compression.valid_level(self.codec, self.level),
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
