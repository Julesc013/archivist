"""Preserve and replay the editable project from a native handoff fixture."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import tempfile

from archivist import handoff
from archivist.application import Application
from archivist.util import canonical, hash_file, json_read, require
from scripts.qualified_operations import approved_call

PROJECT = "project.ap2"
TRANSCRIPT = "project-commands.json"
PLAN_FIELDS = ("id", "fingerprint", "state")
COUNTS = ("files", "directories", "logical_bytes", "packages", "exact_once")
POLICY = ("codec", "level", "minimum", "target", "maximum")
PACKAGE = (
    "id",
    "logical_id",
    "snapshot_id",
    "kind",
    "codec",
    "level",
    "file_count",
    "dir_count",
    "logical_bytes",
)


def _commands(plan_id):
    require(
        isinstance(plan_id, str) and re.fullmatch(r"plan-[0-9a-f]{16}", plan_id),
        "PROJECT_REPLAY",
        "Invalid fixture plan identity",
    )
    return [
        ["list", "sources"],
        ["list", "plans"],
        ["packages", plan_id, "--limit", "1", "--offset", "100"],
    ]


def _pick(row, keys):
    return {key: row[key] for key in keys}


def _transcript(sources, plans, page):
    (plan,) = plans
    (item,) = page["packages"]
    require(
        len(sources) == 2
        and plan["state"] == "READY"
        and plan["counts"]["exact_once"] is True
        and plan["counts"]["files"] == 120
        and page["plan"]["fingerprint"] == plan["fingerprint"]
        and page["total"] == plan["counts"]["packages"] > 100
        and page["limit"] == 1
        and page["offset"] == 100,
        "PROJECT_REPLAY",
        "Incomplete source, plan or package coverage",
    )
    rows = [
        sorted([_pick(row, ("id", "label")) for row in sources], key=lambda x: x["id"]),
        dict(
            _pick(plan, PLAN_FIELDS),
            counts=_pick(plan["counts"], COUNTS),
            policy=_pick(plan["policy"], POLICY),
        ),
        dict(_pick(page, ("offset", "limit", "total")), package=_pick(item, PACKAGE)),
    ]
    return [
        {"argv": argv, "exit": 0, "expected": row} for argv, row in zip(_commands(plan["id"]), rows)
    ]


def preserve(app, plan, output):
    """The original API supplies expected results independently of the CLI adapter."""
    project = output / PROJECT
    saved = approved_call(app, "export", {"output": str(project)})
    require(
        saved["readback"] is True
        and saved["contains_payload"] is False
        and saved["sha256"] == hash_file(project),
        "PROJECT_REPLAY",
        "Expected a checked project without payloads",
    )
    page = app.call("packages", {"plan_id": plan["id"], "limit": 1, "offset": 100})
    transcript = output / TRANSCRIPT
    transcript.write_bytes(canonical(_transcript(app.call("sources"), [plan], page)) + b"\n")
    return {
        "format": saved["format"],
        "plan_id": plan["id"],
        "plan_fingerprint": plan["fingerprint"],
        "packages": page["total"],
        "project_sha256": saved["sha256"],
        "transcript_sha256": hash_file(transcript),
    }


def membership_digest(path, exported, producer):
    """Match the producer's full ordered handoff after an offline AP2 import."""
    # The new export identifies the current host and version. Restore only
    # those two fields for the comparison. Keep every other byte of evidence,
    # including package boundaries, empty directories, node hashes and paths.
    header = dict(
        exported["header"],
        producer_host=producer["host"],
        producer_version=producer["product_version"],
    )
    digest = hashlib.sha256(canonical(header) + b"\n")
    checked = handoff.inspect(path, visitor=lambda row: digest.update(canonical(row) + b"\n"))
    require(
        checked["sha256"] == exported["sha256"]
        and checked["counts"] == producer["counts"]
        and digest.hexdigest() == producer["handoff_sha256"],
        "PROJECT_REPLAY",
        "The imported project's complete membership differs from the producer",
    )
    return digest.hexdigest()


def replay(directory, producer, cli):
    """Read the original graph on a new host. Never execute argv from a file."""
    receipt = producer["project"]
    directory = Path(directory).resolve()
    project, transcript = directory / PROJECT, directory / TRANSCRIPT
    commands = _commands(receipt["plan_id"])
    require(
        not project.is_symlink()
        and not transcript.is_symlink()
        and hash_file(project) == receipt["project_sha256"]
        and hash_file(transcript) == receipt["transcript_sha256"],
        "PROJECT_REPLAY",
        "The saved project or reference commands changed",
    )
    expected = json_read(transcript)
    with tempfile.TemporaryDirectory(prefix="archivist-project-replay-") as temp:
        base = Path(temp).resolve()
        work, imported = base / "control", base / "imported"
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        result = approved_call(app, "import", {"input": str(project), "output": str(imported)})
        require(
            result["state"] == "IMPORTED_UNBOUND"
            and result["project_format"] == receipt["format"]
            and result["source_sha256"] == receipt["project_sha256"]
            and result["contains_payload"] is False,
            "PROJECT_REPLAY",
            "Expected an unbound import of the original project",
        )
        sources, plans, page = [cli("--workspace", imported, *argv) for argv in commands]
        require(
            all(row["identity"].get("unbound") is True for row in sources),
            "PROJECT_REPLAY",
            "Imported source retained a local binding",
        )
        actual = _transcript(sources, plans, page)
        require(
            canonical(actual) == canonical(expected)
            and plans[0]["fingerprint"] == receipt["plan_fingerprint"]
            and page["total"] == receipt["packages"],
            "PROJECT_REPLAY",
            "Offline CLI results differ from the original plan",
        )
        reopened = Application(
            imported, workspace_approval=Application.review_workspace(imported)["approval"]
        )
        stream = base / "replayed.jsonl"
        exported = approved_call(
            reopened, "handoff_export", {"plan_id": receipt["plan_id"], "output": str(stream)}
        )
        membership = membership_digest(stream, exported, producer)
    require(
        not base.exists()
        and hash_file(project) == receipt["project_sha256"]
        and hash_file(transcript) == receipt["transcript_sha256"],
        "PROJECT_REPLAY",
        "Project changed or disposable import remained",
    )
    return {
        "state": "PASS",
        "project": receipt,
        "commands": len(commands),
        "sources_unbound": len(sources),
        "membership_sha256": membership,
    }
