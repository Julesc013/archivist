"""Pure, capability-aware arguments for the sealed recovery reader interface.

This module never opens or executes a supplied helper. Callers either provide a
catalogue they have already validated (or are about to publish), or receive an
explicitly unverified current-reader template. Argument arrays are not shell text.
"""

from __future__ import annotations

from pathlib import Path
import shlex

from . import recovery


KNOWN_CAPABILITIES = frozenset(recovery.HELPER_CAPABILITIES)


def commands(
    index=None,
    *,
    root="ARCHIVE_SET",
    helper=None,
    packages=None,
    complete=True,
    scratch=None,
    output=None,
):
    """Describe the exact reader selection without granting any write authority.

    ``None`` packages means all packages; an empty or truncated explicit
    selection is refused. ``available`` concerns the declared helper interface;
    ``runnable`` additionally requires every placeholder to have been resolved.
    Neither field authenticates an archive or promises current target readiness.
    """
    if not complete or packages == []:
        return {
            "available": False,
            "runnable": False,
            "reason": "Review the complete nonempty selection before generating commands",
        }
    known = isinstance(index, dict)
    capabilities = index.get("helper_capabilities", []) if known else []
    # A positive interface declaration survives unrelated future capabilities.
    # Infer the legacy interface only for declarations we understand completely.
    if known:
        try:
            recovery.format_features(index, "Archive")
        except recovery.RecoveryError as exc:
            return {"available": False, "runnable": False, "reason": str(exc)}
    if recovery.WRITE_APPROVAL_CAPABILITY not in capabilities and any(
        item not in KNOWN_CAPABILITIES for item in capabilities
    ):
        return {
            "available": False,
            "runnable": False,
            "reason": "The declared helper interface is unknown; retain its sealed documentation",
        }
    if known and packages is not None:
        missing = set(packages)
        for _ in recovery.take_references(index.get("packages", []), missing):
            pass
        if missing:
            return {
                "available": False,
                "runnable": False,
                "reason": "The complete selected package set is not present in this archive",
            }
    explicit = not known or recovery.WRITE_APPROVAL_CAPABILITY in capabilities
    root = str(root)
    helper = str(helper) if helper is not None else str(Path(root) / "RESTORE.py")
    verify = ["python", helper, root]
    if packages is not None:
        for ident in packages:
            verify.extend(["--package", ident])
    placeholders = ["ARCHIVE_SET"] if root == "ARCHIVE_SET" else []
    if explicit:
        verify.extend(
            ["--scratch", str(scratch) if scratch is not None else "EXISTING_SCRATCH_DIRECTORY"]
        )
        if scratch is None:
            placeholders.append("EXISTING_SCRATCH_DIRECTORY")
    restore = [*verify, "--to", str(output) if output is not None else "NEW_DIRECTORY"]
    if output is None:
        placeholders.append("NEW_DIRECTORY")
    return {
        "available": known,
        "runnable": known and not placeholders,
        "interface": "explicit-write-approval-v1" if explicit else "legacy-sealed-reader",
        "interface_verified": known,
        "verify_argv": verify,
        "restore_argv": restore,
        "placeholders": placeholders,
        "reason": None
        if known
        else "Unverified current-reader template: choose a validated archive before using it",
        "instruction": (
            "Replace every placeholder and select your Python executable. These are argument arrays, "
            "not shell commands. The new reader reviews scratch/output and requires interactive YES. "
            "No approval is included; sealed historical readers retain their documented interface."
        ),
    }


def guidance(index):
    """Current archive README/HTML share the same literal placeholder examples."""
    result = commands(index, root=".", helper="RESTORE.py")
    if not result["available"]:
        return result, None, None
    # These examples contain only code-owned literals; actual local paths are
    # exposed as argv elsewhere and use the qualified operation shell renderer.
    return result, shlex.join(result["verify_argv"]), shlex.join(result["restore_argv"])
