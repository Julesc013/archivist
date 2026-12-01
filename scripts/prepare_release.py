#!/usr/bin/env python3
"""Prepare a release from this workflow's qualified artifacts; never publish it.

The calling workflow requires every native, browser and build job to succeed.
This second gate checks the evidence and bytes before assembling download assets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__


def read(path):
    require(path.is_file() and not path.is_symlink(), "Missing or linked evidence: " + str(path))
    require(path.stat().st_size <= 16 * 1024 * 1024, "Evidence exceeds the 16 MiB report limit")

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate evidence field: " + key)
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def provenance(row, commit, label):
    require(isinstance(row, dict), label + " evidence must be an object")
    require(row.get("source_commit") == commit, label + " evidence is for a different commit")
    require(row.get("product_version") == __version__, label + " evidence version mismatch")


def extension_evidence(inputs, commit):
    """Require native integrations, not fixture tests presented as hardware evidence."""
    result = {}
    for name, minimum_checks in (("everything", 5), ("btrfs", 10), ("ltfs", 9), ("scaling", 0)):
        paths = list((inputs / ("extension-" + name)).rglob(name + ".json"))
        require(len(paths) == 1, "Expected exactly one " + name + " extension report")
        row = read(paths[0])
        provenance(row, commit, name)
        require(row.get("state") == "PASS", name + " extension qualification failed")
        checks = row.get("checks", [])
        names = []
        for check in checks:
            if isinstance(check, dict):
                require(check.get("status") == "PASS", name + " contains an incomplete check")
                check = check.get("name")
            require(isinstance(check, str) and check, name + " contains an unnamed check")
            names.append(check)
        require(
            len(names) >= minimum_checks and len(set(names)) == len(names),
            name + " extension check coverage is incomplete",
        )
        if name == "everything":
            require(
                row.get("qualification") == "native-live-everything" and row.get("version"),
                "Everything evidence does not identify a live native instance",
            )
            executables = row.get("executables", {})
            require(
                set(executables) == {"Everything.exe", "es.exe"}
                and all(
                    isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                    for value in executables.values()
                ),
                "Everything evidence has no exact executable identities",
            )
        elif name == "btrfs":
            require(
                row.get("format") == "ArchivistBtrfsQualification/1"
                and row.get("success") is True
                and row.get("cleanup_complete") is True,
                "Btrfs native qualification or owned-fixture cleanup is incomplete",
            )
        elif name == "ltfs":
            require(
                row.get("qualification") == "native-ltfs-file-backend"
                and row.get("dummy_io") is False
                and row.get("physical_tape_qualification") == "NOT_PERFORMED",
                "LTFS file-backend evidence must not claim physical tape qualification",
            )
        else:
            runs = row.get("runs", [])
            require(
                row.get("million_only") is True and len(runs) == 1,
                "Scaling qualification must run the exact million-entry fixture",
            )
            run = runs[0]
            measurement = run.get("measurement", {})
            counts = measurement.get("counts", {})
            invariant_names = {
                "counts_match_fixture",
                "membership_covers_each_file_and_directory",
                "exact_once_reported",
                "package_query_totals_match_plan",
                "expected_last_page_count",
                "acquisition_complete",
                "plan_ready",
            }
            invariants = measurement.get("invariants", {})
            query_names = {
                "first_package_page",
                "last_package_page",
                "package_detail",
                "first_member_page",
                "review_page",
                "estimate_page",
                "duplicate_coverage",
            }
            require(
                run.get("status") == "COMPLETE"
                and run.get("fixture", {}).get("expected_files") == 1_000_000
                and counts.get("files") == 1_000_000
                and counts.get("directories", 0) > 0
                and measurement.get("recorded_members") == counts["files"] + counts["directories"]
                and invariant_names <= set(invariants)
                and all(value is True for value in invariants.values())
                and query_names <= set(measurement.get("queries", {}))
                and bool(run.get("directory_cache_probe")),
                "Scaling counts, query evidence or invariants are incomplete",
            )
            for query in measurement["queries"].values():
                seconds = query.get("seconds")
                returned = query.get("rows_returned")
                require(
                    type(seconds) in (int, float)
                    and math.isfinite(seconds)
                    and seconds >= 0
                    and query.get("response_kind") in ("page", "list", "object")
                    and (
                        returned is None
                        if query.get("response_kind") == "object"
                        else type(returned) is int and 0 <= returned <= 100
                    ),
                    "Scaling query timing or bounded response evidence is incomplete",
                )
            cache = run["directory_cache_probe"]
            limits = cache.get("cache_limits", {})
            require(
                measurement.get("memory", {}).get("after_plan", {}).get("peak_rss_bytes", 0) > 0
                and 0 <= cache.get("entries", -1) <= limits.get("max_entries", -2)
                and 0
                <= limits.get("accounted_key_value_bytes", -1)
                <= limits.get("max_key_value_bytes", -2),
                "Scaling RSS or bounded cache evidence is incomplete",
            )
            require(
                row.get("implementation_frozen") is True
                and row.get("source_unchanged_during_run") is True
                and row.get("working_tree_still_matches_tested_snapshot") is True
                and row.get("temporary_root_exists_after_cleanup") is False
                and bool(row.get("tested_source_sha256"))
                and "setup_or_cleanup_error" not in row,
                "Scaling source identity or owned-fixture cleanup is incomplete",
            )
        result[name] = {
            "state": "PASS",
            "evidence": paths[0].relative_to(inputs).as_posix(),
            "sha256": sha256(paths[0]),
            "checks": len(names) if minimum_checks else len(row["runs"]),
        }
    return result


def prepare(inputs, output, commit, run_url):
    require(
        re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", __version__),
        "Only a stable SemVer may be published",
    )
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "Expected an exact source commit")
    require(not output.exists(), "Release output must be new")
    qualified = inputs / "qualified-distributions"
    native = sorted(inputs.glob("tests-*/native-validation.json"))
    require(bool(native), "Native qualification evidence is missing")
    native_results = []
    for path in native:
        row = read(path)
        provenance(row, commit, "Native")
        require(
            row.get("run", 0) > 0 and row.get("failed") == 0 and row.get("errors") == 0,
            "Native qualification is incomplete or failed",
        )
        native_results.append(
            {
                "job": path.parent.name,
                **{
                    key: row.get(key)
                    for key in (
                        "platform",
                        "python",
                        "sqlite",
                        "run",
                        "passed",
                        "failed",
                        "errors",
                        "skipped",
                    )
                },
            }
        )
    browser = []
    for engine in ("chromium", "firefox", "webkit"):
        path = inputs / ("browser-" + engine) / "native" / "gui-validation.json"
        row = read(path)
        provenance(row, commit, "Browser " + engine)
        require(
            row.get("status") == "PASS" and row.get("browser") == engine,
            "Native browser qualification is incomplete or failed",
        )
        browser.append(row)
    fallback = read(inputs / "browser-chromium" / "fallback" / "gui-validation.json")
    provenance(fallback, commit, "Dialog fallback")
    require(
        fallback.get("status") == "PASS" and fallback.get("forced_dialog_fallback"),
        "Dialog fallback qualification is incomplete or failed",
    )
    package = read(qualified / "python-distribution-check" / "qualification.json")
    floor = read(inputs / "python38-distribution-proof" / "qualification.json")
    for row in (package, floor):
        provenance(row, commit, "Python distribution")
        require(
            row.get("state") == "PASS",
            "Python distribution qualification is incomplete or failed",
        )
    portable = read(qualified / "dist" / "build-receipt.json")
    provenance(portable, commit, "Portable build")
    require(portable.get("version") == __version__, "Portable distribution version mismatch")
    checks = read(qualified / "packaging-validation.json")
    require(
        isinstance(checks, list) and len(checks) == 2,
        "Portable distribution qualification is incomplete or failed",
    )
    for row in checks:
        provenance(row, commit, "Portable check")
        require(row.get("isolated_launcher") == "PASS", "Portable launcher check failed")
    require(len({row.get("archive") for row in checks}) == 2, "Duplicate portable check")
    extensions = extension_evidence(inputs, commit)
    assets = []
    for row in portable["artifacts"]:
        path = qualified / "dist" / row["file"]
        require(
            path.name == row["file"] and not path.is_symlink() and sha256(path) == row["sha256"],
            "Portable distribution checksum mismatch",
        )
        require(
            any(
                check.get("archive") == path.name and check.get("sha256") == row["sha256"]
                for check in checks
            ),
            "Portable qualified bytes do not match the built distribution",
        )
        assets.append(path)
    for row in package["artifacts"]:
        path = qualified / "python-distribution-check" / Path(row["file"]).name
        require(
            not path.is_symlink() and sha256(path) == row["sha256"],
            "Python distribution checksum mismatch",
        )
        assets.append(path)
    require(
        len(assets) == 4 and len({path.name for path in assets}) == 4,
        "Expected four distinct, qualified distributions",
    )
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    marker = "## [" + __version__ + "]"
    require(marker in changelog, "Changelog has no entry for this version")
    section = changelog.split(marker, 1)[1].split("\n## ", 1)[0]
    output.mkdir(parents=True)
    for path in assets:
        shutil.copyfile(path, output / path.name)
    receipt = {
        "version": __version__,
        "product_version": __version__,
        "source_commit": commit,
        "workflow_run": run_url,
        "native_jobs": len(native),
        "native_results": native_results,
        "browser_engines": [
            {"engine": row["browser"], "version": row["browser_version"]} for row in browser
        ],
        "python_floor_build": "PASS",
        "dialog_fallback": "PASS",
        "extension_qualifications": extensions,
        "physical_tape_qualification": "NOT_PERFORMED",
        "authenticity": "Checksums detect changes; this release is not cryptographically signed.",
    }
    (output / "release-receipt.json").write_text(
        json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
    )
    with zipfile.ZipFile(
        output / "qualification-evidence.zip", "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for path in sorted(inputs.rglob("*")):
            if path.is_file() and path.suffix in (".json", ".log", ".png"):
                require(not path.is_symlink(), "Linked qualification input")
                archive.write(path, path.relative_to(inputs).as_posix())
    seal = "".join(sha256(path) + "  " + path.name + "\n" for path in sorted(output.iterdir()))
    (output / "SHA256SUMS").write_text(seal, encoding="ascii")
    notes = "# Archivist " + __version__ + section + "\n\n"
    notes += (
        "Qualified source commit: `"
        + commit
        + "`. [Complete workflow evidence]("
        + run_url
        + ").\n\n"
    )
    notes += "Downloads include portable ZIP/TAR.GZ, wheel, source distribution, SHA-256 checksums and qualification evidence. No PyPI publication is performed.\n"
    (ROOT / "release-notes.md").write_text(notes, encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-url", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.inputs, args.output, args.commit, args.run_url), indent=2))


if __name__ == "__main__":
    main()
