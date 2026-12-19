"""Review helpers for qualification scripts operating on their owned test fixtures."""


def approved_call(app, action, arguments, progress=None):
    """Explicitly approve the current operation on the disposable fixture."""
    from archivist.operations import approval_action

    preflight = approval_action(action)
    if not preflight or "approval" in arguments:
        raise ValueError("Qualification requires a fresh reviewed operation")
    review = app.call(preflight, arguments)
    return app.call(action, {**arguments, "approval": review["approval"]}, progress)
