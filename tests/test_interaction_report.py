from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from interaction_report import Interaction, collect, compose_report, main, run_report, send_report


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

    def test_composes_sonde_cards_for_every_interaction_type(self):
        href = "https://bsky.app/profile/reader.bsky.social/post/test?x=1&y=2"
        actions = {
            "like": "Liked", "repost": "Reposted", "reply": "Replied",
            "quote": "Quoted", "mention": "Mentioned", "follow": "Followed",
        }
        subject, text, html = compose_report(START, END, {
            "Starfleet Jobs": [Interaction(kind, "reader<&", START, href) for kind in actions],
            "Star Trek: Grand Designs": [],
        })

        self.assertEqual(subject, "Star Trek bots — 6 interactions")
        self.assertIn("No interactions.", text)
        self.assertIn("No interactions.", html)
        self.assertIn('<table role="presentation"', html)
        self.assertIn("max-width:600px;background:#f8fafc", html)
        self.assertIn("Starfleet Jobs", html)
        self.assertIn("Star Trek: Grand Designs", html)
        self.assertIn(f'href="{href.replace("&", "&amp;")}"', html)
        self.assertNotIn("reader<&", html)
        self.assertIn("reader&lt;&amp;", html)
        for label in actions.values():
            self.assertIn(label, html)

    def test_both_formats_retain_all_events(self):
        events = [Interaction("like", f"actor{i}.bsky.social", START,
                              "https://bsky.app/profile/example") for i in range(27)]
        _, body, html = compose_report(START, END, {"Starfleet Jobs": events})

        self.assertIn("actor26.bsky.social", body)
        self.assertIn("actor26.bsky.social", html)

    def test_sends_the_text_and_html_through_fleet_mailer(self):
        with TemporaryDirectory() as directory:
            mailer = Path(directory) / "fleet_alert.py"
            output = mailer.with_suffix(".eml")
            mailer.write_text(
                "from email.message import EmailMessage\n"
                "from pathlib import Path\n"
                "def send_now(subject, body, *, html):\n"
                "    msg = EmailMessage()\n"
                "    msg['Subject'] = subject\n"
                "    msg.set_content(body)\n"
                "    msg.add_alternative(html, subtype='html')\n"
                "    Path(__file__).with_suffix('.eml').write_bytes(msg.as_bytes())\n"
                "    return True\n",
                encoding="utf-8",
            )
            send_report(mailer, "Summary", "Plain summary.", "<p>HTML summary.</p>")
            message = BytesParser(policy=policy.default).parsebytes(output.read_bytes())
        self.assertEqual(message["Subject"], "Summary")
        self.assertEqual(message.get_content_type(), "multipart/alternative")
        self.assertEqual(message.get_body(preferencelist=("plain",)).get_content().strip(),
                         "Plain summary.")
        self.assertEqual(message.get_body(preferencelist=("html",)).get_content().strip(),
                         "<p>HTML summary.</p>")

    def test_html_preview_neither_sends_nor_claims_an_hour(self):
        with TemporaryDirectory() as directory, patch("sys.argv", [
            "interaction_report.py", "--state-dir", directory, "--preview-html",
        ]), patch("interaction_report.read_account", return_value=[]), patch(
            "interaction_report.send_report"
        ) as send, patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(main(), 0)
            send.assert_not_called()
            self.assertFalse((Path(directory) / "report.sqlite3").exists())
        self.assertTrue(output.getvalue().startswith("<!doctype html>"))
        self.assertIn("Star Trek: Grand Designs", output.getvalue())
