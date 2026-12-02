"""Settings contracts exercised through the shared public operation boundary."""

from test_core import Fixture
from archivist.application import Application


class PreferenceAtomicityTests(Fixture):
    def test_invalid_later_preference_does_not_persist_earlier_field(self):
        self.app.call("set_preferences", {"appearance": "light", "view": "sources"})
        self.assert_problem(
            "VIEW", "set_preferences", {"appearance": "dark", "view": "invalid-view"}
        )
        reopened = Application(self.workspace)
        self.assertEqual(
            reopened.call("preferences"), {"appearance": "light", "view": "sources"}
        )
        self.assertEqual(reopened.call("history")[0]["state"], "FAILED")

    def test_unknown_later_preference_does_not_persist_earlier_field(self):
        self.app.call("set_preferences", {"appearance": "light"})
        self.assert_problem(
            "SETTING", "set_preferences", {"appearance": "dark", "unexpected": "value"}
        )
        self.assertEqual(self.app.call("preferences"), {"appearance": "light"})

    def test_valid_batch_commits_every_field(self):
        result = self.app.call(
            "set_preferences", {"appearance": "dark", "view": "plan", "selected_plan": None}
        )
        self.assertEqual(result, Application(self.workspace).call("preferences"))
        self.assertEqual(result["appearance"], "dark")
        self.assertEqual(result["view"], "plan")
