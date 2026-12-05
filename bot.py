"""Preview and publish the Star Trek Tracery bots."""

import argparse
from datetime import UTC, datetime
import os
from pathlib import Path
import sqlite3
import sys

from atproto_post import AmbiguousWriteError, BlueskyClient, BlueskyError, PostResult
from atproto_post.text import post_url

from utils.bluesky import Account, AccountError, BOT_ENV, fits_post, get_account, post_facets
from utils.ledger import Ledger, open_ledger
from utils.session_store import use_session
from utils.starfleet_cards import CAPTION, Card, card_slot, render_cards, upload_cards
from utils.tracery import GenerationError, render


CONFIG = Path(__file__).with_name("bots.json")


def verify_account(client: BlueskyClient, account: Account) -> None:
    client.login()
    if not isinstance(client.did, str) or not client.did.startswith("did:") or (
        account.did and client.did != account.did
    ):
        raise AccountError("Bluesky returned a different DID than the configured account")
    if not isinstance(client.handle, str) or client.handle.casefold() != account.handle.casefold():
        raise AccountError("Bluesky returned a different handle than the configured account")


def record_post(ledger: Ledger, run_id: int, part: int, account: Account, post: PostResult) -> None:
    if not isinstance(post.uri, str) or not post.uri.startswith(f"at://{account.did}/"):
        raise AmbiguousWriteError("Bluesky returned an invalid post URI")
    try:
        url = post_url(post.uri, account.handle)
    except ValueError:
        raise AmbiguousWriteError("Bluesky returned an invalid post URI") from None
    ledger.record_post(run_id, part, post.uri, post.cid)
    print(url)


def posting_slot(now: datetime) -> str:
    utc = now.astimezone(UTC)
    return utc.replace(minute=utc.minute // 30 * 30, second=0, microsecond=0).isoformat(timespec="minutes")


def publish(
    bot_id: str,
    account: Account,
    parts: tuple[str, ...],
    ledger: Ledger,
    state: Path,
    *,
    cards: tuple[Card, ...] = (),
    slot: str | None = None,
) -> None:
    slot = slot or posting_slot(datetime.now(UTC))
    run_id = ledger.claim(bot_id, account.did, slot)
    if run_id is None:
        print(f"{bot_id}: already attempted the {slot} slot")
        return

    try:
        with (use_session(state, bot_id, account) as session,
              BlueskyClient(account.pds, account.handle, account.app_password, langs=["en"], **session) as client):
            verify_account(client, account)
            extras = {"embed": upload_cards(client, cards)} if cards else {}
            root = parent = client.post(parts[0], post_facets(parts[0]), **extras)
            record_post(ledger, run_id, 1, account, root)
            for index, text in enumerate(parts[1:], 2):
                if not parent.cid:
                    raise AccountError("Bluesky confirmed a post without its CID, so the thread stopped")
                parent = client.reply_to(parent, text, post_facets(text), root=root)
                record_post(ledger, run_id, index, account, parent)
    except AmbiguousWriteError:
        raise
    except (AccountError, BlueskyError, GenerationError):
        ledger.finish(run_id, "failed")
        raise
    ledger.finish(run_id, "posted")


def default_state_db() -> Path:
    if state_directory := os.getenv("STATE_DIRECTORY"):
        return Path(state_directory) / "posts.sqlite3"
    state_home = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return state_home / "bot-bot-bot" / "posts.sqlite3"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG, help="Bot grammar configuration")
    parser.add_argument("--state-db", type=Path, help="Override the publishing ledger path")
    parser.add_argument("--cards-out", type=Path, help="Directory for preview-cards PNGs and alt text")
    parser.add_argument("command", choices=["preview", "whoami", "publish", "preview-cards", "publish-cards"])
    parser.add_argument("bot", choices=BOT_ENV)
    args = parser.parse_args(argv)
    card_command = args.command in {"preview-cards", "publish-cards"}
    if card_command and args.bot != "starfleet-jobs":
        parser.error("LCARS cards are available for starfleet-jobs")
    if (args.command == "preview-cards") != (args.cards_out is not None):
        parser.error("--cards-out is required for preview-cards and only used with that command")
    state_db = args.state_db or default_state_db()

    try:
        if args.command == "whoami":
            account = get_account(args.bot, require_did=False)
            with (use_session(state_db.parent, args.bot, account) as session,
                  BlueskyClient(account.pds, account.handle, account.app_password,
                                langs=["en"], **session) as client):
                verify_account(client, account)
                print(client.handle, client.did)
            return 0

        slot = card_slot(datetime.now(UTC)) if card_command else None
        cards = render_cards(args.config) if card_command else ()
        if args.command == "preview-cards":
            args.cards_out.mkdir(parents=True, exist_ok=True)
            for number, card in enumerate(cards, 1):
                (args.cards_out / f"{number}.png").write_bytes(card.png)
                (args.cards_out / f"{number}-alt.txt").write_text(card.alt + "\n", encoding="utf-8")
            print(f"Rendered {len(cards)} different LCARS notices with alt text to {args.cards_out}")
            return 0
        parts = (CAPTION,) if cards else render(args.config, args.bot, fits_post)
        if args.command == "preview":
            print("\n\n".join(parts))
            return 0

        account = get_account(args.bot, require_did=True)
        with open_ledger(state_db) as ledger:
            publish(args.bot, account, parts, ledger, state_db.parent, cards=cards, slot=slot)
    except AmbiguousWriteError:
        print(f"{args.bot}: ambiguous Bluesky write. Inspect the timeline before acting", file=sys.stderr)
        return 1
    except BlueskyError as error:
        status = f" (HTTP {error.status})" if error.status else ""
        print(f"{args.bot}: Bluesky request failed{status}", file=sys.stderr)
        return 1
    except (AccountError, GenerationError) as error:
        print(f"{args.bot}: {error}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print(f"{args.bot}: could not access local posting state", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
