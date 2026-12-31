"""Explicit, single-use reviews for disposable qualification fixtures."""

import sys


def _prepare(app, action, arguments):
    from archivist.operations import approval_action

    preflight = approval_action(action)
    args = dict(arguments or {})
    if not preflight or "approval" in args:
        raise ValueError("Qualification requires a fresh reviewed operation")
    review = app.call(preflight, args)
    return {**args, "approval": review["approval"]}, review


def approved_arguments(app, action, arguments=None):
    return _prepare(app, action, arguments)[0]


def _changed(before, after):
    missing = object()
    return sorted(
        k for k in before.keys() | after.keys() if before.get(k, missing) != after.get(k, missing)
    )


def approved_call(app, action, arguments=None, progress=None):
    """Keep the original failure and compare existing observations without retrying."""
    from archivist import write_policy
    from archivist.util import Problem

    args, review = _prepare(app, action, arguments)
    try:
        return app.call(action, args, progress)
    except Problem as exc:
        prior = review.get("approval_components")
        current = exc.detail.get("current_approval_components")
        if exc.code != "APPROVAL" or not isinstance(prior, dict) or not isinstance(current, dict):
            raise
        changed = _changed(prior, current)
        exc.detail["reviewed_approval_components"] = prior
        exc.detail["changed_approval_components"] = changed
        fields = exc.detail.get("current_storage_fields")
        if "storage_binding" in changed and fields is not None:
            exc.detail["changed_storage_fields"] = _changed(
                write_policy.storage_fields(review), fields
            )
        # A closed diagnostics stream must not replace the operation failure.
        try:
            print(
                "Approval changed",
                changed,
                exc.detail.get("changed_storage_fields", []),
                file=sys.stderr,
            )
        except (OSError, ValueError):
            pass
        raise
