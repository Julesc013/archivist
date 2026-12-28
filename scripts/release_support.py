"""Standard-library distribution helpers shared by the qualification scripts."""

from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path, PurePosixPath
import shutil


# Fixed inputs for the first cross-version rehearsal. Compare the ZIP
# before extraction and the installed inventory and reader independently.
BETA1_ZIP = "93ba7e3f8081fdd9c0041e7cffbc23736278bb801058f9f00a7907e4e41eb47b"
BETA1_INSTALL = "532f7c8d8371fe4973199f6585360de0fea3a7937a49dc93d022564ec4f0edcc"
BETA1_READER = "8a38b25ab4a23da5d1f9b4b13f5620036718fd25a62da17f4a13d26de5e45cf2"


STARTUP_CASES = (
    ("system", "light", 830, 860),
    ("system", "dark", 830, 860),
    ("light", "dark", 320, 700),
    ("dark", "light", 320, 700),
    ("dark", "light", 683, 384),
    ("light", "dark", 1680, 1050),
    ("dark", "light", 830, 860),
)
STARTUP_CONTROLS = (
    "#workspace-title",
    "#workspace-approval-path",
    "#startup-appearance",
    "#workspace-source-protection > summary",
    "#workspace-protected-sources",
    "#workspace-protected-sources::placeholder",
    "#workspace-approval-review",
    "#workspace-approval-accept",
    "#workspace-approval-state",
)
REVIEW_CONTROLS = (
    "#workspace-approval-report h3",
    "#workspace-approval-report .path",
    "#workspace-approval-report summary",
    "#workspace-approval-accept",
)


def require_ci_revision(revision):
    """A display commit strips the dirty flag. Compare the complete source stamp."""
    expected = os.environ.get("GITHUB_SHA")
    if expected and revision != expected:
        raise ValueError("Build checkout differs from the requested CI commit")


def native_zoom_evidence(row):
    """Require a real browser zoom transition independent of density and pinch."""

    def viewport(value):
        return (
            isinstance(value, dict)
            and type(value.get("width")) is int
            and value["width"] > 0
            and type(value.get("ratio")) in (int, float)
            and value["ratio"] > 0
        )

    if not isinstance(row, dict):
        raise ValueError("Missing portable desktop native zoom evidence")
    before, after, steps = row.get("before"), row.get("after"), row.get("keyboard")
    if not (
        type(row.get("initial")) in (int, float)
        and row["initial"] == 1
        and row.get("actual") == 2
        and type(row.get("pinch")) in (int, float)
        and row["pinch"] == 1
        and viewport(before)
        and viewport(after)
        and abs(2 * before["ratio"] - after["ratio"]) < 0.01
        and abs(2 * after["width"] - before["width"]) <= 2
        and type(after.get("scroll")) is int
        and 0 < after["scroll"] <= after["width"] + 1
        and row.get("focus_returned") is True
        and row.get("accessible_review") is True
        and isinstance(steps, dict)
        and all(type(steps.get(k)) is int and steps[k] > 0 for k in ("scan", "cancel"))
    ):
        raise ValueError("Invalid portable desktop native zoom evidence")


