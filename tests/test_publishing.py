from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from atproto_post import BlueskyClient
import httpx

import bot


DID = "did:plc:grand-designs-test"
HANDLE = "grand-designs.example"
ENV = {
    "GRAND_DESIGNS_HANDLE": HANDLE,
    "GRAND_DESIGNS_APP_PASSWORD": "fixture-app-password",
    "GRAND_DESIGNS_PDS": "https://pds.invalid",
    "GRAND_DESIGNS_DID": DID,
}


class PublishingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        self.state = path / "state.sqlite3"
        self.config = path / "bots.json"
        self.config.write_text(json.dumps({"grand-designs": {
            "grammar_json": "story.json",
            "threaded": True,
        }}), encoding="utf-8")
        (path / "story.json").write_text(json.dumps({
            "origin": ["🚀 Episode \\#GrandDesigns\nSecond\nThird"],
        }), encoding="utf-8")
        self.writes = []
        self.login_count = 0
        self.refresh_count = 0
        self.session_expired = False
        self.account_did = DID
        self.failure_at = None
        self.missing_cid_at = None
        self.invalid_uri_at = None
    def client_factory(self, *args, **kwargs):
        http = httpx.Client(transport=httpx.MockTransport(self.pds))
        return BlueskyClient(*args, client=http, **kwargs)

    def pds(self, request):
        if request.url.path.endswith(".createSession"):
            self.login_count += 1
            return httpx.Response(200, json={
                "did": self.account_did, "handle": HANDLE, "accessJwt": "fixture-access-token",
                "refreshJwt": "fixture-refresh-token",
            })
        if request.url.path.endswith(".getSession"):
            if self.session_expired and request.headers["Authorization"] == "Bearer fixture-access-token":
                return httpx.Response(400, json={"error": "ExpiredToken"})
            return httpx.Response(200, json={"did": self.account_did, "handle": HANDLE})
        if request.url.path.endswith(".refreshSession"):
            self.refresh_count += 1
            self.assertEqual(request.headers["Authorization"], "Bearer fixture-refresh-token")
            return httpx.Response(200, json={
                "did": self.account_did, "handle": HANDLE, "accessJwt": "renewed-access-token",
                "refreshJwt": "rotated-refresh-token",
            })
        self.assertTrue(request.url.path.endswith(".createRecord"))
        body = json.loads(request.content)
        self.assertEqual(body["repo"], DID)
        self.writes.append(body["record"])
        number = len(self.writes)
        if self.failure_at == number:
            return httpx.Response(503, json={"error": "InternalServerError", "message": "private-body"})
        uri = "private-body" if self.invalid_uri_at == number else f"at://{DID}/app.bsky.feed.post/post{number}"
        data = {"uri": uri}
        if self.missing_cid_at != number:
            data["cid"] = f"cid{number}"
        return httpx.Response(200, json=data)

    def run_bot(self, command="publish", env=ENV):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (redirect_stdout(stdout), redirect_stderr(stderr),
              patch.dict(os.environ, env, clear=True),
              patch.object(bot, "BlueskyClient", self.client_factory, create=True)):
            status = bot.main([
                "--config", str(self.config), "--state-db", str(self.state), command, "grand-designs",
            ])
        self.assertNotIn(ENV["GRAND_DESIGNS_APP_PASSWORD"], stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("private-body", stdout.getvalue() + stderr.getvalue())
        return status, stdout.getvalue(), stderr.getvalue()

    def ledger(self):
        with sqlite3.connect(self.state) as db:
            runs = db.execute("SELECT status FROM runs").fetchall()
            parts = db.execute("SELECT part, cid FROM posts ORDER BY part").fetchall()
        return runs, parts

    def test_publish_links_replies_and_prevents_a_second_run_in_the_same_slot(self):
        status, output, stderr = self.run_bot()
        self.assertEqual(status, 0, stderr)
        self.assertIn(f"https://bsky.app/profile/{HANDLE}/post/post1", output)
        self.assertEqual(self.run_bot()[0], 0)
        self.assertEqual(self.login_count, 1)
        self.assertEqual([post["text"] for post in self.writes], ["🚀 Episode #GrandDesigns", "Second", "Third"])
        self.assertEqual(self.writes[0]["facets"][0]["index"], {"byteStart": 13, "byteEnd": 26})
        third_reply = self.writes[2]["reply"]
        self.assertEqual(third_reply["root"]["cid"], "cid1")
        self.assertEqual(third_reply["parent"]["cid"], "cid2")
        self.assertEqual(self.ledger(), ([("posted",)], [(1, "cid1"), (2, "cid2"), (3, "cid3")]))

    def test_ambiguous_reply_keeps_the_root_and_prevents_a_second_thread(self):
        self.failure_at = 2
        status, _, stderr = self.run_bot()
        self.assertEqual(status, 1)
        self.assertIn("ambiguous", stderr)
        self.assertEqual(self.run_bot()[0], 0)
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(self.ledger(), ([("unknown",)], [(1, "cid1")]))

    def test_reply_requires_a_confirmed_parent_cid(self):
        self.missing_cid_at = 1
        status, _, stderr = self.run_bot()
        self.assertEqual(status, 1)
        self.assertIn("CID", stderr)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.ledger(), ([("failed",)], [(1, None)]))

    def test_invalid_success_uri_is_ambiguous_and_stops_the_thread(self):
        self.invalid_uri_at = 1
        status, _, stderr = self.run_bot()
        self.assertEqual(status, 1)
        self.assertIn("ambiguous", stderr)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.ledger(), ([("unknown",)], []))

    def test_publish_will_not_write_under_an_unexpected_did(self):
        self.account_did = "did:plc:unexpected"
        status, _, stderr = self.run_bot()
        self.assertEqual(status, 1)
        self.assertIn("DID", stderr)
        self.assertEqual(self.writes, [])

    def test_whoami_can_discover_a_did_without_writing(self):
        env = {key: value for key, value in ENV.items() if key != "GRAND_DESIGNS_DID"}
        status, output, stderr = self.run_bot("whoami", env)
        self.assertEqual(status, 0, stderr)
        self.assertEqual(output, f"{HANDLE} {DID}\n")
        self.assertEqual(self.writes, [])
        self.assertFalse(self.state.exists())

    def test_next_half_hour_refreshes_the_saved_session_without_another_login(self):
        with patch("bot.posting_slot", return_value="2026-12-03T17:00+00:00", create=True):
            status, _, stderr = self.run_bot()
        self.assertEqual(status, 0, stderr)
        self.session_expired = True
        with patch("bot.posting_slot", return_value="2026-12-03T17:30+00:00", create=True):
            status, _, stderr = self.run_bot()
        self.assertEqual(status, 0, stderr)
        self.assertEqual((self.login_count, self.refresh_count, len(self.writes)), (1, 1, 6))
        saved = self.state.parent / "sessions" / "grand-designs.json"
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(json.loads(saved.read_text())["refresh_jwt"], "rotated-refresh-token")

    def test_posting_slots_follow_the_half_hour_on_the_utc_clock(self):
        slot = getattr(bot, "posting_slot", lambda _: "")
        self.assertEqual(slot(datetime(2026, 12, 3, 17, 29, 59, tzinfo=UTC)), "2026-12-03T17:00+00:00")
        self.assertEqual(slot(datetime(2026, 12, 3, 17, 30, 1, tzinfo=UTC)), "2026-12-03T17:30+00:00")
