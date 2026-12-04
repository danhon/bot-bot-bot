"""Pure Bluesky text rules shared by previews, replies, and publishers."""

import re

from atproto_post.text import fits


HASHTAG = re.compile(r"(?<![\w@#])#(\w+)(?![\w-]|\.\w)")


def fits_post(text: str) -> bool:
    return fits(text) and len(text.encode("utf-8")) <= 3000


def strip_hashtags(text: str) -> str:
    return HASHTAG.sub("", text).replace("#", "").strip()
