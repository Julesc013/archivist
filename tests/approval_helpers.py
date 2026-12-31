"""Explicit operator choices for owned fixtures; never installed into the application.

Each call obtains a current review for the named workspace or operation. Tests of
missing, stale or malformed approval must use Application directly instead.
"""

from archivist.application import Application
from scripts.qualified_operations import (
    approved_arguments as approved_arguments,
    approved_call as approved_call,
)


def external_change(function):
    """Model another actor outside the executing application's write scope."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as actor:
        return actor.submit(function).result(timeout=10)


def reviewed_app(path):
    review = Application.review_workspace(path)
    return Application(path, workspace_approval=review["approval"])


def reviewed_restore(root, output, *args, **kwargs):
    from archivist import recovery

    if "write_approval" in kwargs:
        raise ValueError("Do not replace recovery approval under test; call recovery.run directly")
    review = recovery.write_review(root, output)
    return recovery.run(root, output, *args, write_approval=review["approval"], **kwargs)
