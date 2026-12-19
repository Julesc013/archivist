"""Explicit operator choices for owned fixtures; never installed into the application.

Each call obtains a current review for the named workspace or operation. Tests of
missing, stale or malformed approval must use Application directly instead.
"""

from archivist.application import Application
from archivist.operations import approval_action


def external_change(function):
    """Model another actor outside the executing application's write scope."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as actor:
        return actor.submit(function).result(timeout=10)


def reviewed_app(path):
    review = Application.review_workspace(path)
    return Application(path, workspace_approval=review["approval"])


def approved_arguments(app, action, arguments=None):
    preparation = approval_action(action)
    if not preparation:
        raise ValueError("Fixture approval requires an operation with a preflight: " + action)
    arguments = dict(arguments or {})
    if "approval" in arguments:
        raise ValueError("Do not replace an approval under test; call Application directly")
    review = app.call(preparation, arguments)
    return {**arguments, "approval": review["approval"]}


def approved_call(app, action, arguments=None, progress=None):
    return app.call(action, approved_arguments(app, action, arguments), progress)


def reviewed_restore(root, output, *args, **kwargs):
    from archivist import recovery

    if "write_approval" in kwargs:
        raise ValueError("Do not replace recovery approval under test; call recovery.run directly")
    review = recovery.write_review(root, output)
    return recovery.run(root, output, *args, write_approval=review["approval"], **kwargs)
