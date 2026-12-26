"""Exercise workspace metadata rollback through the shared operation boundary."""

import errno
from unittest import mock

from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


def interrupt_write(test, action, args, statement, state):
    """Fail the success receipt or request a stop during the selected SQL statement."""
    finish, operation = Store.finish, Store.operation
    progress = Progress()

    def full(store, op, result=None, error=None):
        if error is None:
            raise OSError(errno.ENOSPC, "No space for operation receipt")
        return finish(store, op, result=result, error=error)

    def watch(store, kind, arguments):
        ident = operation(store, kind, arguments)
        store.db.set_trace_callback(observe)
        return ident

    def observe(sql):
        if sql.startswith(statement):
            getattr(progress, state.lower()).set()

    if state == "FAILED":
        with mock.patch.object(Store, "finish", full):
            with test.assertRaisesRegex(OSError, "No space for operation receipt"):
                test.app.call(action, args, progress)
    else:
        with mock.patch.object(Store, "operation", watch):
            with test.assertRaises(Problem) as stopped:
                test.app.call(action, args, progress)
        test.assertTrue(getattr(progress, state.lower()).is_set())
        test.assertEqual(stopped.exception.code, state)
    with Store(test.workspace) as store:
        row = store.one("SELECT state FROM operations WHERE id=?", (progress.operation_id,))
        test.assertEqual(row["state"], state)
