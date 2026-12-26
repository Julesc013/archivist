"""Human-readable, offline archive catalogue; no scripts or remote resources."""

from __future__ import annotations

import html
import os
from pathlib import Path

from . import recovery, recovery_commands
from .util import fsync_dir


def write_catalogue(root: Path, index: dict, *, output_root: Path | None = None) -> None:
    """Render the supplied set selection; callers seal the resulting file."""
    root = Path(root)
    output_root = root if output_root is None else Path(output_root)
    target = output_root / "ARCHIVE.html"
    temporary = output_root / "ARCHIVE.html.partial"

    def write_rows(out):
        profiles = set()
        parity = False
        for ref in index["packages"]:
            receipt = recovery.read_json(recovery.located(root, ref["receipt"]))
            profiles.add(receipt.get("preservation", "logical-files-v1"))
            parity = parity or bool(receipt.get("sidecars"))
            out.write(package_row(ref, receipt))
        return profiles, parity

    with temporary.open("w", encoding="utf-8", newline="\n") as out:
        _render(out, index, write_rows)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, target)
    fsync_dir(output_root)


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def package_row(ref, receipt):
    """Use identical escaping for measured allocation and published HTML."""
    return (
        "<tr><td><code>"
        + esc(ref["package_id"])
        + "</code><br>"
        + esc(receipt.get("member_count", 0))
        + " members</td>"
        + "<td><code>"
        + esc(receipt["artifact"])
        + "</code><br>"
        + esc(receipt["artifact_bytes"])
        + " / "
        + esc(receipt["logical_bytes"])
        + " B</td><td><code>"
        + esc(receipt["artifact_sha256"])
        + "</code></td></tr>"
    )


class _ByteCount:
    def __init__(self):
        self.size = 0

    def write(self, text):
        self.size += len(text.encode("utf-8"))


def frame_bytes(index):
    """Size the common HTML around the rows of a validated uniform-profile set."""
    out = _ByteCount()
    profile = index.get("preservation", recovery.BASE_PROFILE)
    _render(out, index, lambda _: ({profile}, bool(index.get("parity_percent"))))
    return out.size


