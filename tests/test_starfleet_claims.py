from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from atproto_post import AmbiguousWriteError, RateLimitedError

from utils.claims import AssignmentConflict, AssignmentUnavailable, Inbox, Pilot, jetstream_url, read_job_policy, suggestion


BOT = "did:plc:" + "a" * 24
AUTHOR = "did:plc:" + "b" * 24
OUTSIDER = "did:plc:" + "c" * 24
HANDLE = "@joinstarfleet.bsky.social"
CID = "bafyrei" + "a" * 52
REPLY_CID = "bafyrei" + "b" * 52
NOW = datetime(2026, 12, 3, 23, 16, tzinfo=UTC)
JOBS = {
    "sf-lt-conference-administrator-captain-picard-day": "Lt. · Conference Administrator · Captain Picard Day",
    "sf-ens-artifact-curator": "Ens. · Artifact Curator",
}


def post_uri(did, key):
    return f"at://{did}/app.bsky.feed.post/{key}"


def mention(text, did=BOT):
    index = text.index(HANDLE)
    start = len(text[:index].encode())
    return {
        "index": {"byteStart": start, "byteEnd": start + len(HANDLE)},
        "features": [{"$type": "app.bsky.richtext.facet#mention", "did": did}],
    }


def event(seq, text, *, author=AUTHOR, key=None, facets=None, operation="create", at=NOW):
    record = {
        "$type": "app.bsky.feed.post",
        "createdAt": at.isoformat(),
        "facets": [mention(text)] if facets is None else facets,
        "text": text,
    }
    commit = {
        "$type": "network.bsky.jetstream.subscribeEvents#commit",
        "did": author,
        "seq": seq,
        "time": at.isoformat(),
        "operation": operation,
        "collection": "app.bsky.feed.post",
        "rkey": key or f"post-{seq}",
        "rev": "3mtyssn3j272h",
    }
    if operation != "delete":
        commit.update(cid=CID, record=record)
    return {"$type": "message", "payload": commit}


def thread_for(frame):
    data = frame["payload"]
    return {
        "thread": {
            "$type": "app.bsky.feed.defs#threadViewPost",
            "post": {
                "uri": post_uri(data["did"], data["rkey"]),
                "cid": data["cid"],
                "author": {"did": data["did"], "handle": "pilot.example.com", "viewer": {}},
                "record": data["record"],
                "indexedAt": NOW.isoformat(),
                "viewer": {},
            },
            "replies": [],
        },
    }


class PilotTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pilot.sqlite3"
        self.allowed = {AUTHOR}
        self.threads = {}
        self.assignments = []
        self.sent = []

    def ingest(self, inbox, frame):
        data = frame["payload"]
        self.threads[post_uri(data["did"], data["rkey"])] = thread_for(frame)
        inbox.ingest(frame, self.allowed)

    def read(self, uri, *, depth):
        return self.threads[uri]

    def assign(self, author, value):
        self.assignments.append((author, value))

    def send(self, parent, root, text):
        self.sent.append((parent, root, text))
        return post_uri(BOT, f"ack-{len(self.sent)}")

    def worker(self, inbox, **kwargs):
        return Pilot(
            inbox, self.allowed, JOBS,
            read=kwargs.get("read", self.read), assign=kwargs.get("assign", self.assign),
            send=kwargs.get("send", self.send), vacancy=lambda: "Maintain the shields. #Starfleet",
            now=lambda: NOW,
        )

    def test_inbox_is_owner_only_even_with_a_permissive_operator_umask(self):
        import os
        from stat import S_IMODE

        previous = os.umask(0o022)
        try:
            with Inbox(self.path, BOT, "test"):
                self.assertEqual(S_IMODE(self.path.stat().st_mode), 0o600)
        finally:
            os.umask(previous)

    def test_restart_replays_inclusive_cursor_without_a_second_response(self):
        command = event(10, f"{HANDLE} claim sf-ens-artifact-curator")
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, command)
            self.worker(inbox).run_one()
        with Inbox(self.path, BOT, "test") as inbox:
            self.assertEqual(inbox.cursor, 10)
            self.ingest(inbox, command)
            self.ingest(inbox, event(11, f"{HANDLE} claim sf-ens-artifact-curator", key="post-10"))
            self.assertIsNone(self.worker(inbox).run_one())
            self.assertEqual(inbox.cursor, 11)
        self.assertEqual(self.assignments, [(AUTHOR, "sf-ens-artifact-curator")])
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("#", self.sent[0][2])

    def test_appview_lag_defers_request_without_an_assignment(self):
        frame = event(40, f"{HANDLE} claim sf-ens-artifact-curator")
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, frame)
            uri = post_uri(AUTHOR, "post-40")
            current = self.threads[uri]
            self.threads[uri] = {"thread": {"$type": "app.bsky.feed.defs#notFoundPost", "uri": uri, "notFound": True}}
            self.assertEqual(self.worker(inbox).run_one(), "retry")
        self.assertEqual(self.assignments, [])
        self.assertEqual(self.sent, [])
        self.threads[uri] = current
        with Inbox(self.path, BOT, "test") as inbox:
            self.worker(inbox).run_one()
        self.assertEqual(self.assignments, [(AUTHOR, "sf-ens-artifact-curator")])

    def test_matches_utf8_facet_and_rejects_text_only_wrong_did_or_outsider(self):
        text = f"🚀 {HANDLE} vacancy please"
        wrong_byte_offsets = mention(text)
        wrong_byte_offsets["index"]["byteStart"] = 2
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} claim sf-ens-artifact-curator", facets=[]))
            self.ingest(inbox, event(2, f"{HANDLE} claim sf-ens-artifact-curator",
                                     facets=[mention(f"{HANDLE} claim sf-ens-artifact-curator", OUTSIDER)]))
            self.ingest(inbox, event(3, text, facets=[wrong_byte_offsets]))
            self.ingest(inbox, event(4, f"{HANDLE} claim sf-ens-artifact-curator", author=OUTSIDER))
            self.ingest(inbox, event(5, text))
            self.worker(inbox).run_one()
            self.assertIsNone(self.worker(inbox).run_one())
        self.assertEqual(self.assignments, [])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0].uri, post_uri(AUTHOR, "post-5"))
        self.assertIn("Maintain the shields.", self.sent[0][2])
        self.assertNotIn("#Starfleet", self.sent[0][2])

    def test_switch_and_remove_only_target_the_author_in_order(self):
        first = next(iter(JOBS))
        with Inbox(self.path, BOT, "test") as inbox:
            for seq, body in enumerate((f"claim {first}", "switch sf-ens-artifact-curator", "remove"), 1):
                self.ingest(inbox, event(seq, f"{HANDLE} {body}"))
            for _ in range(3):
                self.worker(inbox).run_one()
        self.assertEqual(self.assignments, [(AUTHOR, first), (AUTHOR, "sf-ens-artifact-curator"), (AUTHOR, None)])
        self.assertEqual(len(self.sent), 3)

    def test_posting_commands_are_explicit_and_target_only_the_posting_slot(self):
        posting = "sf-posting-tranquility-base"
        station = "Posting · Tranquility Base"

        def assign(author, value, *, slot="job"):
            self.assignments.append((slot, author, value))

        first_job = next(iter(JOBS))
        with Inbox(self.path, BOT, "test") as inbox:
            for seq, body in enumerate((f"claim {first_job}", f"posting {posting}",
                                         f"claim {posting}", "remove", "posting remove"), 1):
                self.ingest(inbox, event(seq, f"{HANDLE} {body}", key=f"posting-{seq}"))
            pilot = Pilot(inbox, self.allowed, JOBS, postings={posting: station},
                          read=self.read, assign=assign, send=self.send,
                          vacancy=lambda: "Available assignment.", now=lambda: NOW)
            self.assertEqual([pilot.run_one() for _ in range(5)], ["sent"] * 5)
        self.assertEqual(self.assignments, [
            ("job", AUTHOR, first_job),
            ("posting", AUTHOR, posting),
            ("job", AUTHOR, None),
            ("posting", AUTHOR, None),
        ])
        self.assertIn(station, self.sent[1][2])
        self.assertIn("Posting", self.sent[4][2])

    def test_public_bare_mentions_survive_replay_and_only_label_the_author(self):
        job = "sf-ens-artifact-curator"
        frames = [event(seq, f"{HANDLE} {body}".rstrip(), author=OUTSIDER) for seq, body in enumerate((
            "", "random job", f"claim {job}", f"random job for {AUTHOR}",
            "please suggest a vacancy", "posting remove", "remove",
        ), 1)]
        draft = event(8, HANDLE, author=OUTSIDER, key="edited")
        replaced = event(9, f"{HANDLE} remove", author=OUTSIDER, key="edited", operation="update")
        for frame in frames:
            self.threads[post_uri(OUTSIDER, frame["payload"]["rkey"])] = thread_for(frame)
        # The AppView recheck has the same ref but lacks the actual opt-in.
        revoked = event(10, HANDLE, author=OUTSIDER)
        thread = thread_for(revoked)
        thread["thread"]["post"]["record"] = {**revoked["payload"]["record"], "text": f"{HANDLE} hi"}
        self.threads[post_uri(OUTSIDER, "post-10")] = thread
        disputed = event(11, HANDLE, author=OUTSIDER)
        thread = thread_for(disputed)
        thread["thread"]["post"]["author"]["did"] = AUTHOR
        self.threads[post_uri(OUTSIDER, "post-11")] = thread
        plain_text = event(12, HANDLE, author=OUTSIDER, facets=[])
        # Simulate an old command already queued before the production update.
        legacy = event(13, f"{HANDLE} remove", author=AUTHOR)

        with Inbox(self.path, BOT, "test") as inbox:
            inbox.ingest_many([*frames, draft, replaced, revoked, disputed, plain_text],
                              self.allowed, public_claims=True)
            self.ingest(inbox, legacy)
            self.assertEqual(inbox.cursor, 13)

        existing = next(iter(JOBS))

        def assign(did, value, *, expected):
            self.assignments.append((did, value, expected))
            if len(self.assignments) > 1:
                raise AssignmentConflict(existing)

        with Inbox(self.path, BOT, "test") as inbox, patch("utils.claims.choice", return_value=job) as choose:
            inbox.ingest_many(frames, self.allowed, public_claims=True)
            pilot = Pilot(inbox, self.allowed, JOBS, public_claims=True,
                          read=self.read, assign=assign, send=self.send,
                          vacancy=lambda: "Available assignment.", now=lambda: NOW)
            self.assertEqual([pilot.run_one() for _ in range(6)], ["sent", "sent", "skipped", "skipped", "skipped", None])
            choose.assert_called_with(tuple(JOBS))

        self.assertEqual(self.assignments, [(OUTSIDER, job, None), (OUTSIDER, job, None)])
        self.assertEqual(len(self.sent), 2)
        self.assertIn(JOBS[job], self.sent[0][2])
        self.assertIn(JOBS[existing], self.sent[1][2])
        self.assertTrue(self.sent[1][2].startswith("At the time of your request,"))
        self.assertTrue(all("/starfleetjobs/labels/" in reply[2] for reply in self.sent))

    def test_public_attempt_is_not_repeated_after_lost_signer_ack_and_clear(self):
        frame = event(1, HANDLE, author=OUTSIDER)
        self.threads[post_uri(OUTSIDER, "post-1")] = thread_for(frame)

        for failure in (OSError, KeyboardInterrupt):
            with self.subTest(failure=failure.__name__):
                path = self.path.with_name(f"{failure.__name__}.sqlite3")
                active = {}
                writes = []

                def assign(did, value, *, expected):
                    self.assertIsNone(expected)
                    active[did] = value
                    writes.append(did)
                    raise failure("lost signer acknowledgment")

                def worker(inbox):
                    return Pilot(inbox, self.allowed, JOBS, public_claims=True, read=self.read,
                                 assign=assign, send=self.send, vacancy=lambda: "Available assignment.",
                                 now=lambda: NOW)

                with Inbox(path, BOT, "test") as inbox:
                    inbox.ingest_many([frame], self.allowed, public_claims=True)
                    if failure is OSError:
                        self.assertEqual(worker(inbox).run_one(), "unknown")
                    else:
                        with self.assertRaises(KeyboardInterrupt):
                            worker(inbox).run_one()
                self.assertIn(OUTSIDER, active)
                del active[OUTSIDER]
                with Inbox(path, BOT, "test") as inbox:
                    inbox.ingest_many([frame], self.allowed, public_claims=True)
                    if failure is KeyboardInterrupt:
                        self.assertEqual(worker(inbox).run_one(), "unknown")
                    self.assertIsNone(worker(inbox).run_one())
                self.assertEqual(writes, [OUTSIDER])
                self.assertEqual(active, {})
                self.assertEqual(self.sent, [])

    def test_public_assignment_retries_if_no_signer_received_the_request(self):
        frame = event(1, HANDLE, author=OUTSIDER)
        self.threads[post_uri(OUTSIDER, "post-1")] = thread_for(frame)
        attempts = []

        def assign(did, value, *, expected):
            attempts.append(did)
            if len(attempts) == 1:
                raise AssignmentUnavailable("connection refused")
            self.assignments.append((did, value, expected))

        with Inbox(self.path, BOT, "test") as inbox:
            inbox.ingest_many([frame], self.allowed, public_claims=True)
            pilot = Pilot(inbox, self.allowed, JOBS, public_claims=True, read=self.read,
                          assign=assign, send=self.send, vacancy=lambda: "Available assignment.", now=lambda: NOW)
            self.assertEqual(pilot.run_one(), "retry")
            self.assertEqual(inbox.next()["state"], "queued")
            self.assertEqual(pilot.run_one(), "sent")
        self.assertEqual(attempts, [OUTSIDER, OUTSIDER])
        self.assertEqual(len(self.assignments), 1)
        self.assertEqual(len(self.sent), 1)

    def test_public_assignment_is_not_requeued_after_the_mention_is_deleted(self):
        frame = event(1, HANDLE, author=OUTSIDER)
        self.threads[post_uri(OUTSIDER, "post-1")] = thread_for(frame)
        deleted = event(2, HANDLE, author=OUTSIDER, key="post-1", operation="delete")
        with Inbox(self.path, BOT, "test") as inbox:
            inbox.ingest_many([frame], self.allowed, public_claims=True)

            def assign(*args, **kwargs):
                inbox.ingest_many([deleted], self.allowed, public_claims=True)
                raise AssignmentUnavailable("connection refused")

            pilot = Pilot(inbox, self.allowed, JOBS, public_claims=True, read=self.read,
                          assign=assign, send=self.send, vacancy=lambda: "Available assignment.", now=lambda: NOW)
            self.assertEqual(pilot.run_one(), "retry")
            self.assertIsNone(pilot.run_one())
        self.assertEqual(self.sent, [])

    def test_public_assignment_is_not_retried_after_a_rate_limited_reply(self):
        frame = event(1, HANDLE, author=OUTSIDER)
        self.threads[post_uri(OUTSIDER, "post-1")] = thread_for(frame)

        def assign(did, value, *, expected):
            self.assignments.append((did, value, expected))

        def send_rate_limited(*_):
            raise RateLimitedError("rate limited")

        with Inbox(self.path, BOT, "test") as inbox:
            inbox.ingest_many([frame], self.allowed, public_claims=True)
            pilot = Pilot(inbox, self.allowed, JOBS, public_claims=True, read=self.read,
                          assign=assign, send=send_rate_limited,
                          vacancy=lambda: "Available assignment.", now=lambda: NOW)
            self.assertEqual(pilot.run_one(), "retry")
        with Inbox(self.path, BOT, "test") as inbox:
            pilot = Pilot(inbox, self.allowed, JOBS, public_claims=True, read=self.read,
                          assign=assign, send=self.send, vacancy=lambda: "Available assignment.", now=lambda: NOW)
            self.assertEqual(pilot.run_one(), "sent")
        self.assertEqual(len(self.assignments), 1)
        self.assertTrue(self.sent[0][2].startswith("You were assigned the Starfleet Job"))

    def test_public_jetstream_filters_collections_but_accepts_any_author(self):
        self.assertEqual(
            jetstream_url("wss://jetstream.us-west.bsky.network", {AUTHOR}, 12, public_claims=True),
            "wss://jetstream.us-west.bsky.network/xrpc/network.bsky.jetstream.subscribeEvents"
            "?collections=app.bsky.feed.post&kinds=commit&cursor=12",
        )

    def test_refetch_skips_edited_and_gated_posts_and_checks_author(self):
        with Inbox(self.path, BOT, "test") as inbox:
            for seq in range(1, 4):
                self.ingest(inbox, event(seq, f"{HANDLE} claim sf-ens-artifact-curator"))
            self.threads[post_uri(AUTHOR, "post-1")]["thread"]["post"]["cid"] = REPLY_CID
            self.threads[post_uri(AUTHOR, "post-2")]["thread"]["post"]["viewer"]["replyDisabled"] = True
            self.threads[post_uri(AUTHOR, "post-3")]["thread"]["post"]["author"]["did"] = OUTSIDER
            for _ in range(3):
                self.worker(inbox).run_one()
        self.assertEqual(self.assignments, [])
        self.assertEqual(self.sent, [])

    def test_unknown_or_nonexplicit_commands_never_assign(self):
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} claim sf-not-a-real-job"))
            self.ingest(inbox, event(2, f"{HANDLE} claim sf-ens-artifact-curator for {OUTSIDER}"))
            self.ingest(inbox, event(3, f"{HANDLE} help me claim sf-ens-artifact-curator"))
            for _ in range(3):
                self.worker(inbox).run_one()
        self.assertEqual(self.assignments, [])
        self.assertEqual(len(self.sent), 3)
        self.assertIn("claim", self.sent[0][2])

    def test_old_events_and_users_removed_from_pilot_are_skipped(self):
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} remove", at=NOW-timedelta(hours=1)))
            self.worker(inbox).run_one()
            self.ingest(inbox, event(2, f"{HANDLE} remove"))
            self.allowed.clear()
            self.worker(inbox).run_one()
        self.assertEqual(self.assignments, [])
        self.assertEqual(self.sent, [])

    def test_top_level_and_nested_replies_use_the_correct_root(self):
        frame = event(1, f"{HANDLE} vacancy")
        root = post_uri(OUTSIDER, "root")
        frame["payload"]["record"]["reply"] = {
            "root": {"uri": root, "cid": REPLY_CID},
            "parent": {"uri": post_uri(OUTSIDER, "parent"), "cid": CID},
        }
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, frame)
            self.worker(inbox).run_one()
        self.assertEqual(self.sent[0][0].uri, post_uri(AUTHOR, "post-1"))
        self.assertEqual(self.sent[0][1].uri, root)
        self.assertEqual(self.sent[0][1].cid, REPLY_CID)

    def test_temporary_assignment_failure_leaves_the_oldest_request_pending(self):
        calls = 0

        def flaky(author, value):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError("temporary")
            self.assign(author, value)

        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} claim sf-ens-artifact-curator"))
            self.ingest(inbox, event(2, f"{HANDLE} remove"))
            self.assertEqual(self.worker(inbox, assign=flaky).run_one(), "retry")
        with Inbox(self.path, BOT, "test") as inbox:
            self.worker(inbox, assign=flaky).run_one()
            self.worker(inbox, assign=flaky).run_one()
        self.assertEqual(self.assignments, [(AUTHOR, "sf-ens-artifact-curator"), (AUTHOR, None)])
        self.assertEqual(len(self.sent), 2)

    def test_lost_reply_response_is_reconciled_without_resending_or_reassigning(self):
        uri = post_uri(AUTHOR, "post-1")
        ack = post_uri(BOT, "ack-1")

        def send_then_lose_response(parent, root, text):
            self.sent.append((parent, root, text))
            self.threads[uri]["thread"]["replies"] = [{
                "$type": "app.bsky.feed.defs#threadViewPost",
                "post": {
                    "uri": ack, "cid": REPLY_CID, "author": {"did": BOT},
                    "record": {"$type": "app.bsky.feed.post", "text": text,
                               "reply": {"parent": {"uri": uri, "cid": CID}}},
                },
            }]
            raise AmbiguousWriteError("transport cut out")

        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} claim sf-ens-artifact-curator"))
            self.assertEqual(self.worker(inbox, send=send_then_lose_response).run_one(), "reconcile")
        with Inbox(self.path, BOT, "test") as inbox:
            self.assertEqual(self.worker(inbox).run_one(), "sent")
            self.assertIsNone(self.worker(inbox).run_one())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.assignments, [(AUTHOR, "sf-ens-artifact-curator")])

    def test_unconfirmed_reply_is_parked_if_no_matching_direct_bot_reply(self):
        def lost_response(*args):
            raise AmbiguousWriteError("transport cut out")

        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} remove"))
            self.assertEqual(self.worker(inbox, send=lost_response).run_one(), "reconcile")
        with Inbox(self.path, BOT, "test") as inbox:
            self.assertEqual(self.worker(inbox).run_one(), "unknown")
            self.assertIsNone(self.worker(inbox).run_one())
        self.assertEqual(self.assignments, [(AUTHOR, None)])
        self.assertEqual(self.sent, [])

    def test_cancelled_stream_requests_stay_skipped_even_while_appview_is_stale(self):
        with Inbox(self.path, BOT, "test") as inbox:
            self.ingest(inbox, event(1, f"{HANDLE} claim sf-ens-artifact-curator", key="edited"))
            self.ingest(inbox, event(2, f"{HANDLE} claim sf-ens-artifact-curator", key="deleted"))
            inbox.ingest(event(3, f"{HANDLE} remove", key="edited", operation="update"), self.allowed)
            inbox.ingest(event(4, f"{HANDLE} remove", key="deleted", operation="delete"), self.allowed)
            self.assertIsNone(self.worker(inbox).run_one())
            self.assertEqual(inbox.cursor, 4)
        self.assertEqual(self.assignments, [])
        self.assertEqual(self.sent, [])

    def test_bad_event_rolls_back_cursor_and_later_update_never_enqueues(self):
        with Inbox(self.path, BOT, "test") as inbox:
            payload = event(1, f"{HANDLE} remove")
            payload["payload"].pop("time")
            with self.assertRaises(ValueError):
                inbox.ingest(payload, self.allowed)
            self.assertIsNone(inbox.cursor)
            self.ingest(inbox, event(2, f"{HANDLE} remove", operation="update"))
            self.assertIsNone(self.worker(inbox).run_one())
            self.assertEqual(inbox.cursor, 2)

    def test_job_policy_only_admits_declared_job_codes(self):
        path = self.path.with_suffix(".json")
        path.write_text(
            '{"labelValues":["sf-ens-artifact-curator","sf-posting-uss-defiant"],'
            '"labelValueDefinitions":[{"identifier":"sf-ens-artifact-curator",'
            '"locales":[{"lang":"en","name":"Ens. · Artifact Curator"}]},'
            '{"identifier":"sf-posting-uss-defiant",'
            '"locales":[{"lang":"en","name":"Posting · USS Defiant"}]},'
            '{"identifier":"sf-lt-unpublished","locales":[{"lang":"en","name":"Unpublished"}]}]}'
        )
        self.assertEqual(read_job_policy(path), {"sf-ens-artifact-curator": "Ens. · Artifact Curator"})

    def test_v2_subscription_filters_authors_and_resumes_inclusively(self):
        self.assertEqual(
            jetstream_url("wss://jetstream.us-west.bsky.network", {AUTHOR}, 12),
            "wss://jetstream.us-west.bsky.network/xrpc/network.bsky.jetstream.subscribeEvents"
            "?collections=app.bsky.feed.post&kinds=commit&dids=did%3Aplc%3A" + "b"*24 + "&cursor=12",
        )

    def test_suggestion_uses_existing_tracery_grammar_without_hashtags(self):
        text = suggestion(Path("bots.json"))
        self.assertTrue(text.strip())
        self.assertNotIn("#", text)


if __name__ == "__main__":
    unittest.main()
