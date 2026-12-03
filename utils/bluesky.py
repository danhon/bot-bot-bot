"""Limits, credentials and facets for the fleet's Bluesky client."""

from dataclasses import dataclass, field
import os
import re
from urllib.parse import urlsplit

from atproto_post.text import byte_index, fits, graphemes, links_in


BOT_ENV = {
    "starfleet-jobs": "STARFLEET_JOBS",
    "grand-designs": "GRAND_DESIGNS",
}
HASHTAG = re.compile(r"(?<![\w@#])#(\w+)(?![\w-]|\.\w)")


class AccountError(Exception):
    """The configured Bluesky account could not be used."""


@dataclass(frozen=True)
class Account:
    handle: str
    app_password: str = field(repr=False)
    pds: str
    did: str


def get_account(bot_id: str, *, require_did: bool) -> Account:
    prefix = BOT_ENV[bot_id]
    handle = os.getenv(f"{prefix}_HANDLE", "").strip()
    app_password = os.getenv(f"{prefix}_APP_PASSWORD", "").strip()
    did = os.getenv(f"{prefix}_DID", "").strip()
    pds = os.getenv(f"{prefix}_PDS", "").strip() or "https://bsky.social"
    if not handle or not app_password:
        raise AccountError(f"Set {prefix}_HANDLE and {prefix}_APP_PASSWORD")
    if (require_did or did) and not did.startswith("did:"):
        raise AccountError(f"Set {prefix}_DID to the verified account DID")
    try:
        url = urlsplit(pds)
        valid_pds = url.scheme == "https" and url.hostname and not (
            url.username or url.password or url.query or url.fragment or url.path.rstrip("/")
        )
    except ValueError:
        valid_pds = False
    if not valid_pds:
        raise AccountError(f"{prefix}_PDS must be an HTTPS origin")
    return Account(handle, app_password, pds, did)


def fits_post(text: str) -> bool:
    return fits(text) and len(text.encode("utf-8")) <= 3000


def post_facets(text: str) -> list[dict]:
    links = links_in(text)
    tags = []
    for match in HASHTAG.finditer(text):
        name = match[1]
        if graphemes(name) > 64 or len(name.encode("utf-8")) > 640:
            continue
        span = byte_index(text, *match.span())
        if any(span["byteStart"] < link["index"]["byteEnd"]
               and link["index"]["byteStart"] < span["byteEnd"] for link in links):
            continue
        tags.append({"index": span, "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": name}]})
    return sorted(links + tags, key=lambda facet: facet["index"]["byteStart"])
