"""Compose one complete draft through the shared grammar compiler."""

from collections.abc import Callable
from pathlib import Path

import tracery
from tracery.modifiers import base_english

from tracery_workbench.compiler import GenerationError, load_config, read_json5, split_parts


def render(
    config: Path,
    bot_id: str,
    accepts: Callable[[str], bool],
    *,
    attempts: int = 30,
) -> tuple[str, ...]:
    compiled = load_config(config, bot_id, keep_sources=False)
    for _ in range(attempts):
        grammar = tracery.Grammar(compiled.rules)
        grammar.add_modifiers(base_english)
        try:
            text = grammar.flatten("#origin#").strip()
        except RecursionError as error:
            raise GenerationError(f"Tracery expansion exceeded its recursion limit for {bot_id}") from error
        parts = split_parts(text, compiled.threaded)
        if parts and all(part and accepts(part) for part in parts):
            return parts
    raise GenerationError(f"No {bot_id} draft fit Bluesky after {attempts} attempts")
