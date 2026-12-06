"""Shared classification of explicitly observed test invariants.

A test name alone cannot establish that the intended assertion failed. The
qualification runner and release preparer use the same conservative decision.
"""

FORMAT = "ArchivistAdversarialQualification/2"


def classify_result(result, test, marker):
    """Return KILLED only for complete, exclusively intended assertion failures."""
    if (
        result.get("ran") != 1
        or result.get("returncode") != 0
        or result.get("skipped") != []
        or result.get("errors") != []
        or not isinstance(result.get("failures"), list)
        or not isinstance(marker, str)
        or not marker
    ):
        return "UNRESOLVED"
    failures = result["failures"]
    if result.get("success") is True:
        return "SURVIVED" if not failures else "UNRESOLVED"
    if result.get("success") is not False or not failures:
        return "UNRESOLVED"
    for failure in failures:
        if not isinstance(failure, dict):
            return "UNRESOLVED"
        name = failure.get("test")
        assertion = failure.get("assertion")
        trace = failure.get("traceback")
        if (
            not isinstance(name, str)
            or not (name == test or name.startswith(test + " ("))
            or not isinstance(assertion, str)
            or not assertion.endswith(marker)
            or not isinstance(trace, str)
            or not trace.rstrip().endswith(assertion)
        ):
            return "UNRESOLVED"
    return "KILLED"