def _render(out, index, write_rows):
    out.write("""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Archive catalogue</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:1100px;margin:40px auto;padding:0 20px;color:#17252b;background:#fafbf8}h1{font-size:2rem}table{width:100%;border-collapse:collapse}th,td{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #bdc9c7;overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere}code{overflow-wrap:anywhere;font-size:.86em}main{min-width:0}table{table-layout:fixed}a{overflow-wrap:anywhere}.scope{padding:12px;border-left:5px solid #356962;background:#eaf2ed}.small{font-size:.9em}a{color:#195950}@media print{body{margin:0;max-width:none}tr{break-inside:avoid}}</style>
<main><h1>Archive catalogue</h1>
<p>This page describes the accompanying archive set. It works offline and contains no JavaScript.</p>
""")
    out.write(
        '<p class="scope"><strong>Set scope: '
        + esc(index.get("scope", "UNSPECIFIED"))
        + "</strong><br>"
    )
    out.write(
        esc(len(index["packages"]))
        + " packages present; "
        + esc(index.get("planned_packages", "unknown"))
        + " planned.</p>"
    )
    if index.get("publication") == "exclusive-copy-v1":
        out.write(
            '<p class="scope"><strong>LTFS publication requires a valid COMMIT.json.</strong> '
            "This static page cannot determine whether copying finished. Run RESTORE.py to check "
            "the commit, ownership, replica receipt, catalogue and payloads before relying on this set. "
            "Keep COPY.json, REPLICA.json and COMMIT.json with the recovery kit.</p>"
        )
    out.write(
        "<p><strong>Plan:</strong> <code>" + esc(index.get("plan_id", "unknown")) + "</code><br>"
    )
    out.write(
        "<strong>Build:</strong> <code>" + esc(index.get("build_id", "unknown")) + "</code></p>"
    )
    out.write(
        "<h2>Verify and recover</h2><p>Current Archivist readers support Python 3.8 or newer; a preserved older reader keeps its documented requirement. Run these commands from this folder. Install the zstd command when .tar.zst payloads are present.</p>"
    )
    commands, verify_command, restore_command = recovery_commands.guidance(index)
    if commands["available"]:
        out.write(
            "<pre><code>" + esc(verify_command) + "\n" + esc(restore_command) + "</code></pre>"
        )
    else:
        out.write("<p>" + esc(commands["reason"]) + "</p>")
    if commands.get("interface") == recovery.WRITE_APPROVAL_CAPABILITY:
        out.write(
            "<p>Replace every placeholder with your chosen path. Scratch must already exist "
            "on ordinary local storage and be separate from both this archive and restored "
            "output: neither may contain the other. Verification also writes temporary "
            "indexes there. Review the locations and type YES at the reader's prompt. "
            "No approval is supplied by this example.</p>"
        )
    out.write(
        "<p>The output directory must be new. Use the included helper's --help and retain its sealed bytes. Keep ARCHIVE.json, SHA256SUMS, RESTORE.py, package receipts, manifests and payloads together. A payload package and its source directory-metadata packages form the full metadata-preserving recovery selection.</p>"
    )
    out.write(
        "<p>Successful verification checks the selected bytes against the supplied checksums. Checksums do not authenticate an archive whose catalogue and checksums were replaced together. Immediate readback does not establish offline tape readability.</p>"
    )
    out.write("<h2>Sources</h2><ul>")
    for source in index.get("sources", []):
        out.write(
            "<li>"
            + esc(source.get("label", "Source"))
            + " — restore prefix <code>"
            + esc(source.get("namespace", ""))
            + "</code></li>"
        )
    out.write(
        "</ul><h2>Packages</h2><table><thead><tr><th>Package</th><th>Payload / logical bytes</th><th>Encoded SHA-256</th></tr></thead><tbody>"
    )
    profiles, parity = write_rows(out)
    out.write(
        "</tbody></table><h2>Preservation boundary</h2><p>The baseline preserves ordinary files, recorded paths, empty directories, modification times and ordinary modes. Native forks or named streams require their declared preservation profile. ACLs, ownership, EFS keys, link relationships, sparse allocation and complete filesystem images remain outside these profiles.</p>"
    )
    out.write(
        "<p>Preservation profiles: <code>" + esc(", ".join(sorted(profiles))) + "</code>.</p>"
    )
    if "posix-user-xattrs-v1" in profiles:
        out.write(
            "<p>Selected packages preserve bounded user.* extended attributes in PAX headers and manifests. "
            "Restoration requires a filesystem with compatible xattr support, or an explicit "
            "--discard-xattrs decision that reports metadata loss. Excluded namespaces are recorded.</p>"
        )
    if profiles.intersection(recovery.NATIVE_PROFILES):
        out.write(
            "<p>Selected native profiles preserve Apple forks or Windows named data streams "
            "in native-streams.bin and their checked manifests. The default --native-metadata "
            "native requires matching OS/filesystem APIs. Choose portable for ordinary "
            "binary/JSON sidecars on another host, or discard to explicitly report metadata "
            "loss. Ordinary TAR extraction alone does not recover these native objects.</p>"
        )
    if parity:
        out.write(
            "<p>PAR2 sidecars provide optional repair data for payloads and manifests. Keep every declared "
            "sidecar, run par2 verify before repair, and repeat RESTORE.py verification after any repair.</p>"
        )
    out.write(
        "<p>Source consistency is recorded in ARCHIVE.json. Live reads are checked per file; only sources "
        "explicitly bound to a verified filesystem snapshot have snapshot evidence. Filesystem snapshots "
        "do not by themselves establish application consistency.</p>"
    )
    out.write(
        '<p class="small">ARCHIVE.json is the machine-readable catalogue. Compressed JSONL manifests list individual members. This HTML page is a convenience view of the same selected set.</p></main></html>\n'
    )
