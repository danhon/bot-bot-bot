from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import httpx

from bot_console.bluesky import Bluesky, ConsoleError
from utils.bluesky import Account


BOT = "did:plc:" + "a" * 24
OTHER = "did:plc:" + "b" * 24
NAME = "console-example.bsky.social"
PDS = "https://pds.example"
ACCOUNT = Account(NAME, "console-app-password", PDS, BOT)
POST = "app.bsky.feed.post"
CID = "bafyreibbbbbbbbbbbbbbbbbbb"
ROOT = f"at://{OTHER}/{POST}/root"
PARENT = f"at://{OTHER}/{POST}/parent"
NOW = datetime(2026, 12, 5, tzinfo=UTC).isoformat()


def view(uri, *, reply=None, mention=False):
    did = uri.split("/")[2]
    author = {"did": did, "handle": NAME if did == BOT else "reader.example"}
    record = {"$type": POST, "createdAt": NOW, "text": "A recent post"}
    if reply:
        record["reply"] = reply
    if mention:
        record["text"] = "@" + NAME
        record["facets"] = [{
            "index": {"byteStart": 0, "byteEnd": len(record["text"])},
            "features": [{"$type": "app.bsky.richtext.facet#mention", "did": BOT}],
        }]
    return {"uri": uri, "cid": CID, "author": author, "record": record}


def node(post, **children):
    return {"$type": "app.bsky.feed.defs#threadViewPost", "post": post, **children}


class BlueskyConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name)
        self.calls = []
        self.responses = {}
        self.console = Bluesky(self.state, transport=httpx.MockTransport(self.handle),
                               read_limiter=Mock(reserve=Mock(return_value=0)))

    def handle(self, request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        self.calls.append((endpoint, request))
        if endpoint in self.responses:
            return self.responses[endpoint](request)
        if endpoint == "com.atproto.server.createSession":
            self.assertEqual(request.url.host, "pds.example")
            self.assertEqual(json.loads(request.content), {
                "identifier": NAME, "password": ACCOUNT.app_password,
            })
            return httpx.Response(200, json={
                "did": BOT, "handle": NAME, "accessJwt": "access", "refreshJwt": "refresh",
            })
        if endpoint == "com.atproto.server.getSession":
            self.assertEqual(request.headers["Authorization"], "Bearer access")
            return httpx.Response(200, json={"did": BOT, "handle": NAME})
        if endpoint == "app.bsky.actor.getProfile":
            return httpx.Response(200, json={
                "did": BOT, "handle": NAME, "displayName": "Console Bot",
                "avatar": "https://cdn.bsky.app/profile/avatar",
            })
        self.fail(f"Unexpected endpoint {endpoint}")

    def test_connect_persists_only_its_own_session_and_reads_the_selected_feed(self):
        def feed(request):
            self.assertEqual(request.url.params["actor"], BOT)
            self.assertNotIn("Authorization", request.headers)
            return httpx.Response(200, json={"feed": [
                {"post": view(f"at://{BOT}/{POST}/mine")},
                {"post": view(ROOT)},
            ]})

        self.responses["app.bsky.feed.getAuthorFeed"] = feed
        profile = self.console.connect("primary", ACCOUNT)
        self.assertEqual(profile, {"did": BOT, "handle": NAME, "name": "Console Bot",
                                   "avatar": "https://cdn.bsky.app/profile/avatar"})
        posts = self.console.posts("primary", ACCOUNT)
        self.assertEqual([post["uri"] for post in posts], [f"at://{BOT}/{POST}/mine"])
        self.assertEqual(posts[0]["author"]["did"], BOT)
        self.assertEqual([endpoint for endpoint, _ in self.calls].count("com.atproto.server.createSession"), 1)
        self.console.disconnect("primary", ACCOUNT)
        with self.assertRaises(ConsoleError) as caught:
            self.console.posts("primary", ACCOUNT)
        self.assertEqual((caught.exception.status, caught.exception.error), (401, "account_expired"))
        self.assertFalse((self.state / "sessions/primary.json").exists())

    def test_revoked_refresh_requires_an_explicit_reconnect(self):
        self.console.connect("primary", ACCOUNT)
        self.responses["com.atproto.server.getSession"] = lambda _: httpx.Response(
            400, json={"error": "ExpiredToken"})
        self.responses["com.atproto.server.refreshSession"] = lambda _: httpx.Response(
            401, json={"error": "InvalidToken"})
        with self.assertRaises(ConsoleError) as caught:
            self.console.posts("primary", ACCOUNT)
        self.assertEqual(caught.exception.status, 401)
        self.assertEqual([endpoint for endpoint, _ in self.calls].count("com.atproto.server.createSession"), 1)

    def test_explicit_connect_uses_a_replacement_password_even_with_a_saved_session(self):
        self.console.connect("primary", ACCOUNT)
        path = self.state / "sessions/primary.json"
        self.assertEqual(json.loads(path.read_text())["access_jwt"], "access")
        rotated = replace(ACCOUNT, app_password="replacement-app-password")
        requests = []

        def start(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={
                "did": BOT, "handle": NAME, "accessJwt": "replacement-access",
                "refreshJwt": "replacement-refresh",
            })

        self.responses["com.atproto.server.createSession"] = start
        self.console.connect("primary", rotated)
        self.assertEqual(requests, [{"identifier": NAME, "password": rotated.app_password}])
        self.assertEqual(json.loads(path.read_text())["access_jwt"], "replacement-access")

    def test_notification_retry_uses_and_saves_the_refreshed_access_token(self):
        self.console.connect("primary", ACCOUNT)
        reads = []

        def notifications(request):
            bearer = request.headers["Authorization"]
            reads.append(bearer)
            if bearer == "Bearer access":
                return httpx.Response(400, json={"error": "ExpiredToken"})
            self.assertEqual(bearer, "Bearer new-access")
            return httpx.Response(200, json={"notifications": []})

        def get_session(request):
            bearer = request.headers["Authorization"]
            if bearer == "Bearer access" and reads:
                return httpx.Response(401, json={"error": "ExpiredToken"})
            return httpx.Response(200, json={"did": BOT, "handle": NAME})

        def refresh(request):
            self.assertEqual(request.headers["Authorization"], "Bearer refresh")
            return httpx.Response(200, json={
                "did": BOT, "handle": NAME, "accessJwt": "new-access", "refreshJwt": "new-refresh",
            })

        self.responses.update({
            "com.atproto.server.getSession": get_session,
            "com.atproto.server.refreshSession": refresh,
            "app.bsky.notification.listNotifications": notifications,
        })
        self.assertEqual(self.console.mentions("primary", ACCOUNT), [])
        self.assertEqual(reads, ["Bearer access", "Bearer new-access"])
        saved = json.loads((self.state / "sessions/primary.json").read_text())
        self.assertEqual((saved["access_jwt"], saved["refresh_jwt"]), ("new-access", "new-refresh"))
        self.assertEqual([endpoint for endpoint, _ in self.calls].count("com.atproto.server.createSession"), 1)

    def test_mentions_use_the_verified_session_and_actual_mention_facets(self):
        def notifications(request):
            self.assertEqual(request.url.host, "pds.example")
            self.assertEqual(request.headers["Authorization"], "Bearer access")
            post = view(PARENT, mention=True)
            # A second mention doesn't make a valid notification disappear.
            record = post["record"]
            record["text"] += " @" + NAME
            facet, = record["facets"]
            end = facet["index"]["byteEnd"]
            record["facets"].append({**facet, "index": {"byteStart": end + 1, "byteEnd": end * 2 + 1}})
            return httpx.Response(200, json={"notifications": [
                {**post, "reason": "mention"},
                {**view(ROOT), "reason": "mention"},
                {**view(PARENT, mention=True), "reason": "reply"},
            ]})

        self.console.connect("primary", ACCOUNT)
        self.responses["app.bsky.notification.listNotifications"] = notifications
        posts = self.console.mentions("primary", ACCOUNT)
        self.assertEqual([post["uri"] for post in posts], [PARENT])

    def test_thread_and_reply_verify_root_and_parent_and_preserve_image_order(self):
        root_ref = {"uri": ROOT, "cid": CID}
        parent_record = view(PARENT, reply={"root": root_ref, "parent": root_ref})

        def thread(request):
            if request.url.params["uri"] == ROOT:
                return httpx.Response(200, json={"thread": node(view(ROOT))})
            self.assertEqual(request.url.params["uri"], PARENT)
            return httpx.Response(200, json={"thread": node(parent_record, parent=node(view(ROOT)))})

        def upload(request):
            body = request.content.decode()
            return httpx.Response(200, json={"blob": {
                "$type": "blob", "ref": {"$link": body}, "mimeType": request.headers["Content-Type"],
                "size": len(body),
            }})

        def send(request):
            record = json.loads(request.content)
            self.assertEqual(record["repo"], BOT)
            reply = record["record"]["reply"]
            self.assertEqual((reply["root"]["uri"], reply["parent"]["uri"]), (ROOT, PARENT))
            self.assertEqual((reply["root"]["cid"], reply["parent"]["cid"]), (CID, CID))
            images = record["record"]["embed"]["images"]
            self.assertEqual([(item["image"]["ref"]["$link"], item["alt"], item["aspectRatio"]) for item in images], [
                ("first", "First alt", {"width": 10, "height": 20}),
                ("second", "Second alt", {"width": 30, "height": 40}),
            ])
            return httpx.Response(200, json={"uri": f"at://{BOT}/{POST}/reply", "cid": CID})

        self.console.connect("primary", ACCOUNT)
        self.responses.update({
            "app.bsky.feed.getPostThread": thread,
            "com.atproto.repo.uploadBlob": upload,
            "com.atproto.repo.createRecord": send,
        })
        self.assertEqual([p["uri"] for p in self.console.thread("primary", ACCOUNT, PARENT)], [ROOT, PARENT])
        result = self.console.send("primary", ACCOUNT, "A test reply", PARENT, [
            (b"first", "image/png", "First alt", 10, 20),
            (b"second", "image/png", "Second alt", 30, 40),
        ])
        self.assertTrue(result["url"].endswith("/post/reply"))

    def test_invalid_thread_root_does_not_upload_or_write(self):
        self.console.connect("primary", ACCOUNT)
        bad = {"uri": ROOT, "cid": CID}
        self.responses["app.bsky.feed.getPostThread"] = lambda _: httpx.Response(
            200, json={"thread": node(view(PARENT, reply={"root": bad, "parent": bad}))})
        with self.assertRaises(ConsoleError):
            self.console.send("primary", ACCOUNT, "A test reply", PARENT, [])
        self.assertFalse(any(endpoint in ("com.atproto.repo.uploadBlob", "com.atproto.repo.createRecord")
                             for endpoint, _ in self.calls))

    def test_different_sender_and_timed_out_write_are_ambiguous(self):
        self.console.connect("primary", ACCOUNT)
        writes = 0

        def send(request):
            nonlocal writes
            writes += 1
            if writes == 1:
                return httpx.Response(200, json={"uri": PARENT, "cid": CID})
            raise httpx.ReadTimeout("lost confirmation", request=request)

        self.responses["com.atproto.repo.createRecord"] = send
        for attempt in range(1, 3):
            with self.assertRaises(ConsoleError) as caught:
                self.console.send("primary", ACCOUNT, "A test post", None, [])
            self.assertTrue(caught.exception.uncertain)
            self.assertEqual(writes, attempt)

    def test_corrupt_response_encoding_after_create_is_an_ambiguous_send(self):
        self.console.connect("primary", ACCOUNT)

        def send(request):
            return httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=b"invalid gzip")

        self.responses["com.atproto.repo.createRecord"] = send
        with self.assertRaises(ConsoleError) as caught:
            self.console.send("primary", ACCOUNT, "A test post", None, [])
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual([endpoint for endpoint, _ in self.calls].count("com.atproto.repo.createRecord"), 1)

    def test_unusable_upload_receipt_is_retryable_without_a_create(self):
        self.console.connect("primary", ACCOUNT)
        self.responses["com.atproto.repo.uploadBlob"] = lambda _: httpx.Response(
            200, json={"blob": {"faulty": True}})
        with self.assertRaises(ConsoleError) as caught:
            self.console.send("primary", ACCOUNT, "A test post", None, [
                (b"image", "image/png", "Test image", 10, 20),
            ])
        self.assertFalse(caught.exception.uncertain)
        self.assertFalse(any(endpoint == "com.atproto.repo.createRecord" for endpoint, _ in self.calls))
