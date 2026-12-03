import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PreviewTests(unittest.TestCase):
    def run_bot(self, *args, cwd=ROOT):
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("STARFLEET_JOBS_", "GRAND_DESIGNS_"))}
        return subprocess.run(
            [sys.executable, str(ROOT / "bot.py"), *args],
            cwd=cwd, env=env, capture_output=True, text=True, timeout=10,
        )

    def test_bundled_jobs_preview_needs_no_credentials_or_working_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.run_bot("preview", "starfleet-jobs", cwd=temp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("#", result.stdout)
        self.assertTrue(result.stdout.strip())

    def test_thread_draw_uses_merged_corpora_and_preserves_one_bound_value(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "grammar.json").write_text(json.dumps({
                "origin": ["#[pick:#item#]story#"],
                "story": ["🚀 #pick#\n\nAgain: #pick# \\#tag"],
                "item": ["wrong"],
            }), encoding="utf-8")
            (directory / "corpus.json").write_text(
                '{"item":["Voyager"],"tag":["tag"]}', encoding="utf-8",
            )
            config = directory / "bots.json"
            config.write_text(json.dumps({
                "grand-designs": {"grammar_json": "grammar.json", "threaded": True,
                                  "corpora": {"corpora_files": ["corpus.json"]}},
            }), encoding="utf-8")
            result = self.run_bot("--config", str(config), "preview", "grand-designs")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "🚀 Voyager\n\nAgain: Voyager #tag\n")

    def test_impossible_preview_fails_without_spinning(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "grammar.json").write_text(
                json.dumps({"origin": ["x" * 301]}), encoding="utf-8",
            )
            config = directory / "bots.json"
            config.write_text('{"starfleet-jobs":{"grammar_json":"grammar.json"}}', encoding="utf-8")
            result = self.run_bot("--config", str(config), "preview", "starfleet-jobs")
        self.assertEqual(result.returncode, 1)
        self.assertIn("fit Bluesky", result.stderr)

    def test_inactive_bot_is_rejected(self):
        result = self.run_bot("preview", "breaking-govtech")
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid choice", result.stderr)
