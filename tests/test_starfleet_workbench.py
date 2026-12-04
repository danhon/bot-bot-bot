from pathlib import Path
import random
import unittest

from prototype.starfleet_workbench import Workbench
from utils.bluesky import fits_post
from utils.tracery import render


ROOT = Path(__file__).resolve().parents[1]


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workbench = Workbench(ROOT / "grammars" / "starfleetjobs.json")

    def test_unfiltered_draft_matches_the_bot_and_restores_random_state(self):
        state = random.getstate()
        draft = self.workbench.draft(42026)
        self.assertEqual(random.getstate(), state)
        try:
            random.seed(42026)
            text, = render(ROOT / "bots.json", "starfleet-jobs", bool, attempts=1)
        finally:
            random.setstate(state)
        self.assertEqual(draft["text"], text)
        self.assertEqual(draft["fits"], fits_post(text))
        self.assertEqual(draft["tree"]["name"], "origin")
        self.assertEqual(draft["tree"]["output"], text)

    def test_targeted_draft_traces_reused_ship_back_to_its_binding(self):
        draft = self.workbench.draft(7, "sports_wanted")

        def descend(node):
            yield node
            for child in node["children"]:
                yield from descend(child)

        nodes = list(descend(draft["tree"]))
        bind, = [node for node in nodes if node["name"] == "this_ship" and node["kind"] == "binding"]
        use, = [node for node in nodes if node["name"] == "this_ship" and node["kind"] == "rule"]
        self.assertEqual(bind["output"], use["output"])
        self.assertEqual(bind["children"][0]["name"], "ships")
        self.assertIn("ships", self.workbench.source)
        self.assertEqual(draft["format"], "sports_wanted")
        self.assertFalse(draft["fits"])
        self.assertEqual(draft, self.workbench.draft(7, "sports_wanted"))

    def test_lint_distinguishes_dormant_findings_and_intentional_weights(self):
        issues = self.workbench.lint()
        self.assertTrue(any(item["rule"] == "trombone_response" and item["kind"] == "dormant"
                            and "posting_arts_trombone" in item["detail"] for item in issues))
        self.assertTrue(any(item["rule"] == "headline" and item["kind"] == "weight"
                            and "×4" in item["detail"] for item in issues))
        self.assertFalse(any(item["kind"] == "error" for item in issues))

    def test_length_report_counts_each_draw_once_and_is_reproducible(self):
        report = self.workbench.report(42026, 100)
        self.assertEqual(report, self.workbench.report(42026, 100))
        self.assertEqual(sum(row["draws"] for row in report["rows"]), 100)
        self.assertEqual(sum(row["fits"] for row in report["rows"]), report["fits"])
        self.assertEqual(sum(row["reply_fits"] for row in report["rows"]), report["reply_fits"])
        self.assertEqual(self.workbench.draft(42026, "auto", True)["text"],
                         self.workbench.draft(42026, "auto", True)["tree"]["output"])


if __name__ == "__main__":
    unittest.main()