def usability_evidence(workflow):
    """Reject absent/failed rendered-control evidence and incomplete first use."""

    def check(condition, reason):
        if not condition:
            raise ValueError("Native browser usability_workflow: " + reason)

    def luminance(color):
        check(
            isinstance(color, list)
            and len(color) == 3
            and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 255 for v in color),
            "invalid rendered RGB evidence",
        )
        values = [v / 255 for v in color]
        linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
        return sum(a * b for a, b in zip(linear, (0.2126, 0.7152, 0.0722)))

    def colors(rows, expected):
        check(
            isinstance(rows, list)
            and len(rows) == len(expected)
            and all(isinstance(row, dict) for row in rows)
            and [row.get("selector") for row in rows] == list(expected),
            "missing or duplicate rendered control measurements",
        )
        for row in rows:
            a, b = sorted((luminance(row.get("foreground")), luminance(row.get("background"))))
            ratio = row.get("ratio")
            check(
                type(ratio) in (int, float)
                and math.isfinite(ratio)
                and ratio >= 4.5
                and abs(ratio - ((b + 0.05) / (a + 0.05))) <= 0.001,
                "rendered text contrast below 4.5:1 or inconsistent with measured colors",
            )

    check(isinstance(workflow, dict) and workflow.get("status") == "PASS", "not completed")
    cases = workflow.get("startup_cases")
    check(
        isinstance(cases, list) and len(cases) == len(STARTUP_CASES), "missing viewport/theme cases"
    )
    for row, (preference, system, width, height) in zip(cases, STARTUP_CASES):
        check(
            isinstance(row, dict)
            and (row.get("preference"), row.get("system"), row.get("width"), row.get("height"))
            == (preference, system, width, height)
            and type(row.get("scroll_width")) is int
            and 0 < row["scroll_width"] <= width + 1
            and row.get("scheme") == (system if preference == "system" else preference)
            and all(
                row.get(key) is True
                for key in ("focus_outline", "approval_reachable", "workspace_absent_after_review")
            ),
            "startup case has wrong theme, unsafe approval or inaccessible layout",
        )
        colors(row.get("initial"), STARTUP_CONTROLS)
        colors(row.get("reviewed"), REVIEW_CONTROLS)
    first = workflow.get("first_use")
    check(
        isinstance(first, dict) and first.get("status") == "PASS",
        "first archive workflow not completed",
    )
    required = {
        "viewport": [830, 860],
        "appearance": "dark",
        "build_state": "COMPLETE",
        "copy_state": "COPY_READBACK",
        "restore_state": "RESTORED_VERIFIED",
        "physical_tape_qualification": "NOT_PERFORMED",
    }
    check(all(first.get(key) == val for key, val in required.items()), "first-use state or scope")
    flags = (
        "empty_state_actions",
        "missing_path_error_visible",
        "empty_directory_restored",
        "source_bytes_unchanged",
        "staging_retained",
        "archive_verification_visible",
        "new_outputs_absent_before_confirmation",
    )
    check(all(first.get(key) is True for key in flags), "first-use behavior or write boundary")
    expected_digests = {
        "sample.txt": hashlib.sha256(b"Archivist first-use smoke\n").hexdigest(),
        "資料.bin": hashlib.sha256(bytes(range(256))).hexdigest(),
    }
    check(
        first.get("source_files") == expected_digests == first.get("restored_files"),
        "restored bytes differ",
    )
    colors(first.get("error_colors"), ("#dialog-error", "#dialog-submit"))
    layout = first.get("dialog_layout")
    check(isinstance(layout, list) and len(layout) == 2, "missing confirmation layout measurements")
    for row, dimensions in zip(layout, ((830, 860), (390, 700))):
        check(
            isinstance(row, dict)
            and (row.get("width"), row.get("height")) == dimensions
            and row.get("confirmation_visible_and_uncovered") is True,
            "confirmation control covered or wrong viewport",
        )
        colors(row.get("colors"), ("#dialog-title", "#dialog-submit", "#dialog-cancel"))
    return workflow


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
        "task_draft_visible": True,
        "task_inspector_nonmodal": True,
        "inspector_focus_return": True,
        "edited_draft_permanently_stales_copy": True,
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
    required = {
        (1366, 768),
        (683, 384),
        (320, 700),
        (390, 700),
        (480, 600),
        (768, 860),
        (1024, 700),
        (1280, 800),
        (1920, 1080),
        (2560, 1200),
    }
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
            "draft_scroll_width",
            "draft_client_width",
            "task_content_height",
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
            or not 0 < item["draft_scroll_width"] <= item["draft_client_width"] + 1
            or item.get("layout") != ("split" if item["width"] >= 1050 else "stacked")
            or item.get("back_reachable") is not True
            or item["task_content_height"] <= 0
            or (item["height"] >= 640 and item["task_content_height"] < 160)
            or item["device_pixel_ratio"] <= 0
        ):
            raise ValueError("Operation details reflow overflows or omits a required viewport")
        observed.add(size)
    scaled = workflow.get("text_scale_layout")
    if (
        not isinstance(scaled, list)
        or len(scaled) != 3
        or workflow.get("text_scale_method")
        != "Actual CSS root-font resizing, not native browser zoom"
    ):
        raise ValueError("Operation details text scaling evidence missing")
    for percent, row in zip((100, 150, 200), scaled):
        if (
            not isinstance(row, dict)
            or row.get("percent") != percent
            or row.get("back_reachable") is not True
            or any(
                type(row.get(key)) not in (int, float)
                or not math.isfinite(row[key])
                or row[key] <= 0
                for key in (
                    "font_px",
                    "page_width",
                    "document_width",
                    "draft_width",
                    "draft_scroll_width",
                    "inspector_width",
                    "inspector_scroll_width",
                )
            )
            or row["document_width"] > row["page_width"] + 1
            or row["draft_scroll_width"] > row["draft_width"] + 1
            or row["inspector_scroll_width"] > row["inspector_width"] + 1
            or abs(row["font_px"] - scaled[0]["font_px"] * percent / 100) > 0.25
        ):
            raise ValueError("Operation details text resizing overflow or unobserved scaling")
    forced = workflow.get("forced_color_layout")
    if not isinstance(forced, dict) or forced.get("state") not in ("PASS", "NOT_SUPPORTED"):
        raise ValueError("Operation details forced-color observation missing")
    if forced["state"] == "PASS":
        measured = forced.get("contrast")
        if (
            forced.get("focus_outline") is not True
            or not isinstance(measured, list)
            or len(measured) != 3
            or {row.get("selector") for row in measured}
            != {"#dialog-title", "#dialog-cancel", "#task-inspector-title"}
            or any(
                type(row.get("ratio")) not in (int, float)
                or not math.isfinite(row["ratio"])
                or row["ratio"] < 4.5
                for row in measured
            )
        ):
            raise ValueError("Operation details forced-color focus or contrast failed")
    if report.get("browser") == "chromium" and forced["state"] != "PASS":
        raise ValueError("Chromium forced colors were not observed")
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
