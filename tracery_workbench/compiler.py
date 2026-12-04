"""Load ordered JSON5 grammar sources and retain the winning source for each rule."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re

import pyjson5


class GenerationError(Exception):
    """A grammar could not produce a usable draft."""


@dataclass(frozen=True)
class CompiledGrammar:
    rules: dict
    sources: dict
    revision: str
    threaded: bool


def _read(path: Path):
    try:
        text = path.read_text(encoding="utf-8")
        rules = pyjson5.decode(text)
    except (OSError, ValueError, pyjson5.Json5DecoderException) as error:
        raise GenerationError(f"Could not read {path.name}") from error
    if not isinstance(rules, dict):
        raise GenerationError(f"{path.name} must contain an object")
    return text, rules


def read_json5(path: Path) -> dict:
    return _read(path)[1]


# Ignore comments and keep strings intact while locating top-level keys in JSON5.
TOKEN = re.compile(r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\r\n]*|/\*.*?\*/|[{}\[\]:,]|[^\s{}\[\]:,/'"]+)''',
                   re.DOTALL)


def _locations(text: str):
    depth = 0
    pending = None
    expect_key = False
    for token in TOKEN.finditer(text):
        value = token[0]
        if value.startswith(("//", "/*")):
            continue
        if depth == 1 and expect_key and value != "}":
            pending = token
            expect_key = False
        if depth == 1 and value in {",", "}"}:
            if pending:
                name, = pyjson5.decode("{" + pending[0] + ":null}")
                end = token.end() if value == "," else token.start()
                yield name, text.count("\n", 0, pending.start()) + 1, text[pending.start():end].rstrip()
                pending = None
            expect_key = True
        if value in {"{", "["}:
            depth += 1
            if depth == 1:
                expect_key = True
        elif value in {"}", "]"}:
            depth -= 1


def _compile(files, base: Path, threaded: bool, *, keep_sources: bool):
    rules = {}
    sources = {}
    fingerprints = []
    for path in files:
        raw, entries = _read(path)
        rules.update(entries)
        if not keep_sources:
            continue
        file = path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name
        fingerprints.append((file, raw))
        counts = {}
        for name, line, source in _locations(raw):
            counts[name] = counts.get(name, 0) + 1
            sources[name] = {"file": file, "line": line, "source": source, "definitions": counts[name]}
    if not rules.get("origin"):
        raise GenerationError(f"{files[0].name} needs an origin rule")
    if not keep_sources:
        return CompiledGrammar(rules, sources, "", threaded)
    if len(fingerprints) == 1 and not threaded:
        material = fingerprints[0][1]
    else:
        material = json.dumps((threaded, fingerprints), ensure_ascii=False)
    revision = sha256(material.encode()).hexdigest()[:12]
    return CompiledGrammar(rules, sources, revision, threaded)


def load_grammar(path: Path, *, threaded: bool = False) -> CompiledGrammar:
    return _compile([path], path.parent, threaded, keep_sources=True)


def load_config(config: Path, bot_id: str, *, keep_sources: bool = True) -> CompiledGrammar:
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
    files = [grammar_dir / grammar_file, *(corpus_dir / file for file in corpus_files)]
    return _compile(files, config.parent, threaded, keep_sources=keep_sources)


def split_parts(text: str, threaded: bool) -> tuple[str, ...]:
    if threaded:
        return tuple(line.strip() for line in text.splitlines() if line.strip())
    return (text,)
