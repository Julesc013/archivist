"""Standard-library distribution helpers shared by the qualification scripts."""

from __future__ import annotations

import math
from pathlib import Path, PurePosixPath
import shutil


def workspace_permission_evidence(report):
    """Require observed browser consent boundaries before tutorial/publication.

    These flags describe the real pending-workspace browser exercise. They do
    not claim physical write-blocking or storage-device identity replacement.
    """
    workflow = report.get("workspace_permission_workflow")
    expected = {
        "startup_created_workspace": False,
        "review_created_workspace": False,
        "path_edit_revoked_review": True,
        "explicit_confirmation_created_workspace": True,
        "unapproved_other_path_created": False,
    }
    if (
        not isinstance(workflow, dict)
        or workflow.get("status") != "PASS"
        or any(workflow.get(key) is not value for key, value in expected.items())
    ):
        raise ValueError(
            "Native browser workspace_permission_workflow evidence is incomplete or violates its boundary"
        )
    return workflow


def operation_details_evidence(report):
    """Validate passive details, actual browser copy handlers and bounded reflow.

    The controlled clipboard adapters and CSS viewport exercise are explicit;
    neither represents native clipboard permission UX or native browser zoom.
    """
    workflow = report.get("operation_details_workflow")
    expected = {
        "passive_no_task_submission": True,
        "source_payloads_unchanged": True,
        "workspace_authority_granted": False,
        "exact_command_copy": True,
        "redacted_summary_copy": True,
        "redacted_structured_copy": True,
        "clipboard_fallback_selectable": True,
        "stale_cached_revision_disables_command": True,
        "form_retained": True,
        "keyboard_focus_contained": True,
    }
    if (
        not isinstance(workflow, dict)
        or workflow.get("status") != "PASS"
        or any(workflow.get(key) is not value for key, value in expected.items())
        or not isinstance(workflow.get("clipboard_success_and_denial"), str)
        or "Controlled adapters" not in workflow["clipboard_success_and_denial"]
        or not isinstance(workflow.get("zoom_method"), str)
        or "Native browser zoom was not invoked or qualified" not in workflow["zoom_method"]
    ):
        raise ValueError(
            "Native browser operation_details_workflow evidence is incomplete or misstates its method"
        )
    geometries = workflow.get("geometries")
    required = {(1366, 768), (683, 384), (320, 700)}
    if not isinstance(geometries, list) or len(geometries) != len(required):
        raise ValueError("Operation details reflow evidence is incomplete")
    observed = set()
    for item in geometries:
        keys = (
            "width",
            "height",
            "left",
            "right",
            "top",
            "bottom",
            "body_scroll_width",
            "body_client_width",
            "page_scroll_width",
            "device_pixel_ratio",
        )
        if not isinstance(item, dict) or any(
            type(item.get(key)) not in (int, float) or not math.isfinite(item[key]) for key in keys
        ):
            raise ValueError("Operation details geometry is malformed")
        size = (item["width"], item["height"])
        if (
            size not in required
            or size in observed
            or not -1 <= item["left"] < item["right"] <= item["width"] + 1
            or not -1 <= item["top"] < item["bottom"] <= item["height"] + 1
            or item["page_scroll_width"] > item["width"] + 1
            or not 0 < item["body_scroll_width"] <= item["body_client_width"] + 1
            or item["device_pixel_ratio"] <= 0
        ):
            raise ValueError("Operation details reflow overflows or omits a required viewport")
        observed.add(size)
    contrasts = workflow.get("contrast_pairs")
    pairs = {
        (theme, foreground, background)
        for theme in ("light", "dark")
        for foreground, background in (
            [
                (fg, bg)
                for fg in ("ink", "muted", "danger", "warning", "good", "accent")
                for bg in ("surface", "bg")
            ]
            + [("accent-ink", "accent")]
        )
    }
    if not isinstance(contrasts, list) or len(contrasts) != len(pairs):
        raise ValueError("Operation details theme contrast evidence is incomplete")
    observed = set()
    for item in contrasts:
        if not isinstance(item, dict):
            raise ValueError("Operation details contrast is malformed")
        key = (item.get("theme"), item.get("foreground"), item.get("background"))
        ratio = item.get("ratio")
        if (
            key not in pairs
            or key in observed
            or type(ratio) not in (float, int)
            or not math.isfinite(ratio)
            or not 4.5 <= ratio <= 21.001
        ):
            raise ValueError("Operation details theme contrast is incomplete or below 4.5:1")
        observed.add(key)
    return workflow


def relative_name(name):
    """Accept one portable relative member name; never a drive or traversal."""
    value = name[:-1] if name.endswith("/") else name
    parts = value.split("/")
    if not value or "\\" in value or any(part in ("", ".", "..") or ":" in part for part in parts):
        raise ValueError("Unsafe archive member: " + repr(name))
    path = PurePosixPath(value)
    if path.is_absolute():
        raise ValueError("Absolute archive member")
    return path


def extract_plain_tar(archive, destination):
    """Extract only validated plain files/directories, including on Python 3.8.

    The caller supplies an owned, empty directory. No link, special object,
    duplicate, absolute path or pre-existing output can be followed/replaced.
    This avoids disabling newer tarfile extraction protections on old Python.
    """
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink() or any(root.iterdir()):
        raise ValueError("Extraction requires an empty owned directory")
    entries = []
    names = set()
    total = 0
    for member in archive:
        relative = relative_name(member.name)
        if relative in names or not (member.isfile() or member.isdir()):
            raise ValueError("Duplicate or unsupported TAR member")
        names.add(relative)
        total += member.size
        if len(names) > 10000 or total > 1024 * 1024 * 1024 or member.size < 0:
            raise ValueError("Distribution exceeds qualification extraction limits")
        entries.append((member, relative))
    for member, relative in entries:
        target = root.joinpath(*relative.parts)
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        stream = archive.extractfile(member)
        if stream is None:
            raise ValueError("Missing plain-file content")
        with stream, target.open("xb") as output:
            shutil.copyfileobj(stream, output, 1024 * 1024)
        if target.stat().st_size != member.size:
            raise ValueError("Truncated TAR member")
        target.chmod(member.mode & 0o755)
