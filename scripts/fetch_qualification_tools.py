#!/usr/bin/env python3
"""Fetch pinned optional test executables into an explicitly chosen directory.

This development command never runs automatically in Archivist. It verifies the
download before extracting only the named executable, and refuses replacement.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

MANIFEST = Path(__file__).with_name("qualification-tools.json")


def _download(request, archive, item):
    """Only retry transient network failures. Never reuse a partial response."""
    for attempt in range(3):
        digest = hashlib.sha256()
        count = 0
        try:
            with urllib.request.urlopen(request, timeout=60) as response, archive.open(
                "xb"
            ) as stream:
                while True:
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    count += len(block)
                    if count > item["max_download_bytes"]:
                        raise ValueError("Tool download exceeds declared bound")
                    digest.update(block)
                    stream.write(block)
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError) as exc:
            reason = getattr(exc, "reason", exc)
            retry = (
                isinstance(reason, (TimeoutError, socket.timeout, ConnectionError))
                or str(reason) == "timed out"
            )
            if isinstance(exc, urllib.error.HTTPError):
                retry = exc.code in (408, 500, 502, 503, 504)
                exc.close()
            if not retry or attempt == 2:
                raise
            print(
                f"Qualification download interrupted. Retrying attempt {attempt + 2} of 3.",
                file=sys.stderr,
            )
            archive.unlink(missing_ok=True)
            time.sleep(2**attempt)
            continue
        if digest.hexdigest() != item["sha256"]:
            raise ValueError("Pinned tool download checksum mismatch")
        return count, digest.hexdigest()


def fetch(name, output, variant=None):
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    tool = data["tools"][name]
    if variant:
        key = variant
    else:
        system = {"win32": "win", "darwin": "macos", "linux": "linux"}.get(sys.platform)
        if system == "win":
            # These are the same observed environment fields used by Python's
            # Windows platform helper, without its optional external probes.
            machine = os.environ.get(
                "PROCESSOR_ARCHITEW6432", os.environ.get("PROCESSOR_ARCHITECTURE", "")
            ).lower()
        else:
            try:
                machine = os.uname().machine.lower()
            except (AttributeError, OSError):
                machine = ""
        if not system or machine not in ("arm64", "aarch64", "amd64", "x86_64"):
            raise ValueError(
                "No automatic pinned-tool selection for this operating system/architecture"
            )
        architecture = (
            "arm64" if machine in ("arm64", "aarch64") else "x64" if system == "win" else "amd64"
        )
        key = system + "-" + architecture
    if key not in tool["variants"]:
        raise ValueError("No pinned " + name + " executable for " + key)
    item = tool["variants"][key]
    output = Path(output).absolute()
    for ancestor in (output, *output.parents):
        if ancestor.is_symlink() or (
            ancestor.exists() and getattr(ancestor.lstat(), "st_file_attributes", 0) & 0x400
        ):
            raise ValueError("Tool output must not traverse a link")
    output.mkdir(parents=True, exist_ok=True)
    target = output / item["member"]
    receipt_path = output / (name + "-download.json")
    if target.exists():
        raise FileExistsError("Refusing to replace tool: " + str(target))
    if receipt_path.exists() or receipt_path.is_symlink():
        raise FileExistsError("Refusing to replace download evidence: " + str(receipt_path))
    with tempfile.TemporaryDirectory(prefix="archivist-tool-", dir=str(output)) as tmp:
        archive = Path(tmp) / "download.zip"
        request = urllib.request.Request(
            item["url"], headers={"User-Agent": "Archivist-qualification/2.1"}
        )
        count, checksum = _download(request, archive, item)
        with zipfile.ZipFile(archive) as packed:
            members = [i for i in packed.infolist() if Path(i.filename).name == item["member"]]
            if len(members) != 1 or members[0].file_size > 32 * 1024 * 1024:
                raise ValueError("Expected exactly one bounded executable")
            member = members[0]
            if stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError("Archive executable must not be a link")
            payload = packed.read(member)
        with target.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        target.chmod(0o755)
    receipt = {
        "tool": name,
        "version": tool["version"],
        "variant": key,
        "url": item["url"],
        "download_sha256": checksum,
        "download_bytes": count,
        "executable": str(target),
        "executable_sha256": hashlib.sha256(payload).hexdigest(),
        "digest_basis": tool.get("digest_basis", "Published upstream artifact digest"),
    }
    with receipt_path.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tool", action="append", required=True, choices=["par2", "everything", "es"]
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--variant", help="Explicit download platform; does not execute the tool")
    args = parser.parse_args()
    print(json.dumps([fetch(name, args.output, args.variant) for name in args.tool], indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
