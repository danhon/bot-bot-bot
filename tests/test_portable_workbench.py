import random
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tracery_workbench.compiler import load_config, load_grammar
from tracery_workbench.engine import Workbench
from prototype.starfleet_workbench import projects
from utils.tracery import render


ROOT = Path(__file__).resolve().parents[1]


def walk(node):
    yield node
    for child in node["children"]:
        yield from walk(child)


class PortableWorkbenchTests(unittest.TestCase):
    def test_external_inline_json5_grammar_builds_lint_source_and_seeded_trace(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "another.json5"
            path.write_text(
                """{ origin: '#animal.a# at #place#', /* : { } */ 'animal': ['owl', 'fox'],
                     place: '#missing#', unused: ['this is [plain]'] }""",
                encoding="utf-8",
            )
            workbench = Workbench(load_grammar(path))
            draft = workbench.draft(8)
            self.assertEqual(draft, workbench.draft(8))
            self.assertIn("((missing))", draft["text"])
            self.assertEqual(draft["text"], draft["tree"]["output"])
            self.assertEqual(draft["parts"], [draft["text"]])
            self.assertEqual(workbench.source["place"]["file"], "another.json5")
            self.assertEqual(workbench.source["animal"]["choices"], ["owl", "fox"])
            self.assertTrue(any(item["rule"] == "place" and "missing" in item["detail"]
                                for item in workbench.lint()))

    def test_grand_designs_matches_runner_and_counts_each_thread_part(self):
        config = ROOT / "bots.json"
        workbench = projects(config)["grand-designs"]
        seed = 1
        state = random.getstate()
        try:
            random.seed(seed)
            parts = render(config, "grand-designs", bool, attempts=1)
        finally:
            random.setstate(state)
        self.assertGreater(len(parts), 1)
        draft = workbench.draft(seed)
        self.assertEqual(draft["parts"], list(parts))
        self.assertEqual(draft["longest_part"], max(draft["part_lengths"]))
        self.assertTrue(draft["fits"])
        self.assertGreater(draft["length"], 300)
        self.assertTrue(any(node["name"] == "this_planet" and node["kind"] == "binding"
                            for node in walk(draft["tree"])))
        self.assertTrue(workbench.source["shipyards"]["file"].endswith("corpora_startrek_places.json"))

    def test_compiler_uses_last_corpus_while_provenance_points_to_that_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bots.json5").write_text(
                "{ example: {grammar_json:'base.json5', corpora:['part.json5']} }", encoding="utf-8",
            )
            (root / "base.json5").write_text("{ origin: '#thing#', thing:['base'] }", encoding="utf-8")
            (root / "part.json5").write_text("{ thing: ['corpus'] }", encoding="utf-8")
            workbench = Workbench(load_config(root / "bots.json5", "example"))
            self.assertEqual(workbench.draft(8)["text"], "corpus")
            self.assertEqual(workbench.source["thing"]["file"], "part.json5")
            self.assertEqual(workbench.source["origin"]["file"], "base.json5")

    def test_standalone_package_imports_without_bot_runtime(self):
        from subprocess import check_output

        command = """from pathlib import Path
from tracery_workbench.compiler import load_grammar
from tracery_workbench.engine import Workbench
import sys
assert not {'atproto_post', 'bot', 'utils.bluesky', 'utils.claims'} & sys.modules.keys()
print(Workbench(load_grammar(Path("independent.json5"))).draft(42)["text"])
"""
        with TemporaryDirectory() as directory:
            outside = Path(directory)
            shutil.copytree(ROOT / "tracery_workbench", outside / "tracery_workbench",
                            ignore=shutil.ignore_patterns("__pycache__"))
            (outside / "independent.json5").write_text("{origin: 'Portable draft'}", encoding="utf-8")
            self.assertEqual(check_output([sys.executable, "-c", command], cwd=outside, text=True).strip(),
                             "Portable draft")
