from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx
from atproto_post import Session

from interaction_report import Interaction, collect, compose_report, main, read_account, run_report, send_report
from utils.bluesky import Account
from utils.session_store import use_session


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
    def test_transient_notification_failure_retries_current_page_without_signing_in(self):
        bot_id = "starfleet-jobs"
        account = Account("jobs.bsky.social", "app-password", "https://pds.example", "did:plc:jobs")
        session = Session(account.pds, account.did, account.handle, "access", "refresh")
        for statuses in ((502, 200), (502, 503, 504), (400,)):
            with self.subTest(statuses=statuses):
                outcomes = iter(statuses)
                requests = []

                def handle(request):
                    method = request.url.path.rsplit("/", 1)[-1]
                    if method == "com.atproto.server.getSession":
                        return httpx.Response(200, json={"did": account.did, "handle": account.handle})
                    self.assertEqual(method, "app.bsky.notification.listNotifications")
                    cursor = request.url.params.get("cursor")
                    requests.append((cursor, request.headers["Authorization"]))
                    if cursor is None:
                        return httpx.Response(200, json={"notifications": [], "cursor": "next"})
                    status = next(outcomes)
                    return httpx.Response(status, json={
                        "notifications": [note("2026-12-03T20:15:00Z", "like", "1")],
                    } if status == 200 else {"error": "UpstreamFailure"})

                client = httpx.Client
                with TemporaryDirectory() as directory, patch(
                    "interaction_report.get_account", return_value=account,
                ), patch("interaction_report.httpx.Client", side_effect=lambda **options: client(
                    transport=httpx.MockTransport(handle), **options,
                )), patch("time.sleep"):
                    state = Path(directory)
                    with use_session(state, bot_id, account) as saved:
                        saved["on_session"](session)
                    if statuses[-1] == 200:
                        self.assertEqual(len(read_account(bot_id, START, END, state)), 1)
                    else:
                        with self.assertRaises(httpx.HTTPStatusError) as failed:
                            read_account(bot_id, START, END, state)
                        self.assertEqual(failed.exception.response.status_code, statuses[-1])
                self.assertEqual(requests, [(None, "Bearer access")] + [("next", "Bearer access")] * len(statuses))

    def test_notification_token_expiry_retries_the_same_page_with_a_saved_session(self):
        bot_id = "starfleet-jobs"
        account = Account("jobs.bsky.social", "app-password", "https://pds.example", "did:plc:jobs")
        expired = Session(account.pds, account.did, account.handle, "old-access", "old-refresh")
        pages = []
        logins = []

        def handle(request):
            method = request.url.path.rsplit("/", 1)[-1]
            if method == "com.atproto.server.getSession":
                return httpx.Response(200, json={"did": account.did, "handle": account.handle})
            if method == "com.atproto.server.createSession":
                logins.append(request)
                return httpx.Response(200, json={
                    "did": account.did, "handle": account.handle,
                    "accessJwt": "new-access", "refreshJwt": "new-refresh",
                })
            self.assertEqual(method, "app.bsky.notification.listNotifications")
            cursor = request.url.params.get("cursor")
            auth = request.headers["Authorization"]
            pages.append((cursor, auth))
            if cursor is None:
                return httpx.Response(200, json={
                    "notifications": [note("2026-12-03T20:30:00Z", "like", "1")], "cursor": "next",
                })
            if auth == "Bearer old-access":
                return httpx.Response(400, json={"error": "ExpiredToken"})
            return httpx.Response(200, json={"notifications": [note("2026-12-03T20:15:00Z", "follow", "2")]})

        client = httpx.Client
        with TemporaryDirectory() as directory, patch(
            "interaction_report.get_account", return_value=account,
        ), patch("interaction_report.httpx.Client", side_effect=lambda **options: client(
            transport=httpx.MockTransport(handle), **options,
        )):
            state = Path(directory)
            with use_session(state, bot_id, account) as saved:
                saved["on_session"](expired)
            self.assertEqual([event.reason for event in read_account(bot_id, START, END, state)], ["like", "follow"])
            with use_session(state, bot_id, account) as saved:
                self.assertEqual(saved["session"].access_jwt, "new-access")
                self.assertEqual(saved["session"].refresh_jwt, "new-refresh")
        self.assertEqual(len(logins), 1)
        self.assertEqual(pages, [(None, "Bearer old-access"), ("next", "Bearer old-access"),
                                 ("next", "Bearer new-access")])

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

    def test_pagination_continues_past_one_hundred_pages(self):
        pages = Mock(side_effect=[
            *({"notifications": [], "cursor": str(page)} for page in range(101)),
            {"notifications": [note("2026-12-03T20:30:00Z", "like", "oldest")]},
        ])
        self.assertEqual(len(collect(pages, START, END)), 1)
        self.assertEqual(pages.call_count, 102)

    def test_pagination_rejects_a_repeated_cursor(self):
        pages = Mock(return_value={"notifications": [], "cursor": "same"})
        with self.assertRaisesRegex(ValueError, "repeated a notification cursor"):
            collect(pages, START, END)
        self.assertEqual(pages.call_count, 2)

    def test_report_retries_a_failed_hour_once_and_resumes_after_it(self):
        event = Interaction("like", "reader.bsky.social", START, "https://bsky.app/profile/example")
        read = Mock(return_value={"Starfleet Jobs": [event], "Star Trek: Grand Designs": []})
        send = Mock(side_effect=[OSError("mail failed"), None, None])
        with TemporaryDirectory() as directory:
            database = Path(directory) / "report.sqlite3"
            with self.assertRaises(OSError):
                run_report(database, END, read, send)
            self.assertEqual(run_report(database, END, read, send), 1)
            self.assertIsNone(run_report(database, END, read, send))
            self.assertEqual(run_report(database, END + timedelta(hours=2), read, send), 1)
        self.assertEqual([call.args for call in read.call_args_list], [
            (START, END), (START, END), (END, END + timedelta(hours=2)),
        ])
        self.assertEqual(send.call_count, 3)
        self.assertIn("1 interaction", send.call_args.args[0])
        self.assertIn("Starfleet Jobs", send.call_args.args[1])
        self.assertIn("Star Trek: Grand Designs", send.call_args.args[1])

    def test_empty_hour_advances_the_checkpoint_without_sending_mail(self):
        event = Interaction("like", "reader.bsky.social", END, "https://bsky.app/profile/example")
        read = Mock(side_effect=[
            {"Starfleet Jobs": [], "Star Trek: Grand Designs": []},
            {"Starfleet Jobs": [], "Star Trek: Grand Designs": [event]},
        ])
        send = Mock()
        with TemporaryDirectory() as directory:
            database = Path(directory) / "report.sqlite3"
            self.assertEqual(run_report(database, END, read, send), 0)
            send.assert_not_called()
            self.assertIsNone(run_report(database, END, read, send))
            self.assertEqual(run_report(database, END + timedelta(hours=1), read, send), 1)
        read.assert_called_with(END, END + timedelta(hours=1))
        send.assert_called_once()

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
