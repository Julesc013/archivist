#!/usr/bin/env python3
"""Build an offline screenshot tutorial from exact-source browser qualification.

Consumes the real check_gui.py report and its hash-bound PNG screenshots. A
failed, dirty, differently sourced or incomplete run cannot become a release
tutorial. No application, browser, network or third-party package is required.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
from pathlib import Path
import re
import struct
import zipfile

if __package__:
    from .release_support import (
        operation_details_evidence,
        usability_evidence,
        workspace_permission_evidence,
    )
else:
    from release_support import (
        operation_details_evidence,
        usability_evidence,
        workspace_permission_evidence,
    )


WORKFLOWS = (
    "workspace_permission_workflow",
    "usability_workflow",
    "operation_details_workflow",
    "settings_workflow",
    "durable_jobs_workflow",
    "source_observation_workflow",
    "multi_source_staging",
    "staging_reconnect",
    "media_copy_handoff",
    "staging_pool_workflow",
    "collection_restore_workflow",
    "mixed_media_workflow",
    "external_artifacts_workflow",
    "media_attachment_workflow",
    "transport_workflow",
    "native_controls_workflow",
    "retention_workflow",
    "live_jobs_workflow",
    "request_recovery_workflow",
    "diagnostics_workflow",
    "native_metadata_workflow",
    "ltfs_lifecycle_workflow",
    "archive_fleet_workflow",
    "history_maintenance_workflow",
)
REQUIRED_IMAGES = {
    "tutorial-00-workspace-permission.png",
    "tutorial-01-settings.png",
    "tutorial-02-jobs.png",
    "tutorial-03-sources.png",
    "tutorial-04-plan.png",
    "tutorial-05-archive.png",
    "tutorial-06-recover.png",
    "tutorial-07-mixed-media.png",
    "tutorial-08-build-review.png",
    "tutorial-09-copy-review.png",
    "tutorial-10-copy-readback.png",
    "tutorial-11-pool-members.png",
    "tutorial-12-pool-review.png",
    "tutorial-13-reservations.png",
    "tutorial-14-register-existing.png",
    "tutorial-15-attachment-history.png",
    "tutorial-16-collection-review.png",
    "tutorial-17-collection-waiting.png",
    "tutorial-18-collection-complete.png",
    "staging-reconnect-review.png",
    "tutorial-19-transport-review.png",
    "tutorial-20-transport-inspection.png",
    "tutorial-21-transport-recovery.png",
    "tutorial-22-retention-boundary.png",
    "tutorial-24-scoped-reset.png",
    "tutorial-25-diagnostics-preview.png",
    "tutorial-26-diagnostics-export.png",
    "tutorial-27-native-metadata-policy.png",
    "tutorial-28-ltfs-lifecycle.png",
    "tutorial-29-offline-catalogue.png",
    "tutorial-30-batch-review.png",
    "tutorial-31-batch-complete.png",
    "tutorial-32-history-compaction.png",
    "tutorial-33-operation-details.png",
    "tutorial-34-operation-details-narrow.png",
    "tutorial-35-operation-copy-review.png",
}
MAX_REPORT_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 96 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"


def read_bounded(path, maximum):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        raise ValueError("Expected a bounded regular evidence file: " + str(path))
    with path.open("rb") as stream:
        value = stream.read(maximum + 1)
    if len(value) > maximum:
        raise ValueError("Evidence file exceeded its size bound")
    return value


def load_evidence(input_directory, source_commit):
    """Read and verify an exact-source report and every original screenshot.

    This is also the release gate for every browser path, including the dialog
    fallback. It performs no writes, so bad evidence cannot create release assets.
    """
    root = Path(input_directory)
    if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("Supply the exact 40-character qualified source commit")
    raw_report = read_bounded(root / "gui-validation.json", MAX_REPORT_BYTES)

    def unique_fields(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate tutorial evidence field: " + key)
            value[key] = item
        return value

    report = json.loads(raw_report, object_pairs_hook=unique_fields)
    if not isinstance(report, dict):
        raise ValueError("Tutorial requires a browser report object")
    if report.get("status") != "PASS" or report.get("failure"):
        raise ValueError("Tutorial requires a successful browser qualification")
    if report.get("source_commit") != source_commit or report.get("source_dirty") is not False:
        raise ValueError("Tutorial requires the exact clean qualified source")
    if report.get("javascript_errors") != []:
        raise ValueError("Tutorial requires a browser run with no JavaScript errors")
    for key in WORKFLOWS:
        if not isinstance(report.get(key), dict) or report[key].get("status") != "PASS":
            raise ValueError("Missing passing browser workflow: " + key)
    workspace_permission_evidence(report)
    usability_evidence(report.get("usability_workflow"))
    operation_details_evidence(report)
    images = report.get("screenshots")
    if not isinstance(images, list) or not len(REQUIRED_IMAGES) <= len(images) <= 64:
        raise ValueError("Tutorial requires a bounded complete screenshot inventory")
    seen, image_records, total = set(), [], 0
    for item in images:
        if not isinstance(item, dict):
            raise ValueError("Screenshot inventory must contain records")
        filename = item.get("file", "")
        if (
            not isinstance(filename, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.png", filename)
            or filename in seen
        ):
            raise ValueError("Unsafe or duplicate screenshot name")
        seen.add(filename)
        raw = read_bounded(root / filename, MAX_IMAGE_BYTES)
        total += len(raw)
        if total > MAX_TOTAL_IMAGE_BYTES:
            raise ValueError("Screenshot inventory exceeds its total byte bound")
        digest = hashlib.sha256(raw).hexdigest()
        if digest != item.get("sha256"):
            raise ValueError("Screenshot digest differs: " + filename)
        if len(raw) < 33 or raw[:8] != PNG or raw[12:16] != b"IHDR":
            raise ValueError("Screenshot is not a PNG with dimensions")
        width, height = struct.unpack(">II", raw[16:24])
        if not 100 <= width <= 10000 or not 100 <= height <= 100000:
            raise ValueError("Screenshot dimensions are outside tutorial limits")
        title, explanation = item.get("title"), item.get("explanation")
        if not isinstance(title, str) or not 1 <= len(title) <= 200:
            raise ValueError("Screenshot needs a bounded title")
        if not isinstance(explanation, str) or not 1 <= len(explanation) <= 2000:
            raise ValueError("Screenshot needs a bounded operator explanation")
        image_records.append(({**item, "bytes": len(raw), "width": width, "height": height}, raw))
    if not REQUIRED_IMAGES <= seen:
        raise ValueError(
            "Missing required tutorial screenshots: " + ", ".join(sorted(REQUIRED_IMAGES - seen))
        )
    return report, raw_report, image_records


def build(input_directory, output, source_commit):
    report, raw_report, images = load_evidence(input_directory, source_commit)
    output = Path(output)
    sections, contents, image_records = [], [], []
    for number, (item, raw) in enumerate(images, 1):
        filename, width, height = item["file"], item["width"], item["height"]
        title, explanation = item["title"], item["explanation"]
        title, explanation = html.escape(title), html.escape(explanation)
        contents.append('<li><a href="#step-{}">{}</a></li>'.format(number, title))
        sections.append(
            '<section id="step-{n}"><p class="step">STEP {n:02d}</p><h2>{title}</h2>'
            '<p>{explanation}</p><figure><img loading="lazy" width="{width}" height="{height}" '
            'alt="Actual Archivist interface: {title}" src="data:image/png;base64,{image}">'
            "<figcaption>Recorded application screenshot · {filename}</figcaption></figure></section>".format(
                n=number,
                title=title,
                explanation=explanation,
                width=width,
                height=height,
                image=base64.b64encode(raw).decode("ascii"),
                filename=html.escape(filename),
            )
        )
        image_records.append(item)
    version = html.escape(str(report.get("product_version", "unrecorded")))
    browser = html.escape(str(report.get("browser", "unrecorded")))
    browser_version = html.escape(str(report.get("browser_version", "unrecorded")))
    style = """
