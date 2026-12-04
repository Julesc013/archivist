"""Explicit operator choices for owned fixtures; never installed into the application.

Each call obtains a current review for the named workspace or operation. Tests of
missing, stale or malformed approval must use Application directly instead.
"""

from archivist.application import Application
from archivist.operations import approval_action


def reviewed_app(path):
    review = Application.review_workspace(path)
    return Application(path, workspace_approval=review["approval"])


def approved_call(app, action, arguments=None, progress=None):
    preparation = approval_action(action)
    if not preparation:
        raise ValueError("Fixture approval requires an operation with a preflight: " + action)
    arguments = dict(arguments or {})
    if "approval" in arguments:
        raise ValueError("Do not replace an approval under test; call Application directly")
    review = app.call(preparation, arguments)
    return app.call(action, {**arguments, "approval": review["approval"]}, progress)


def reviewed_restore(root, output, *args, **kwargs):
    from archivist import recovery

    if "write_approval" in kwargs:
        raise ValueError("Do not replace recovery approval under test; call recovery.run directly")
    review = recovery.write_review(root, output)
    return recovery.run(root, output, *args, write_approval=review["approval"], **kwargs)
