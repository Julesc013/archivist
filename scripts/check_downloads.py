#!/usr/bin/env python3
"""Check downloaded assets against the manifest digest from the publishing job.

Only inspect metadata and hash bytes here. Run the separate package probes
after this check succeeds. Never trust a digest obtained from the downloads
themselves as the expected manifest digest.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__, package_version
from scripts.check_release import sha256
from scripts.release_channel import release_channel


def distribution_names(version):
    portable = "archivist-" + version
    package = "archivist_archive-" + package_version(version)
    return {
        portable + ".zip",
        portable + ".tar.gz",
        package + "-py3-none-any.whl",
        package + ".tar.gz",
    }


def asset_names(version):
    return distribution_names(version) | {
        "archivist-" + version + "-tutorial.zip",
        "qualification-evidence.zip",
        "release-receipt.json",
    }


def verify(directory, manifest_digest, commit, run_url):
    """A public download can only belong to a numbered release channel."""
    return verify_assets(
        directory, manifest_digest, commit, run_url, __version__, release_channel(__version__)
    )


def verify_assets(directory, manifest_digest, commit, run_url, version, channel):
    """Check the same eight files after local assembly and independent download."""
    assets = asset_names(version)
    files = list(directory.iterdir())
    if {item.name for item in files} != assets | {"SHA256SUMS"} or any(
        item.is_symlink() or not item.is_file() for item in files
    ):
        raise ValueError("Expected exactly eight ordinary release assets")
    manifest = directory / "SHA256SUMS"
    if sha256(manifest) != manifest_digest:
        raise ValueError("Downloaded manifest differs from the sealed publishing job output")
    checked = {}
    for line in manifest.read_text(encoding="ascii").splitlines():
        digest, sep, name = line.partition("  ")
        if (
            not sep
            or name not in assets
            or name in checked
            or not re.fullmatch("[0-9a-f]{64}", digest)
        ):
            raise ValueError("Invalid or duplicate manifest entry")
        if sha256(directory / name) != digest:
            raise ValueError("Release asset mismatch: " + name)
        checked[name] = digest
    if set(checked) != assets:
        raise ValueError("Incomplete release manifest")
    receipt = json.loads((directory / "release-receipt.json").read_text(encoding="utf-8"))
    expected = {
        "version": version,
        "product_version": version,
        "release_channel": channel,
        "source_commit": commit,
        "workflow_run": run_url,
    }
    if not re.fullmatch("[0-9a-f]{40}", commit) or any(
        receipt.get(key) != value for key, value in expected.items()
    ):
        raise ValueError(
            "Downloaded release receipt does not match this version, channel, commit and run"
        )
    return {**expected, "sha256": {**checked, "SHA256SUMS": manifest_digest}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--manifest-digest", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-url", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            verify(args.directory, args.manifest_digest, args.commit, args.run_url), indent=2
        )
    )