html{color-scheme:light;scroll-behavior:smooth}body{margin:0;background:#f1f4f8;color:#192b40;font:16px/1.65 system-ui,Segoe UI,Arial,sans-serif}main{max-width:1100px;margin:auto;padding:32px 28px 80px}header{background:#112f4e;color:#fff;border-radius:14px;padding:32px}header p{max-width:76ch}h1{font-size:34px;line-height:1.2;margin:8px 0 18px}h2{font-size:25px;margin:2px 0 16px}a{color:#1260ad}header a{color:#b9ddff}.eyebrow,.step{font-size:12px;letter-spacing:.1em;font-weight:700}.summary,nav,section,.provenance{margin-top:28px;background:#fff;border:1px solid #d5dee9;border-radius:10px;padding:25px}.step{color:#1260ad;margin:0}.note{border-left:4px solid #c38518;padding:10px 18px;background:#fff7e8}nav ol{columns:2;column-gap:30px;padding-left:23px}nav li{break-inside:avoid;margin:6px 0}figure{margin:24px 0 0}img{display:block;width:100%;height:auto;border:1px solid #b7c5d7;border-radius:6px}figcaption{font-size:12px;color:#586b82;margin-top:8px;overflow-wrap:anywhere}code{font-family:Consolas,monospace;overflow-wrap:anywhere}table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid #d5dee9;vertical-align:top}.provenance p{overflow-wrap:anywhere}details{margin-top:18px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}@media(max-width:700px){main{padding:16px 12px 50px}header,.summary,nav,section,.provenance{padding:18px}h1{font-size:27px}h2{font-size:22px}nav ol{columns:1}}@media print{body{background:#fff}main{max-width:none;padding:0}section{break-before:page}nav{display:none}a{color:inherit}img{max-height:80vh;object-fit:contain;object-position:top}}
"""
    document = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>Archivist {version} — operator walkthrough</title><style>{style}</style></head><body><main>
<header><p class="eyebrow">ARCHIVIST · VERIFIED SOFTWARE WORKFLOW</p><h1>From source disks to independent recovery</h1><p>Actual application screenshots from one successful browser qualification. Follow the shared workflow for workspace permission, settings, durable jobs, sources, plans, staging, copies and collection recovery.</p><p>Version {version} · {browser} {browser_version}<br>Qualified source <a href="https://github.com/Julesc013/archivist/commit/{commit}">{commit}</a></p></header>
<div class="summary"><h2>Before the first collection</h2><p>Select and approve the local control workspace before its first database or job-journal write. Workspace review is read-only; changing the path invalidates that review. Keep source roots, the evidence workspace, staging directories, replica destinations, recovery scratch and restoration output separate.</p><p>Register each intended destination through its own review, choose native or observed capacity with an explicit reserve, and approve each copy or restore operation against its current storage identity. Source and archive inputs remain read-only to Archivist. These scoped permissions do not change operating-system or hardware write protection. Complete a small recovery pilot before committing a large collection.</p><p>Use the paths and IDs returned by your own installation. Screenshots use small synthetic sources and temporary directories. Copying the illustrated paths would not select your disks.</p><p class="note">The fixture uses ordinary mounted temporary directories on the recorded test host. It does not qualify physical tape, separate hardware failure domains, device power loss or tape streaming. LTFS and raw device capabilities retain their documented experimental boundaries.</p><table><thead><tr><th>Operator intent</th><th>Shared behavior</th></tr></thead><tbody><tr><td>Choose writable storage</td><td>Review the exact workspace or operation target before confirming. No permanent disk unlock is stored; edited paths or changed identities require a new review.</td></tr><tr><td>Use several staging disks</td><td>Create a pool, review complete-package placements and shared free space, then confirm. Retained staging does not silently evict archives.</td></tr><tr><td>Stop or lose a service</td><td>Inspect the durable job and attempts. Pause/cancel are requests until the worker stops; recovery review does not blindly replay an uncertain device write.</td></tr><tr><td>Recover one medium at a time</td><td>Keep the owned session path. Continue with the next available archive set; the final output is published only when selected package coverage is complete.</td></tr></tbody></table></div>
<nav aria-label="Tutorial stages"><h2>Walkthrough</h2><ol>{contents}</ol></nav>{sections}
<div class="provenance"><h2>Evidence and boundaries</h2><p>This document embeds the original screenshot bytes. The accompanying <code>gui-validation.json</code> and <code>tutorial-evidence.json</code> identify the source, browser, runtime, per-workflow outcomes and SHA-256 of each image. <code>SHA256SUMS</code> seals the files in this tutorial package.</p><p>Each image records its capture target and treatment. Focused panel captures may temporarily hide the surrounding sticky navigation and fixed activity dock to prevent them covering long panel content. The capture preserves the live panel's content and layout, restores the surrounding controls afterward and performs no image editing. Dialog and viewport captures retain their surrounding interface normally.</p><p>A screenshot explains the operator view; successful byte comparisons, interruption tests and backend qualification provide the corresponding behavior evidence. Checksums establish consistency with this report, not a cryptographic signing identity.</p><details><summary>Recorded environment</summary><pre>{environment}</pre></details></div></main></body></html>""".format(
        version=version,
        browser=browser,
        browser_version=browser_version,
        commit=source_commit,
        style=style,
        contents="".join(contents),
        sections="".join(sections),
        environment=html.escape(
            json.dumps(
                {
                    key: report.get(key)
                    for key in (
                        "source_commit",
                        "source_dirty",
                        "browser",
                        "browser_version",
                        "playwright_version",
                        "python",
                        "platform",
                        "forced_dialog_fallback",
                        "parity_percent",
                        "user_xattrs_requested",
                        "method",
                    )
                },
                indent=2,
            )
        ),
    ).encode("utf-8")
    evidence = {
        "format": "ArchivistScreenshotTutorial/1",
        "source_commit": source_commit,
        "browser_report_sha256": hashlib.sha256(raw_report).hexdigest(),
        "screenshots": image_records,
        "workflow_results": {key: report[key] for key in WORKFLOWS},
        "physical_hardware_qualified": False,
    }
    files = {
        "archivist-tutorial.html": document,
        "gui-validation.json": raw_report,
        "tutorial-evidence.json": json.dumps(evidence, indent=2).encode("utf-8") + b"\n",
        "README.txt": (
            "Archivist operator walkthrough\n\nOpen archivist-tutorial.html in a browser. "
            "It is self-contained: no server, JavaScript, network access or external images are required.\n"
            "All screenshots come from the successful clean source qualification at "
            + source_commit
            + ".\n"
            "Physical tape and hardware durability are not qualified by this software fixture.\n"
        ).encode("utf-8"),
    }
    files["SHA256SUMS"] = "".join(
        hashlib.sha256(value).hexdigest() + "  " + name + "\n"
        for name, value in sorted(files.items())
    ).encode("ascii")
    if output.suffix != ".zip":
        raise ValueError("Tutorial output must be a new .zip file")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        with zipfile.ZipFile(
            stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for name, value in sorted(files.items()):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, value)
    return {
        "path": str(output),
        "source_commit": source_commit,
        "browser_report_sha256": hashlib.sha256(raw_report).hexdigest(),
        "screenshots": len(images),
        "bytes": output.stat().st_size,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        required=True,
        help="Directory containing gui-validation.json and its screenshots",
    )
    parser.add_argument("--output", required=True, help="New .zip artifact filename")
    parser.add_argument("--source-commit", required=True, help="Exact qualified source SHA")
    args = parser.parse_args()
    print(json.dumps(build(args.input, args.output, args.source_commit), indent=2))


if __name__ == "__main__":
    main()
