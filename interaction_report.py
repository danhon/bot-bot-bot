"""Email one hourly summary of inbound Bluesky notifications for both bots."""

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from atproto_post import BlueskyClient, BlueskyError

from bot import verify_account
from utils import sonde_mail_layout as layout
from utils.bluesky import AccountError, get_account
from utils.session_store import use_session


BOT_NAMES = {
    "starfleet-jobs": "Starfleet Jobs",
    "grand-designs": "Star Trek: Grand Designs",
}
REASONS = {
    "like": "likes", "repost": "reposts", "reply": "replies",
    "quote": "quotes", "mention": "mentions", "follow": "follows",
}
PACIFIC = ZoneInfo("America/Los_Angeles")
HOUR = timedelta(hours=1)
ACTION_LABELS = {
    "like": "Liked", "repost": "Reposted", "reply": "Replied",
    "quote": "Quoted", "mention": "Mentioned", "follow": "Followed",
}

# Keep the fleet's immediate sender, credential handling and subprocess timeout.
# Its CLI accepts text only, while send_now accepts both MIME parts.
DELIVER = """
import json
import runpy
import sys

subject, text, html = json.load(sys.stdin)
send_now = runpy.run_path(sys.argv[1])["send_now"]
raise SystemExit(0 if send_now(subject, text, html=html) else 1)
"""


@dataclass(frozen=True)
class Interaction:
    reason: str
    actor: str
    time: datetime
    url: str


def post_link(uri: str) -> str | None:
    parts = uri.removeprefix("at://").split("/")
    if uri.startswith("at://") and len(parts) == 3 and parts[1] == "app.bsky.feed.post":
        return f"https://bsky.app/profile/{quote(parts[0], safe=':')}/post/{quote(parts[2], safe='')}"
    return None


def collect(fetch_page, start: datetime, end: datetime) -> list[Interaction]:
    """Walk newest-first to a time boundary, as in Sonde's interaction sync."""
    cursor = None
    seen = set()
    seen_cursors = set()
    events = []
    while True:
        page = fetch_page(cursor)
        for note in page["notifications"]:
            when = datetime.fromisoformat(note["indexedAt"])
            if when < start:
                return events
            reason = note["reason"]
            key = (reason, note["uri"])
            if when >= end or reason not in REASONS or key in seen:
                continue
            seen.add(key)
            author = note["author"]
            actor = author.get("handle") or author["did"]
            profile = f"https://bsky.app/profile/{quote(actor, safe=':')}"
            url = post_link(note["uri"]) or post_link(note.get("reasonSubject") or "") or profile
            events.append(Interaction(reason, actor, when, url))
        cursor = page.get("cursor")
        if not cursor:
            return events
        if cursor in seen_cursors:
            raise ValueError("Bluesky repeated a notification cursor")
        seen_cursors.add(cursor)


