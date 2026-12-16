"""Classify the supported release names independently of the publication trigger."""

import re

_VERSION = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-(beta|rc)\.[1-9][0-9]*)?"
)


def release_channel(version: str) -> str:
    match = _VERSION.fullmatch(version)
    if not match:
        raise ValueError("Expected a stable version, numbered beta or numbered release candidate")
    return "prerelease" if match[1] else "stable"


def requested_channel(version: str, message: str) -> str:
    channel = release_channel(version)
    if ("[release]" in message, "[prerelease]" in message) != (
        channel == "stable",
        channel == "prerelease",
    ):
        raise ValueError("Refusing mismatched release marker and version channel")
    return channel


if __name__ == "__main__":
    import sys

    print(requested_channel(sys.argv[1], sys.stdin.read()))
