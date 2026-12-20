"""Control-space exhaustion is separate from failures on an original disk."""

import sqlite3
from unittest.mock import patch

from test_core import Fixture
from archivist import inventory
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class WorkspaceSpaceTests(Fixture):
    def test_failure_to_log_does_not_replace_the_original_failure(self):
        self.file("source")
        with Store(self.workspace) as store:
            original = inventory.InventoryBuilder.finish

            def fail(builder):
                store.db.execute(
                    "CREATE TEMP TRIGGER refuse BEFORE UPDATE ON snapshots "
                    "BEGIN SELECT RAISE(ABORT,'secondary storage failure'); END"
                )
                raise Problem("ORIGINAL", "source disconnected")

            with patch.object(inventory.InventoryBuilder, "finish", fail):
                with self.assertRaises(Problem) as error:
                    inventory.scan_filesystem(store, self.source, "test", Progress())
                self.assertEqual(error.exception.code, "ORIGINAL")
                self.assertIn(
                    "secondary storage failure", error.exception.detail["scan_record_error"]
                )
            self.assertIs(inventory.InventoryBuilder.finish, original)

    def test_real_sqlite_page_limit_cannot_publish_a_complete_observation(self):
        with Store(self.workspace) as store:
            count = store.db.execute("PRAGMA page_count").fetchone()[0]
            store.db.execute("PRAGMA max_page_count=" + str(count + 24))
            builder = inventory.InventoryBuilder(
                store, str(self.source), "full", "filesystem", {}, Progress()
            )
            with self.assertRaises(sqlite3.OperationalError) as error:
                for i in range(2000):
                    builder.add("%05d" % i + "x" * 200, "file", size=1)
            self.assertIn("full", str(error.exception).lower())
            builder.failed(error.exception)
            sid = builder.id
        with Store(self.workspace) as store:
            self.assertEqual(store.need("snapshots", sid)["state"], "FAILED")
            self.assertEqual(store.rows("SELECT * FROM plans"), [])
        self.file("retry")
        self.assertEqual(self.scan()["state"], "COMPLETE")
