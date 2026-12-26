"""Independent expectations for the fixed Linux field reproduction."""

from __future__ import annotations

# Field, supplied value, observed bytes, errors, issues. The sparse-size notice
# is expected. Timestamp range errors must leave the file in the observation.
CASES = (
    ("sparse_size", 10**12, 10**12, 0, 1),
    ("native_mtime", 10**19, 1, 1, 1),
    ("st_mtime_ns", -(2**63), 1, 0, 0),
    ("st_mtime_ns", 2**63 - 1, 1, 0, 0),
    ("st_mtime_ns", -(2**63) - 1, 1, 1, 1),
    ("st_mtime_ns", 2**63, 1, 1, 1),
    ("st_ctime_ns", -11644473600000000000, 1, 1, 1),
    ("st_ino", 2**127, 1, 0, 0),
    ("st_dev", 2**80, 1, 0, 0),
    ("efu_time", 1, 1, 1, 1),
)


def check_field(row, commit):
    """A historical overflow or manual merge is useful evidence but fails this gate."""
    events = row.get("events")
    if not (
        row.get("source_dirty") is False
        and isinstance(events, list)
        and len(events) == len(CASES) + 3
        and all(isinstance(item, dict) for item in events)
    ):
        raise ValueError("Incomplete field reproduction or modified checkout")
    runtime, *cases, plan, transfer = events
    if not (
        runtime.get("event") == "runtime"
        and runtime.get("source") == commit
        and str(runtime.get("system")).startswith("Linux-")
        and runtime.get("python")
        and runtime.get("sqlite")
    ):
        raise ValueError("Missing or mismatched field runtime")
    for case, expected in zip(cases, CASES):
        numbers = [case.get(k) for k in ("value", "observed", "errors", "issues")]
        if not (
            case.get("event") == "scan"
            and all(type(n) is int for n in numbers)
            and (case.get("field"), *numbers) == expected
            and case.get("state") == ("REVIEW" if expected[-1] else "COMPLETE")
        ):
            raise ValueError("Unexpected field observation for " + expected[0])

    packages = plan.get("packages")
    if not (
        plan.get("event") == "plan"
        and plan.get("exact_once") is True
        and isinstance(packages, list)
        and len(packages) == 3
        and all(
            isinstance(p, list) and len(p) == 6 and type(p[3]) is int and type(p[4]) is int
            for p in packages
        )
        and {(p[2], p[3], p[4]) for p in packages}
        == {("READY", 73, 342700000), ("READY", 299, 136620088), ("METADATA", 0, 0)}
    ):
        raise ValueError("Unexpected field grouping or manual intervention")
    if transfer != dict(
        event="transfer",
        build="COMPLETE",
        readback="COPY_READBACK",
        verify="CONTENTS_VERIFIED",
        matched_files=372,
        matched_subdirectories=3,
        logical=479320088,
    ):
        raise ValueError("Incomplete field transfer or restore")
