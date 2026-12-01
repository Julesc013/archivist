#!/usr/bin/env python3
"""Apply one exact, recorded upstream permission fix to the owned LTFS CI build.

This is a fixture dependency adjustment, not a patch to an installed LTFS driver.
The unpatched release creates write-only virtual tape records for ordinary users.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

UPSTREAM_COMMIT = "ac2db528faad7109e03c6cee772f224fd99ea1f7"
PATCH_COMMIT = "3a8fd2af8c68074eeecd08d9c38cea1f33b4fe94"
HEADER = "src/libltfs/arch/ltfs_arch_ops.h"
BEFORE = "5fe51db98d188aac1621b014c772a17d991011e976ac5383b53a57201a479bce"
AFTER = "11c9c8bda60ac06155d851460e32e2bb7d9b7e7fcdb79cd881e28f789847f910"
OLD = (
    b"    #define arch_open( descriptor_ptr, filename_ptr, open_flg, share_flg, unused) "
    b"do{ *descriptor_ptr = open(filename_ptr, open_flg, share_flg); }while(0)"
)
NEW = (
    b"    #define arch_open( descriptor_ptr, filename_ptr, open_flg, share_flg, perm) "
    b"do{ *descriptor_ptr = open(filename_ptr, open_flg, perm); }while(0)"
)


def prepare(source, output):
    source = source.resolve(strict=True)
    result = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    if result.stdout.strip() != UPSTREAM_COMMIT:
        raise RuntimeError("LTFS fixture source is not the pinned upstream commit")
    header = source / HEADER
    raw = header.read_bytes()
    if hashlib.sha256(raw).hexdigest() != BEFORE or raw.count(OLD) != 1:
        raise RuntimeError("LTFS permission fix preimage differs; refusing a fuzzy patch")
    patched = raw.replace(OLD, NEW, 1)
    if hashlib.sha256(patched).hexdigest() != AFTER:
        raise RuntimeError("LTFS permission fix postimage differs")
    # The CI source checkout is freshly cloned and is never a user installation.
    header.write_bytes(patched)
    evidence = {
        "format": "ArchivistLTFSFixtureBuild/1",
        "upstream_repository": "https://github.com/LinearTapeFileSystem/ltfs",
        "upstream_tag": "v2.4.9.1-10524",
        "upstream_commit": UPSTREAM_COMMIT,
        "pristine_upstream": False,
        "patches": [
            {
                "url": "https://github.com/LinearTapeFileSystem/ltfs/pull/612",
                "commit": PATCH_COMMIT,
                "path": HEADER,
                "before_sha256": BEFORE,
                "after_sha256": AFTER,
                "purpose": "Pass POSIX file permissions, not Windows share flags, to open(2)",
            }
        ],
        "scope": "Owned native FUSE file-backend fixture; not physical tape qualification",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(evidence, indent=2) + "\n")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.output), indent=2))


if __name__ == "__main__":
    main()
