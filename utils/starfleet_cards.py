"""Generate a batch of full LCARS notices and attach it to one Bluesky post."""

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
from struct import unpack
import subprocess
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from atproto_post import BlueskyClient, images_embed
import tracery
from tracery.modifiers import base_english

from utils.tracery import GenerationError, load_bot_rules


BOT_ID = "starfleet-jobs"
CARD_COUNT = 4
CAPTION = "Incoming priority transmissions. Four openings across the fleet."
DIMENSIONS = (1080, 1350)
PNG_LIMIT = 1_000_000
ALT_LIMIT = 2000
ALT_PREFIX = "Starfleet Jobs notice on a black LCARS panel framed by lilac, coral, apricot and light-blue rails."
RENDERER = Path(__file__).resolve().parents[1] / "renderer" / "render.cjs"
PACIFIC = ZoneInfo("America/Los_Angeles")


@dataclass(frozen=True)
class Candidate:
    job: str
    station: str
    role: str
    notice: str

    @property
    def alt(self) -> str:
        return ALT_PREFIX + "\n\n" + self.notice


@dataclass(frozen=True)
class Card:
    job: str
    png: bytes
    alt: str


def card_slot(now: datetime) -> str:
    local = now.astimezone(PACIFIC)
    batch = "morning" if local.hour < 12 else "afternoon"
    return f"lcars:{local.date()}:{batch}"


def draw_candidates(config: Path) -> list[Candidate]:
    rules, _ = load_bot_rules(config, BOT_ID)
    # Capture the underlying role separately from the equipment and rank shown
    # on the card. The same job at two stations is still one job in a batch.
    rules["posting_wanted_location"] = [
        template.replace("#engineering_role#", "#engineering_role.cardJob#")
        .replace("#arts_jobs#", "#arts_jobs.cardJob#")
        for template in rules["posting_wanted_location"]
    ]
    rules["posting_wanted"] = [
        template.replace("#ship_or_shipyard#", "#ship_or_shipyard.cardStation#")
        for template in rules["posting_wanted"]
    ]
    candidates = []
    notices = set()
    for _ in range(96):
        jobs = []
        stations = []

        def capture_job(value):
            jobs.append(value.casefold())
            return value

        def capture_station(value):
            stations.append(value)
            return value

        grammar = tracery.Grammar(rules)
        grammar.add_modifiers(base_english | {"cardJob": capture_job, "cardStation": capture_station})
        notice = grammar.flatten("#posting_wanted#").strip()
        paragraphs = notice.split("\n\n")
        if grammar.errors or len(paragraphs) != 5 or len(stations) != 1 or notice in notices:
            continue
        station, = stations
        _, separator, role = paragraphs[1].rpartition(f", {station}: ")
        if not separator or not role or role.endswith("."):
            continue
        if jobs:
            job = jobs[0]
        elif role.startswith("Counselor ("):
            job = "counselor"
        else:
            continue
        card = Candidate(job, station, role, notice)
        if len(card.alt) <= ALT_LIMIT:
            candidates.append(card)
            notices.add(notice)
    return candidates


def validate_cards(cards: tuple[Card, ...]) -> None:
    if (len(cards) != CARD_COUNT or len({card.job for card in cards}) != CARD_COUNT
            or len({card.png for card in cards}) != CARD_COUNT
            or any(not card.job or not card.alt.strip() or len(card.alt) > ALT_LIMIT for card in cards)):
        raise GenerationError("An LCARS batch needs four distinct jobs and images with complete alt text")


def render_cards(config: Path) -> tuple[Card, ...]:
    candidates = draw_candidates(config)
    if len({candidate.job for candidate in candidates}) < CARD_COUNT:
        raise GenerationError("The Starfleet grammar did not generate four different LCARS jobs")
    node = os.getenv("STARFLEET_CARD_NODE", "node")
    environment = {name: os.environ[name] for name in (
        "HOME", "PATH", "TMPDIR", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "PLAYWRIGHT_BROWSERS_PATH",
    ) if name in os.environ}
    with TemporaryDirectory(prefix="starfleet-cards-") as temp:
        directory = Path(temp)
        source = directory / "candidates.json"
        source.write_text(json.dumps([asdict(candidate) for candidate in candidates]), encoding="utf-8")
        try:
            subprocess.run([node, str(RENDERER), str(source), str(directory)], env=environment,
                           check=True, timeout=90)
            picks = json.loads((directory / "picks.json").read_text(encoding="utf-8"))
            cards = []
            for number, index in enumerate(picks, 1):
                png = (directory / f"{number}.png").read_bytes()
                if (not 24 <= len(png) <= PNG_LIMIT or png[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                        or unpack(">II", png[16:24]) != DIMENSIONS):
                    raise GenerationError("The LCARS renderer produced an invalid PNG")
                candidate = candidates[index]
                cards.append(Card(candidate.job, png, candidate.alt))
        except (OSError, subprocess.SubprocessError, ValueError, IndexError, TypeError) as error:
            raise GenerationError("Could not render the four LCARS cards") from error
    batch = tuple(cards)
    validate_cards(batch)
    return batch


def upload_cards(client: BlueskyClient, cards: tuple[Card, ...]) -> dict:
    validate_cards(cards)
    return images_embed([
        (client.upload_blob(card.png, "image/png"), card.alt, DIMENSIONS) for card in cards
    ])