def notification_error(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    code = body.get("error") if isinstance(body, dict) else None
    if isinstance(code, str) and len(code) <= 64 and code.isascii() and code.isalnum():
        return code
    return None


def read_account(bot_id: str, start: datetime, end: datetime, state_dir: Path) -> list[Interaction]:
    account = get_account(bot_id, require_did=True)
    with use_session(state_dir, bot_id, account) as saved:
        session = saved["session"]

        def remember(updated):
            nonlocal session
            saved["on_session"](updated)
            session = updated

        def authenticate(existing):
            with BlueskyClient(account.pds, account.handle, account.app_password, langs=["en"],
                               session=existing, on_session=remember, timeout=10) as client:
                verify_account(client, account)
            if session is None:
                raise AccountError("Bluesky did not return a usable session")

        authenticate(session)
        url = f"{account.pds.rstrip('/')}/xrpc/app.bsky.notification.listNotifications"
        signed_in_again = False
        retry_delays = iter((1, 3))  # Per account, so a paginated walk has a bounded retry cost.
        with httpx.Client(timeout=12) as client:
            def fetch_page(cursor):
                nonlocal signed_in_again
                params = {"limit": 100, "cursor": cursor} if cursor else {"limit": 100}
                while True:
                    headers = {"Authorization": f"Bearer {session.access_jwt}"}
                    response = client.get(url, params=params, headers=headers)
                    if not signed_in_again and (
                        response.status_code == 401 or
                        (response.status_code == 400 and notification_error(response) in ("ExpiredToken", "InvalidToken"))
                    ):
                        # The token can expire after verification. Keep the current page.
                        authenticate(None)
                        signed_in_again = True
                        continue
                    if response.status_code in (502, 503, 504):
                        delay = next(retry_delays, None)
                        if delay is not None:
                            time.sleep(delay)
                            continue
                    response.raise_for_status()
                    return response.json()

            return collect(fetch_page, start, end)


def compose_report(start: datetime, end: datetime,
                   accounts: dict[str, list[Interaction]]) -> tuple[str, str, str]:
    count = sum(map(len, accounts.values()))
    subject = f"Star Trek bots — {count} interaction{'s' if count != 1 else ''}"
    start_label, end_label = (time.astimezone(PACIFIC).strftime("%b %d, %H:%M %Z") for time in (start, end))
    window = f"Bluesky activity from {start_label} to {end_label}."
    lines = [window]
    html = [layout.page(subject), layout.headline(subject, window)]
    for name, events in accounts.items():
        counts = Counter(event.reason for event in events)
        tally = ", ".join(f"{counts[reason]} {label}" for reason, label in REASONS.items() if counts[reason])
        tally = tally or "No interactions."
        lines.extend(("", name, tally))
        html.append(layout.card_open(layout.kicker(name) + escape(tally), ""))
        for event in events:
            local_time = event.time.astimezone(PACIFIC).strftime("%b %d %H:%M %Z")
            lines.append(f"- {local_time} · {event.reason} · @{event.actor} · {event.url}")
            detail = f"{ACTION_LABELS[event.reason]} · {local_time}"
            html.append(
                f'<tr><td colspan="2" style="padding:8px 14px 4px;overflow-wrap:anywhere;">'
                f'<div style="font:600 14px/1.35 {layout.SANS};">'
                f'{layout.link(event.url, f"@{event.actor}")}</div>'
                f'<div style="font:12px/1.45 {layout.SANS};color:{layout.MUTED};">'
                f'{escape(detail)}</div></td></tr>'
            )
        html.append('<tr><td colspan="2" style="height:10px;"></td></tr></table></td></tr>')
    html.append(layout.close("https://bsky.app/"))
    return subject, "\n".join(lines) + "\n", "\n".join(html) + "\n"


def send_report(fleet_alert: Path, subject: str, body: str, html: str) -> None:
    subprocess.run(
        [sys.executable, "-I", "-c", DELIVER, str(fleet_alert)],
        input=json.dumps([subject, body, html]), text=True, timeout=70, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def run_report(database: Path, end: datetime, read, send) -> int | None:
    """Return the number of interactions covered, or None if already covered."""
    # Systemd serializes timer runs. The transaction also protects manual reruns.
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        with connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, covered_through TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO checkpoint VALUES (1, ?)", ((end - HOUR).isoformat(),)
            )
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            last = connection.execute("SELECT covered_through FROM checkpoint WHERE id = 1").fetchone()
            start = datetime.fromisoformat(last[0])
            if start >= end:
                return None
            accounts = read(start, end)
            count = sum(map(len, accounts.values()))
            if count:
                send(*compose_report(start, end, accounts))
            connection.execute("UPDATE checkpoint SET covered_through = ? WHERE id = 1", (end.isoformat(),))
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    delivery = parser.add_mutually_exclusive_group(required=True)
    delivery.add_argument("--preview", action="store_true")
    delivery.add_argument("--preview-html", action="store_true")
    delivery.add_argument("--fleet-alert", type=Path)
    args = parser.parse_args()
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    def read(start, stop):
        return {name: read_account(bot_id, start, stop, args.state_dir)
                for bot_id, name in BOT_NAMES.items()}

    def send(subject, body, html):
        send_report(args.fleet_alert, subject, body, html)

    try:
        args.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if args.preview or args.preview_html:
            subject, body, html = compose_report(end - HOUR, end, read(end - HOUR, end))
            if args.preview_html:
                print(html, end="")
            else:
                print(subject, body, sep="\n\n", end="")
        else:
            count = run_report(args.state_dir / "report.sqlite3", end, read, send)
            if count is None:
                print("This hour has already been checked for interactions")
            elif count == 0:
                print(f"No interactions through {end.isoformat()}. Skipped email.")
            else:
                print(f"Sent interaction report through {end.isoformat()}")
    except httpx.HTTPStatusError as exc:
        code = notification_error(exc.response) or "no XRPC error code"
        print(f"Bluesky notifications returned HTTP {exc.response.status_code} ({code})", file=sys.stderr)
        return 1
    except (AccountError, BlueskyError, httpx.HTTPError, OSError, sqlite3.Error,
            subprocess.SubprocessError, ValueError, KeyError) as exc:
        print(f"Interaction report failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
