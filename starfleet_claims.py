"""Receive Starfleet Jobs mentions and process opt-in label claims."""

import argparse
from contextlib import contextmanager
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory
from time import sleep

import httpx
from atproto_post import BlueskyClient, BlueskyError

from bot import CONFIG, default_state_db, verify_account
from utils.bluesky import AccountError, get_account
from utils.claims import (
    AssignmentRejected, Inbox, NOT_FOUND, POST, Pilot, jetstream_url, member, read_assignment_policy,
    suggestion, utc_time, valid_did,
)
from utils.session_store import use_session
from utils.tracery import GenerationError


JETSTREAM = "wss://jetstream.us-west.bsky.network"
APPVIEW = "did:web:api.bsky.app#bsky_appview"
BOT_ID = "starfleet-jobs"
NOTIFICATIONS = "bsky-notifications"


class AppView:
    def __init__(self, http: httpx.Client, pds: str, access_token):
        self.http = http
        self.endpoint = f"{pds.rstrip('/')}/xrpc"
        self.access_token = access_token

    def __call__(self, uri: str, *, depth: int):
        try:
            response = self.http.get(
                self.endpoint + "/app.bsky.feed.getPostThread", params={"uri": uri, "depth": depth, "parentHeight": 0},
                headers={"Authorization": f"Bearer {self.access_token()}", "Atproto-Proxy": APPVIEW},
            )
            if response.status_code in (400, 404) and member(response.json(), "error") == "NotFound":
                return {"thread": {"$type": NOT_FOUND, "uri": uri, "notFound": True}}
            response.raise_for_status()
            result = response.json()
            if not isinstance(member(result, "thread"), dict):
                raise OSError("AppView response did not contain a thread")
            return result
        except (httpx.HTTPError, ValueError) as error:
            raise OSError("AppView read failed") from error


    def notifications(self, cursor):
        params = {"limit": 100, "reasons": ["mention", "reply"]}
        if cursor:
            params["cursor"] = cursor
        try:
            response = self.http.get(
                self.endpoint + "/app.bsky.notification.listNotifications", params=params,
                headers={"Authorization": f"Bearer {self.access_token()}", "Atproto-Proxy": APPVIEW},
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise OSError("Bluesky notifications read failed") from error


class LabelerSocket:
    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        mode = self.path.lstat().st_mode
        if not stat.S_ISSOCK(mode) or stat.S_IMODE(mode) != 0o600:
            raise OSError("The labeler needs a private 0600 Unix socket")
        self.client = httpx.Client(
            transport=httpx.HTTPTransport(uds=str(self.path)),
            base_url="http://labeler", timeout=5,
        )
        return self

    def __exit__(self, *exc):
        self.client.close()

    def __call__(self, did: str, value: str | None, *, slot: str = "job"):
        path = {"job": "/assignment", "posting": "/assignment/posting"}[slot]
        try:
            response = self.client.put(path, json={"did": did, "value": value})
            if response.status_code == 400 and member(response.json(), "error") == "InvalidAssignment":
                raise AssignmentRejected
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise OSError("Private labeler request failed") from error
        if (not isinstance(result, dict) or "value" not in result or result["value"] != value
                or type(result.get("changed")) is not bool):
            raise OSError("Assignment response did not confirm the requested value")


@contextmanager
def single_process(path: Path, action: str):
    lock = path.with_name(f"{path.name}.{action}.lock")
    descriptor = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def listen(inbox, origin: str, allowed: set[str]):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    while True:
        url = jetstream_url(origin, allowed, inbox.cursor)
        try:
            with connect(url, subprotocols=["xrpc.v1.json"], open_timeout=10, close_timeout=5,
                         max_size=256 * 1024) as stream:
                if stream.subprotocol != "xrpc.v1.json":
                    raise ValueError("Jetstream did not negotiate xrpc.v1.json")
                print(f"Jetstream connected for {len(allowed)} pilot account(s).", flush=True)
                for message in stream:
                    inbox.ingest(json.loads(message), allowed)
        except (OSError, TimeoutError, WebSocketException, ValueError) as error:
            print(f"Jetstream disconnected ({type(error).__name__}). Resuming from the saved cursor.",
                  file=sys.stderr)
        sleep(3)


@contextmanager
def connected_worker(args, inbox, allowed, account):
    state = args.session_dir or default_state_db().parent
    with use_session(state, BOT_ID, account) as options:
        current = options["session"]

        def keep_session(session):
            nonlocal current
            options["on_session"](session)
            current = session

        def access_token():
            if current is None or current.did != account.did:
                raise AccountError("No verified pilot session")
            return current.access_jwt

        with (
            httpx.Client(timeout=10) as http,
            BlueskyClient(account.pds, account.handle, account.app_password, langs=["en"], client=http,
                          session=current, on_session=keep_session, max_retries=0) as client,
            LabelerSocket(args.socket) as assign,
        ):
            verify_account(client, account)

            def reply(parent, root, text):
                return client.reply_to(parent, text, root=root).uri

            jobs, postings = read_assignment_policy(args.policy)
            yield Pilot(
                inbox, allowed, jobs, read=AppView(http, account.pds, access_token),
                assign=assign, send=reply, vacancy=lambda: suggestion(args.config), postings=postings,
            )


def work(args, inbox, allowed):
    account = get_account(BOT_ID, require_did=True)
    if account.did != args.bot_did:
        raise AccountError("The pilot bot DID differs from the verified publisher account")
    while True:
        if inbox.next() is None:
            if not args.follow:
                return 0
            sleep(1)
            continue

        try:
            with connected_worker(args, inbox, allowed, account) as pilot:
                status = pilot.run_one()
        except (BlueskyError, OSError):
            status = "retry"

        if status in ("failed", "unknown"):
            print(f"Pilot request outcome {status}. Consult the private inbox.", file=sys.stderr)
        if status == "retry":
            print("Pilot temporarily unable to process the oldest queued request", file=sys.stderr)
            if not args.follow:
                return 1
            sleep(5)
        elif args.follow:
            sleep(1)


def poll(args, inbox, allowed):
    account = get_account(BOT_ID, require_did=True)
    if account.did != args.bot_did:
        raise AccountError("The configured DID differs from the publisher account")
    with connected_worker(args, inbox, allowed, account) as pilot:
        inbox.poll(pilot.read.notifications, pilot.accepts_notification, datetime.now(UTC))
        while (status := pilot.run_one()) is not None:
            if status in ("failed", "unknown"):
                print(f"Claim request outcome {status}. Consult the private inbox.", file=sys.stderr)
            if status == "retry":
                print("Claim processing will retry on the next poll", file=sys.stderr)
                return 1
    return 0


def dry_run(args, allowed):
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    jobs, postings = read_assignment_policy(args.policy)
    with TemporaryDirectory(prefix="starfleet-claims-") as temporary:
        with Inbox(Path(temporary) / "inbox.sqlite3", args.bot_did, "local-fixture") as inbox:
            for frame in fixture["events"]:
                inbox.ingest(frame, allowed)

            def read(uri, *, depth):
                return fixture["threads"][uri]

            def assign(did, value, *, slot="job"):
                action = {"action": "assignment", "did": did, "value": value}
                if slot != "job":
                    action["slot"] = slot
                print(json.dumps(action))

            def send(parent, root, text):
                print(json.dumps({"action": "reply", "parent": parent.uri, "root": root.uri, "text": text}))
                return f"at://{args.bot_did}/{POST}/dry-run"

            clock = {"now": lambda: utc_time(fixture["now"])} if "now" in fixture else {}
            pilot = Pilot(inbox, allowed, jobs, read=read, assign=assign, send=send,
                          vacancy=lambda: suggestion(args.config), postings=postings, **clock)
            while (status := pilot.run_one()) is not None:
                if status in ("retry", "failed", "unknown"):
                    print(f"Dry run ended with outcome {status}", file=sys.stderr)
                    return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bot-did", required=True)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--allow-did", action="append", help="DID of a consenting pilot account")
    scope.add_argument("--public-claims", action="store_true", help="Accept explicit known claims from any author via poll")
    parser.add_argument("--jetstream", default=JETSTREAM, help="Jetstream v2 WebSocket origin")
    parser.add_argument("--inbox", type=Path, help="Private inbox database used by listen and work")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("listen", help="Listen for allowed authors and queue mentions with a cursor")
    worker = commands.add_parser("work", help="Process the queued Jetstream mentions")
    poller = commands.add_parser("poll", help="Read notifications and process opted-in requests once")
    for command in (worker, poller):
        command.add_argument("--socket", type=Path, required=True, help="Private assignment Unix socket")
        command.add_argument("--session-dir", type=Path, help="State directory shared with the scheduled publisher")
    worker.add_argument("--follow", action="store_true", help="Keep waiting for queued requests")
    preview = commands.add_parser("dry-run", help="Run local fixtures without networking or credentials")
    preview.add_argument("fixture", type=Path)
    for command in (worker, poller, preview):
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--config", type=Path, default=CONFIG)
    args = parser.parse_args(argv)
    allowed = set(args.allow_did or [])
    if args.public_claims and args.action != "poll":
        parser.error("--public-claims is only available with poll")
    if not valid_did(args.bot_did) or args.bot_did in allowed or not all(map(valid_did, allowed)):
        parser.error("Provide distinct verified DIDs for the bot and consenting pilot accounts")
    if args.action != "dry-run" and args.inbox is None:
        parser.error("--inbox is required for listen, work and poll")

    try:
        if args.action == "dry-run":
            return dry_run(args, allowed)
        if args.action == "poll":
            with Inbox(args.inbox, args.bot_did, NOTIFICATIONS) as inbox, single_process(args.inbox, "poll"):
                return poll(args, inbox, None if args.public_claims else allowed)
        jetstream_url(args.jetstream, allowed, None)
        with Inbox(args.inbox, args.bot_did, args.jetstream.rstrip("/")) as inbox:
            with single_process(args.inbox, args.action):
                if args.action == "listen":
                    listen(inbox, args.jetstream, allowed)
                else:
                    return work(args, inbox, allowed)
    except KeyboardInterrupt:
        return 0
    except (AccountError, BlueskyError, GenerationError, ValueError) as error:
        print(f"Starfleet pilot {args.action} failed ({type(error).__name__})", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, KeyError, TypeError) as error:
        print(f"Starfleet pilot {args.action} failed ({type(error).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
