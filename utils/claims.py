"""Validate Starfleet mentions and process a durable inbox one request at a time."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from urllib.parse import urlencode, urlsplit

from atproto_post import AmbiguousWriteError, BlueskyError, PostRef, RateLimitedError

from utils.bluesky import HASHTAG, fits_post
from utils.tracery import render


POST = "app.bsky.feed.post"
MENTION = "app.bsky.richtext.facet#mention"
JS_COMMIT = "network.bsky.jetstream.subscribeEvents#commit"
THREAD = "app.bsky.feed.defs#threadViewPost"
NOT_FOUND = "app.bsky.feed.defs#notFoundPost"
DID = r"did:(?:plc:[a-z2-7]{24}|web:[a-zA-Z0-9._:%-]+)"
POST_URI = rf"at://({DID})/app\.bsky\.feed\.post/[A-Za-z0-9._~:-]{{1,512}}"
JOB = r"sf-(?:ens|ltjg|lt|ltcmdr|cmdr)-[a-z-]{1,90}"
POSTING = r"sf-posting-[a-z-]{1,89}"
MAX_AGE = timedelta(minutes=15)
INDEX_GRACE = timedelta(seconds=30)
NOTIFICATION_OVERLAP = timedelta(minutes=1)
USAGE = "Mention me with claim <job-code>, switch <job-code>, or remove. Choose a code from the Starfleet Jobs catalog."


class AssignmentRejected(Exception):
    """The labeler explicitly rejected the assignment."""


def valid_did(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 256 and re.fullmatch(DID, value) is not None


def member(value, key):
    return value.get(key) if isinstance(value, dict) else None


def mention_body(record, bot_did: str) -> str | None:
    text = member(record, "text")
    facets = member(record, "facets")
    if not isinstance(text, str) or not isinstance(facets, list):
        return None
    encoded = text.encode()
    matches = set()
    for facet in facets:
        features = member(facet, "features")
        index = member(facet, "index")
        if not isinstance(features, list) or not any(
            member(feature, "$type") == MENTION and member(feature, "did") == bot_did for feature in features
        ):
            continue
        start, end = member(index, "byteStart"), member(index, "byteEnd")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(encoded):
            continue
        try:
            before = encoded[:start].decode()
            token = encoded[start:end].decode()
            after = encoded[end:].decode()
        except UnicodeDecodeError:
            continue
        if (re.fullmatch(r"@[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", token)
                and not re.search(r"[\w@.-]$", before)
                and not re.match(r"[\w-]|\.[a-zA-Z0-9]", after)):
            matches.add((start, end))
    if len(matches) != 1:
        return None
    start, end = matches.pop()
    return (encoded[:start] + b" " + encoded[end:]).decode().strip()


def strong_ref(record) -> PostRef | None:
    uri, cid = member(record, "uri"), member(record, "cid")
    if (isinstance(uri, str) and re.fullmatch(POST_URI, uri)
            and isinstance(cid, str) and re.fullmatch(r"[a-zA-Z0-9]{16,128}", cid)):
        return PostRef(uri, cid)
    return None


def utc_time(value) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Expected a Jetstream event timestamp")
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("Expected a timezone-aware Jetstream event timestamp")
    return timestamp.astimezone(UTC)


def jetstream_url(origin: str, allowed: set[str], cursor: int | None) -> str:
    endpoint = urlsplit(origin)
    if (endpoint.scheme != "wss" or not endpoint.hostname or endpoint.username or endpoint.password
            or endpoint.path not in ("", "/") or endpoint.query or endpoint.fragment):
        raise ValueError("Jetstream must be a wss origin")
    if not allowed or len(allowed) > 10_000 or not all(map(valid_did, allowed)):
        raise ValueError("Configure valid DIDs for the consenting pilot accounts")
    query = [("collections", POST), ("kinds", "commit"), *[("dids", did) for did in sorted(allowed)]]
    if cursor is not None:
        query.append(("cursor", str(cursor)))
    return f"{origin.rstrip('/')}/xrpc/network.bsky.jetstream.subscribeEvents?{urlencode(query)}"


def read_assignment_policy(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    values = member(document, "labelValues")
    definitions = member(document, "labelValueDefinitions")
    if not isinstance(values, list) or not isinstance(definitions, list):
        raise ValueError("The label policy must declare values and their display names")

    def read_names(pattern):
        codes = {value for value in values if isinstance(value, str) and re.fullmatch(pattern, value)}
        names = {}
        for definition in definitions:
            code = member(definition, "identifier")
            locales = member(definition, "locales")
            if not isinstance(code, str) or code not in codes or not isinstance(locales, list):
                continue
            for locale in locales:
                name = member(locale, "name")
                if member(locale, "lang") == "en" and isinstance(name, str) and name.strip():
                    names[code] = name.replace("#", "").strip()
                    break
        if names.keys() != codes:
            raise ValueError("The label policy needs an English name for every declared assignment code")
        return names

    jobs = read_names(JOB)
    if not jobs:
        raise ValueError("The label policy must declare at least one job code")
    return jobs, read_names(POSTING)


def read_job_policy(path: Path) -> dict[str, str]:
    return read_assignment_policy(path)[0]


def strip_hashtags(text: str) -> str:
    return HASHTAG.sub("", text).replace("#", "").strip()


def suggestion(config: Path) -> str:
    text, = render(config, "starfleet-jobs", fits_post)
    return strip_hashtags(text)


def command_words(body):
    return body.casefold().removesuffix(".").split()


def is_known_claim(body, jobs, postings):
    match command_words(body):
        case ["remove"]:
            return True
        case ["claim" | "switch", code]:
            return code in jobs
        case ["posting", code]:
            return bool(postings) and (code == "remove" or code in postings)
        case _:
            return False


def notification_mentions(fetch, bot_did, start, end, accept):
    cursor = None
    seen_cursors = set()
    while True:
        page = fetch(cursor)
        notes = member(page, "notifications")
        if not isinstance(notes, list):
            raise ValueError("Expected a Bluesky notification page")
        older = bool(notes)
        for note in notes:
            indexed = utc_time(member(note, "indexedAt"))
            if indexed < start:
                continue
            older = False
            if indexed >= end or member(note, "reason") not in ("mention", "reply"):
                continue
            ref = strong_ref(note)
            author = member(member(note, "author"), "did")
            record = member(note, "record")
            if (ref is None or not valid_did(author) or author == bot_did
                    or ref.uri.split("/")[2] != author or member(record, "$type") != POST):
                continue
            body = mention_body(record, bot_did)
            if body is not None and accept(author, body):
                delta = indexed - datetime(1970, 1, 1, tzinfo=UTC)
                seq = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
                yield ref.uri, ref.cid, author, seq, indexed.isoformat()
        cursor = member(page, "cursor")
        if older or not cursor:
            return
        if not isinstance(cursor, str) or cursor in seen_cursors:
            raise ValueError("Bluesky returned an invalid or repeated notification cursor")
        seen_cursors.add(cursor)


SCHEMA = """
CREATE TABLE IF NOT EXISTS notification_scan (
    id INTEGER PRIMARY KEY CHECK (id = 1), started TEXT NOT NULL, covered_through TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stream (
    id INTEGER PRIMARY KEY CHECK (id = 1), bot_did TEXT NOT NULL, source TEXT NOT NULL, cursor INTEGER
);
CREATE TABLE IF NOT EXISTS inbox (
    uri TEXT PRIMARY KEY, cid TEXT NOT NULL, author TEXT NOT NULL, seq INTEGER NOT NULL,
    event_time TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
    reply_text TEXT, reply_uri TEXT
);
CREATE INDEX IF NOT EXISTS queued_inbox ON inbox (state, seq);
"""


class Inbox:
    def __init__(self, path: Path, bot_did: str, source: str):
        if not valid_did(bot_did):
            raise ValueError("Configure the bot's verified DID")
        self.path = path
        self.bot_did = bot_did
        self.source = source

    def __enter__(self):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        descriptor = os.open(self.path, os.O_RDONLY | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid():
                raise OSError("The inbox must be an owner-only regular file")
        finally:
            os.close(descriptor)
        self.db = sqlite3.connect(self.path, timeout=10)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode = WAL")
            self.db.executescript(SCHEMA)
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO stream VALUES (1, ?, ?, NULL)", (self.bot_did, self.source))
                row = self.db.execute("SELECT bot_did, source FROM stream WHERE id = 1").fetchone()
                if tuple(row) != (self.bot_did, self.source):
                    raise ValueError("The inbox belongs to another bot or intake source")
        except BaseException:
            self.db.close()
            raise
        return self

    def __exit__(self, *exc):
        self.db.close()

    @property
    def cursor(self) -> int | None:
        return self.db.execute("SELECT cursor FROM stream WHERE id = 1").fetchone()[0]

    def ingest(self, frame, allowed: set[str]):
        payload = member(frame, "payload")
        seq = member(payload, "seq")
        if member(frame, "$type") != "message" or member(payload, "$type") != JS_COMMIT:
            raise ValueError("Expected a Jetstream v2 commit message")
        if type(seq) is not int or not 0 <= seq < 2**63:
            raise ValueError("Invalid Jetstream v2 sequence")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            cursor = self.cursor
            if cursor is not None and seq <= cursor:
                return
            event_time = utc_time(payload.get("time"))
            author = payload.get("did")
            operation = payload.get("operation")
            key = payload.get("rkey")
            is_author_post = (payload.get("collection") == POST and valid_did(author) and author != self.bot_did
                              and isinstance(key, str))
            if (is_author_post and operation == "create" and author in allowed
                    and mention_body(payload.get("record"), self.bot_did) is not None):
                candidate = {"uri": f"at://{author}/{POST}/{key}", "cid": payload.get("cid")}
                reference = strong_ref(candidate)
                if reference is None:
                    raise ValueError("Invalid record reference for a pilot mention")
                self.db.execute(
                    "INSERT INTO inbox (uri, cid, author, seq, event_time) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (uri) DO NOTHING",
                    (reference.uri, reference.cid, author, seq, event_time.isoformat()),
                )
            if is_author_post and operation in ("update", "delete"):
                self.db.execute(
                    "UPDATE inbox SET state = 'skipped' WHERE uri = ? AND state = 'queued'",
                    (f"at://{author}/{POST}/{key}",),
                )
            self.db.execute("UPDATE stream SET cursor = ? WHERE id = 1", (seq,))

    def poll(self, fetch, accept, end):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO notification_scan VALUES (1, ?, ?)",
                            (end.isoformat(), end.isoformat()))
        first, previous = self.db.execute(
            "SELECT started, covered_through FROM notification_scan WHERE id = 1"
        ).fetchone()
        through = utc_time(previous)
        if through >= end:
            return
        start = max(utc_time(first), through - NOTIFICATION_OVERLAP, end - MAX_AGE)
        pending = list(notification_mentions(fetch, self.bot_did, start, end, accept))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.executemany(
                "INSERT INTO inbox (uri, cid, author, seq, event_time) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (uri) DO NOTHING", pending,
            )
            self.db.execute("UPDATE notification_scan SET covered_through = ? WHERE id = 1", (end.isoformat(),))

    def next(self):
        return self.db.execute(
            "SELECT * FROM inbox WHERE state IN ('queued', 'sending') ORDER BY seq, uri LIMIT 1"
        ).fetchone()

    def record(self, item, state: str, *, text: str | None = None, reply: str | None = None,
               before: str | None = None):
        with self.db:
            update = self.db.execute(
                "UPDATE inbox SET state = ?, reply_text = COALESCE(?, reply_text), reply_uri = ? "
                "WHERE uri = ? AND (? IS NULL OR state = ?)",
                (state, text, reply, item["uri"], before, before),
            )
        return state if update.rowcount else "skipped"


class Pilot:
    def __init__(self, inbox, allowed, jobs, *, read, assign, send, vacancy, postings=None,
                 now=lambda: datetime.now(UTC)):
        self.inbox = inbox
        self.allowed = allowed
        self.jobs = jobs
        self.postings = {} if postings is None else postings
        self.read = read
        self.assign = assign
        self.send = send
        self.vacancy = vacancy
        self.now = now

    def accepts_notification(self, author, body):
        if self.allowed is None:
            return is_known_claim(body, self.jobs, self.postings)
        return author in self.allowed

    def run_one(self):
        item = self.inbox.next()
        if item is None:
            return None
        try:
            if item["state"] == "sending":
                return self.reconcile(item)
            return self.process(item)
        except RateLimitedError:
            return "retry"
        except OSError:
            return "retry"

    def process(self, item):
        age = self.now() - utc_time(item["event_time"])
        author = item["author"]
        if (self.allowed is not None and author not in self.allowed
                or not -timedelta(seconds=30) <= age <= MAX_AGE):
            return self.inbox.record(item, "skipped")

        thread = member(self.read(item["uri"], depth=0), "thread")
        if member(thread, "$type") == NOT_FOUND and age < INDEX_GRACE:
            return "retry"
        post = member(thread, "post")
        expected = PostRef(item["uri"], item["cid"])
        view = member(post, "viewer")
        profile = member(post, "author")
        relation = member(profile, "viewer")
        if (member(thread, "$type") != THREAD or strong_ref(post) != expected
                or member(profile, "did") != author or member(view, "replyDisabled")
                or any(member(relation, field) for field in ("blocking", "blockedBy", "muted"))):
            return self.inbox.record(item, "skipped")

        record = member(post, "record")
        body = mention_body(record, self.inbox.bot_did)
        root = expected if isinstance(record, dict) and "reply" not in record else strong_ref(
            member(member(record, "reply"), "root")
        )
        if body is None or root is None or not self.accepts_notification(author, body):
            return self.inbox.record(item, "skipped")
        current = self.inbox.next()
        if current is None or current["uri"] != item["uri"] or current["state"] != "queued":
            return "skipped"
        try:
            reply = self.response(author, body)
        except AssignmentRejected:
            return self.inbox.record(item, "failed")
        if not reply or not fits_post(reply):
            return self.inbox.record(item, "failed")

        if self.inbox.record(item, "sending", text=reply, before="queued") != "sending":
            return "skipped"
        try:
            reply_uri = self.send(expected, root, reply)
        except AmbiguousWriteError:
            return "reconcile"
        except RateLimitedError:
            self.inbox.record(item, "queued")
            return "retry"
        except BlueskyError as error:
            if error.status is not None and 400 <= error.status < 500:
                return self.inbox.record(item, "failed")
            return "reconcile"
        if isinstance(reply_uri, str) and reply_uri.startswith(f"at://{self.inbox.bot_did}/{POST}/"):
            return self.inbox.record(item, "sent", reply=reply_uri)
        return "reconcile"

    def response(self, author: str, body: str) -> str:
        words = command_words(body)
        if words and words[0] == "posting":
            if not self.postings:
                return "Posting claims are currently closed."
            if words == ["posting", "remove"]:
                self.assign(author, None, slot="posting")
                return "Your Starfleet Posting label is cleared."
            if len(words) == 2 and words[1] in self.postings:
                code = words[1]
                self.assign(author, code, slot="posting")
                return f"Your Starfleet label is {self.postings[code]}. Mention me with posting remove to clear it."
            return "Mention me with posting <posting-code> or posting remove. Choose a code from the Posting catalog."
        if words == ["remove"]:
            self.assign(author, None)
            return "Your Starfleet job label is cleared."
        if words and words[0] in ("claim", "switch", "remove"):
            if len(words) == 2 and words[0] in ("claim", "switch") and words[1] in self.jobs:
                code = words[1]
                self.assign(author, code)
                return f"Your Starfleet job is {self.jobs[code]}. Mention me with remove to clear it."
            return USAGE
        return strip_hashtags(self.vacancy())

    def reconcile(self, item):
        thread = member(self.read(item["uri"], depth=1), "thread")
        replies = member(thread, "replies")
        for reply in replies if isinstance(replies, list) else []:
            post = member(reply, "post")
            record = member(post, "record")
            reference = strong_ref(post)
            if (reference and reference.uri.startswith(f"at://{self.inbox.bot_did}/{POST}/")
                    and member(member(post, "author"), "did") == self.inbox.bot_did
                    and member(record, "text") == item["reply_text"]
                    and strong_ref(member(member(record, "reply"), "parent")) == PostRef(item["uri"], item["cid"])):
                return self.inbox.record(item, "sent", reply=reference.uri)
        return self.inbox.record(item, "unknown")
