from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from interaction_report import collect, run_report


END = datetime(2026, 12, 3, 21, tzinfo=UTC)
START = END - timedelta(hours=1)
POST = "at://did:plc:example/app.bsky.feed.post/abc"


def note(when, reason, key):
    return {
        "indexedAt": when,
        "reason": reason,
        "uri": f"at://did:plc:reader/app.bsky.feed.{reason}/{key}",
        "reasonSubject": POST if reason != "follow" else "did:plc:bot",
        "author": {"handle": "reader.bsky.social"},
    }


class ReportTests(unittest.TestCase):
    def test_pagination_uses_a_half_open_window_and_deduplicates(self):
        like = note("2026-12-03T20:30:00Z", "like", "2")
        pages = Mock(side_effect=[
            {"notifications": [note("2026-12-03T21:00:00Z", "like", "1"), like], "cursor": "next"},
            {"notifications": [
                like,
                note("2026-12-03T20:00:00Z", "follow", "3"),
                note("2026-12-03T19:59:59.999Z", "reply", "4"),
            ], "cursor": "older"},
        ])
        events = collect(pages, START, END)
        self.assertEqual([event.reason for event in events], ["like", "follow"])
        self.assertEqual(events[0].url, "https://bsky.app/profile/did:plc:example/post/abc")
        self.assertEqual(events[1].url, "https://bsky.app/profile/reader.bsky.social")
        self.assertEqual(pages.call_count, 2)

    def test_report_retries_a_failed_hour_once_and_resumes_after_it(self):
        read = Mock(return_value={"Starfleet Jobs": [], "Star Trek: Grand Designs": []})
        send = Mock(side_effect=[OSError("mail failed"), None, None])
        with TemporaryDirectory() as directory:
            database = Path(directory) / "report.sqlite3"
            with self.assertRaises(OSError):
                run_report(database, END, read, send)
            self.assertTrue(run_report(database, END, read, send))
            self.assertFalse(run_report(database, END, read, send))
            self.assertTrue(run_report(database, END + timedelta(hours=2), read, send))
        self.assertEqual([call.args for call in read.call_args_list], [
            (START, END), (START, END), (END, END + timedelta(hours=2)),
        ])
        self.assertEqual(send.call_count, 3)
        self.assertIn("0 interactions", send.call_args.args[0])
        self.assertIn("Starfleet Jobs", send.call_args.args[1])
        self.assertIn("Star Trek: Grand Designs", send.call_args.args[1])
