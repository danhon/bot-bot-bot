"""Load a Tracery grammar and compose one complete draft."""

from collections.abc import Callable
from pathlib import Path

import pyjson5
import tracery
from tracery.modifiers import base_english


class GenerationError(Exception):
    """A grammar could not produce a usable draft."""


def read_json5(path: Path) -> dict:
    try:
        with path.open(encoding="utf-8") as source:
            rules = pyjson5.decode_io(source)
    except (OSError, ValueError, pyjson5.Json5DecoderException) as error:
        raise GenerationError(f"Could not read {path.name}") from error
    if not isinstance(rules, dict):
        raise GenerationError(f"{path.name} must contain an object")
    return rules


def load_bot_rules(config: Path, bot_id: str) -> tuple[dict, bool]:
    bot = read_json5(config).get(bot_id)
    if not isinstance(bot, dict):
        raise GenerationError(f"No configuration for {bot_id}")

    directory = bot.get("directory", ".")
    grammar_file = bot.get("grammar_json")
    threaded = bot.get("threaded", False)
    if not isinstance(directory, str) or not isinstance(grammar_file, str):
        raise GenerationError(f"Invalid grammar path for {bot_id}")
    if not isinstance(threaded, bool):
        raise GenerationError(f"Invalid thread setting for {bot_id}")

    grammar_dir = config.parent / directory
    rules = read_json5(grammar_dir / grammar_file)
    corpus_dir = grammar_dir
    corpus_files = bot.get("corpora", [])
    if isinstance(corpus_files, dict):
        corpus_location = corpus_files.get("corpora_directory")
        if corpus_location is not None:
            if not isinstance(corpus_location, str):
                raise GenerationError(f"Invalid corpora path for {bot_id}")
            corpus_dir = config.parent / corpus_location
        corpus_files = corpus_files.get("corpora_files")
    if not isinstance(corpus_files, list) or not all(isinstance(file, str) for file in corpus_files):
        raise GenerationError(f"Invalid corpora list for {bot_id}")
    for file in corpus_files:
        rules.update(read_json5(corpus_dir / file))

    if not rules.get("origin"):
        raise GenerationError(f"{grammar_file} needs an origin rule")
    return rules, threaded


def render(
    config: Path,
    bot_id: str,
    accepts: Callable[[str], bool],
    *,
    attempts: int = 30,
) -> tuple[str, ...]:
    rules, threaded = load_bot_rules(config, bot_id)
    for _ in range(attempts):
        grammar = tracery.Grammar(rules)
        grammar.add_modifiers(base_english)
        try:
            text = grammar.flatten("#origin#").strip()
        except RecursionError as error:
            raise GenerationError(f"Tracery expansion exceeded its recursion limit for {bot_id}") from error
        parts = tuple(line.strip() for line in text.splitlines() if line.strip()) if threaded else (text,)
        if parts and all(part and accepts(part) for part in parts):
            return parts
    raise GenerationError(f"No {bot_id} draft fit Bluesky after {attempts} attempts")
