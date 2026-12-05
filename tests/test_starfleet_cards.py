from datetime import UTC, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from atproto_post import BlueskyClient
from atproto_post.client import blob_cid
import httpx

import bot
from utils.bluesky import Account
from utils.ledger import open_ledger
from utils.starfleet_cards import CAPTION, DIMENSIONS, Card, card_slot, draw_candidates, upload_cards
from utils.tracery import GenerationError


CONFIG = Path(__file__).resolve().parents[1] / "bots.json"


class StarfleetCardTests(unittest.TestCase):
    def test_slots_use_pacific_date_and_distinguish_the_two_batches(self):
        morning = datetime(2026, 12, 5, 17, tzinfo=UTC)
        afternoon = datetime(2026, 12, 6, 1, tzinfo=UTC)
        self.assertEqual(card_slot(morning), "lcars:2026-12-05:morning")
        self.assertEqual(card_slot(afternoon), "lcars:2026-12-05:afternoon")

    def test_candidates_use_the_grammar_and_leave_off_the_final_period(self):
        candidates = draw_candidates(CONFIG)
        self.assertGreaterEqual(len({card.job for card in candidates}), 4)
        for candidate in candidates:
            posting = candidate.notice.split("\n\n")[1]
            self.assertTrue(posting.endswith(f"{candidate.station}: {candidate.role}"))
            self.assertFalse(posting.endswith("."))
            self.assertIn("Mandatory requirements:", candidate.alt)
            self.assertTrue(candidate.alt.endswith(candidate.notice))

    def test_upload_checks_the_whole_batch_before_the_first_request(self):
        client = Mock()
        cards = tuple(Card(job=f"role-{number}", png=bytes([number]), alt=f"Notice {number}")
                      for number in range(4))
        invalid_batches = (
            cards[:3],
            cards[:3] + (Card(job=cards[0].job, png=b"other", alt="Other notice"),),
            cards[:3] + (Card(job="other", png=cards[0].png, alt="Other notice"),),
            cards[:3] + (Card(job="other", png=b"other", alt=" "),),
        )
        for invalid in invalid_batches:
            with self.subTest(invalid=invalid), self.assertRaises(GenerationError):
                upload_cards(client, invalid)
        client.upload_blob.assert_not_called()

    def test_each_batch_publishes_one_root_with_four_alt_texts_and_cannot_repeat(self):
        handle, did = "starfleet.example", "did:plc:fixture"
        account = Account(handle, "fixture-password", "https://pds.invalid", did)
        cards = tuple(Card(f"role-{number}", bytes([number]), f"Full notice {number}")
                      for number in range(4))
        uploads, posts = [], []

        def respond(request):
            method = request.url.path.rsplit(".", 1)[1]
            if method == "createSession":
                return httpx.Response(200, json={"did": did, "handle": handle,
                                                 "accessJwt": "fixture", "refreshJwt": "fixture"})
            if method == "getSession":
                return httpx.Response(200, json={"did": did, "handle": handle})
            if method == "uploadBlob":
                self.assertEqual(request.headers["content-type"], "image/png")
                uploads.append(request.content)
                return httpx.Response(200, json={"blob": {"$type": "blob", "mimeType": "image/png",
                    "ref": {"$link": blob_cid(request.content)}, "size": len(request.content)}})
            self.assertEqual(method, "createRecord")
            record = json.loads(request.content)
            self.assertEqual(record["repo"], did)
            posts.append(record["record"])
            return httpx.Response(200, json={"uri": f"at://{did}/app.bsky.feed.post/{len(posts)}", "cid": "ok"})

        def client(*args, **kwargs):
            return BlueskyClient(*args, client=httpx.Client(transport=httpx.MockTransport(respond)), **kwargs)

        with TemporaryDirectory() as temp, patch.object(bot, "BlueskyClient", client):
            state = Path(temp)
            with open_ledger(state / "posts.sqlite3") as ledger:
                for batch in ("morning", "afternoon"):
                    slot = f"lcars:2026-12-05:{batch}"
                    for _ in range(2):
                        bot.publish("starfleet-jobs", account, (CAPTION,), ledger, state, cards=cards, slot=slot)

        self.assertEqual(len(posts), 2)
        self.assertEqual(uploads, [card.png for card in cards] * 2)
        for post in posts:
            self.assertNotIn("reply", post)
            self.assertEqual(post["text"], CAPTION)
            images = post["embed"]["images"]
            self.assertEqual([image["alt"] for image in images], [card.alt for card in cards])
            self.assertEqual([image["image"]["ref"]["$link"] for image in images],
                             [blob_cid(card.png) for card in cards])
            self.assertEqual([image["aspectRatio"] for image in images],
                             [dict(zip(("width", "height"), DIMENSIONS))] * 4)
