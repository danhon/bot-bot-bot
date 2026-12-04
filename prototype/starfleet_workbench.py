"""Serve a read-only Starfleet grammar workbench with the bot's Tracery engine."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import random
import re
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from atproto_post.text import graphemes
import tracery
from tracery.modifiers import base_english

from utils.bluesky import fits_post
from utils.claims import strip_hashtags
from utils.tracery import read_json5


ROOT = Path(__file__).resolve().parents[1]
ASSETS = Path(__file__).with_name("grammar-workbench")
REPORT_SEED = 42026
REPORT_DRAWS = 8000
FORMATS = {
    "posting_arts": "Arts vacancy",
    "posting_counselor": "Counselor vacancy",
    "posting_engineering": "Engineering vacancy",
    "posting_user_research": "User research vacancy",
    "multiple_postings": "Multiple openings",
    "posting_wanted": "Priority transmission",
    "sports_wanted": "Sports recruiting",
    "posting_temporal": "Temporal recruitment",
    "posting_sent_a_poet": "They should have sent a poet",
    "posting_spotlight_engineering_mobile": "Mobile engineering spotlight",
}
REGULAR = {"posting_arts", "posting_counselor", "posting_user_research"}
ENGINEERING = {"posting_engineering", "posting_spotlight_engineering_mobile"}
RULE_HEADER = re.compile(r'^[ \t]*"([^"]+)"[ \t]*:', re.MULTILINE)
RANDOM_LOCK = Lock()


class TraceGrammar(tracery.Grammar):
    def __init__(self, rules, *, trace_bindings=False):
        super().__init__(rules)
        self.add_modifiers(base_english)
        self.format = None
        self.trace_bindings = trace_bindings
        self.roots = set()
        self.detached = []
        self.action_roots = {}

    def create_root(self, rule):
        root = super().create_root(rule)
        if self.trace_bindings:
            self.roots.add(root)
        return root

    def select_rule(self, key, node, errors):
        if self.format is None and key in FORMATS:
            self.format = key
        if self.trace_bindings:
            parent = node.parent
            if parent.parent is None and parent not in self.roots:
                self.roots.add(parent)
                self.detached.append(parent)
        return super().select_rule(key, node, errors)

    def push_rules(self, name, rules, source_action=None):
        if self.trace_bindings and source_action is not None:
            # PyTracery expands binding values in detached roots and discards their nodes.
            parts = []
            for value in reversed(source_action.rule_sections):
                for index in range(len(self.detached) - 1, -1, -1):
                    if self.detached[index].raw == value:
                        parts.append(self.detached.pop(index))
                        break
            self.action_roots[source_action] = list(reversed(parts))
        super().push_rules(name, rules, source_action)


def binding_tree(action):
    return {
        "kind": "binding", "name": action.target, "selected": action.rule,
        "output": " / ".join(action.finished_rules), "errors": [],
        "children": [
            tree(child) for part in action.node.grammar.action_roots.get(action, ())
            for child in part.children if child.type == 1
        ],
    }


def tree(node):
    children = [binding_tree(action) for action in node.preactions if action.type == 0]
    for child in node.children:
        if child.type == 1:
            children.append(tree(child))
        elif child.type == 2 and child.action.type == 0:
            children.append(binding_tree(child.action))
    return {"kind": "rule", "name": node.symbol, "selected": node.child_rule, "output": node.finished_text,
            "children": children, "errors": node.errors}


def references(text):
    sections, errors = tracery.parse(text)
    for error in errors:
        yield "syntax", error
    for section in sections:
        raw = section["raw"]
        if section["type"] == 1:
            try:
                tag = tracery.parse_tag(raw)
            except Exception as error:
                # The pinned parser raises plain Exception for a malformed tag.
                yield "syntax", str(error)
                continue
            if tag["symbol"]:
                yield "rule", tag["symbol"]
            for modifier in tag["modifiers"]:
                yield "modifier", modifier.split("(", 1)[0]
            for action in tag["preactions"]:
                if action["type"] == 2:
                    yield from action_references(action["raw"])
        elif section["type"] == 2:
            yield from action_references(raw)


def action_references(raw):
    name, colon, value = raw.partition(":")
    if colon and value != "POP":
        yield "binding", name
        yield from references(value)


class Workbench:
    def __init__(self, path):
        self.raw = path.read_text(encoding="utf-8")
        self.revision = sha256(self.raw.encode()).hexdigest()[:12]
        self.rules = read_json5(path)
        self.source = {}
        self.definitions = Counter()
        matches = list(RULE_HEADER.finditer(self.raw))
        for index, match in enumerate(matches):
            name = match[1]
            self.definitions[name] += 1
            end = matches[index + 1].start() if index + 1 < len(matches) else len(self.raw)
            self.source[name] = {"line": self.raw.count("\n", 0, match.start()) + 1,
                                 "source": self.raw[match.start():end].rstrip(),
                                 "choices": self.rules[name]}

    def rules_for(self, format_id):
        if format_id == "auto":
            return self.rules
        rules = {**self.rules, "headline": [f"#{format_id}#"]}
        if format_id in REGULAR | ENGINEERING:
            rules["headline"] = ["#vacancy_regular#"]
            if format_id in REGULAR:
                rules["vacancy_regular"] = [option for option in self.rules["vacancy_regular"]
                                            if f"#{format_id}#" in option]
            else:
                rules["vacancy_regular"] = ["#vacancy_engineering#"]
                rules["vacancy_engineering"] = [option for option in self.rules["vacancy_engineering"]
                                                if f"#{format_id}#" in option]
        return rules

    def draft(self, seed, format_id="auto", fit_only=False):
        rules = self.rules_for(format_id)
        with RANDOM_LOCK:
            state = random.getstate()
            try:
                random.seed(seed)
                for attempt in range(1, 31 if fit_only else 2):
                    grammar = TraceGrammar(rules, trace_bindings=True)
                    root = grammar.expand("#origin#")
                    text = root.finished_text.strip()
                    fits = fits_post(text)
                    if not fit_only or fits:
                        break
            finally:
                random.setstate(state)
        result = tree(root.children[0])
        result["output"] = text
        without_tags = strip_hashtags(text)
        return {
            "id": f"{self.revision}:{seed}:{format_id}:{int(fit_only)}",
            "seed": seed, "requested": format_id, "fit_only": fit_only, "attempts": attempt,
            "format": grammar.format or "other", "text": text, "fits": fits,
            "length": graphemes(text), "reply_length": graphemes(without_tags),
            "reply_fits": fits_post(without_tags), "tree": result,
        }

    def lint(self):
        refs = {key: {ref for option in choices for ref in references(option)}
                for key, choices in self.rules.items()}
        bindings = {value for entries in refs.values() for kind, value in entries if kind == "binding"}
        reached = set()
        pending = ["origin"]
        while pending:
            name = pending.pop()
            if name in reached or name not in refs:
                continue
            reached.add(name)
            pending.extend(value for kind, value in refs[name] if kind == "rule")

        issues = []

        def add(rule, kind, detail):
            issues.append({"rule": rule, "kind": kind, "detail": detail,
                           "line": self.source.get(rule, {}).get("line")})

        for name, entries in refs.items():
            severity = "error" if name in reached else "dormant"
            for kind, value in sorted(entries):
                if kind == "syntax":
                    add(name, severity, value)
                elif kind == "rule" and value not in refs and value not in bindings:
                    add(name, severity, f"Missing rule #{value}#")
                elif kind == "modifier" and value not in base_english:
                    add(name, severity, f"Unknown modifier .{value}")
            choices = self.rules[name]
            if not choices:
                add(name, severity, "Empty rule")
            if self.definitions[name] > 1:
                add(name, severity, "Duplicate rule definition")
            repeated = [f"{choice} ×{count}" for choice, count in Counter(choices).items() if count > 1]
            if repeated:
                add(name, "weight", " · ".join(repeated))
            if name not in reached:
                add(name, "unused", "Outside the scheduled origin")
        return sorted(issues, key=lambda item: (("error", "dormant", "weight", "unused").index(item["kind"]),
                                               item["line"] or 0))

    def report(self, seed, samples):
        series = defaultdict(list)
        scheduled = Counter()
        replies = Counter()
        with RANDOM_LOCK:
            state = random.getstate()
            try:
                random.seed(seed)
                for _ in range(samples):
                    grammar = TraceGrammar(self.rules)
                    text = grammar.flatten("#origin#").strip()
                    name = grammar.format or "other"
                    series[name].append(graphemes(text))
                    scheduled[name] += fits_post(text)
                    replies[name] += fits_post(strip_hashtags(text))
            finally:
                random.setstate(state)
        rows = []
        for name in dict.fromkeys([*FORMATS, *series]):
            lengths = sorted(series[name])
            size = len(lengths)
            rows.append({
                "format": name, "draws": size, "fits": scheduled[name], "reply_fits": replies[name],
                "median": lengths[(size - 1) // 2] if size else None,
                "p95": lengths[(size - 1) * 95 // 100] if size else None,
                "min": lengths[0] if size else None, "max": lengths[-1] if size else None,
            })
        return {"seed": seed, "draws": samples, "fits": sum(scheduled.values()),
                "reply_fits": sum(replies.values()), "rows": rows}


def handler_for(workbench, report):
    assets = {
        "/": ("text/html; charset=utf-8", (ASSETS / "index.html").read_bytes()),
        "/workbench.css": ("text/css; charset=utf-8", (ASSETS / "workbench.css").read_bytes()),
        "/workbench.js": ("text/javascript; charset=utf-8", (ASSETS / "workbench.js").read_bytes()),
        "/headline/": ("text/html; charset=utf-8", (ASSETS / "headline.html").read_bytes()),
        "/headline.css": ("text/css; charset=utf-8", (ASSETS / "headline.css").read_bytes()),
        "/headline.js": ("text/javascript; charset=utf-8", (ASSETS / "headline.js").read_bytes()),
    }
    document = {"revision": workbench.revision, "formats": FORMATS, "source": workbench.source,
                "lint": workbench.lint(), "report": report}

    class Handler(BaseHTTPRequestHandler):
        def send_content(self, status, media, body):
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; object-src 'none'; base-uri 'none'; "
                             "form-action 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, data, status=200):
            self.send_content(status, "application/json; charset=utf-8",
                              json.dumps(data, ensure_ascii=False).encode("utf-8"))

        def do_GET(self):
            request = urlsplit(self.path)
            if request.path in assets:
                self.send_content(200, *assets[request.path])
            elif request.path == "/api/grammar":
                self.send_json(document)
            elif request.path == "/api/draft":
                try:
                    query = parse_qs(request.query, max_num_fields=5)
                    seed = int(query.get("seed", [str(REPORT_SEED)])[0])
                    format_id = query.get("format", ["auto"])[0]
                    fit = query.get("fit", ["0"])[0]
                    if not 0 <= seed < 2**32 or format_id not in {"auto", *FORMATS} or fit not in {"0", "1"}:
                        raise ValueError
                except ValueError:
                    self.send_json({"error": "Choose a known format and a seed from 0 to 4294967295."}, 400)
                    return
                self.send_json(workbench.draft(seed, format_id, fit == "1"))
            else:
                self.send_json({"error": "Page not found."}, 404)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1", type=IPv4Address)
    parser.add_argument("--port", default=38480, type=int)
    parser.add_argument("--grammar", default=ROOT / "grammars" / "starfleetjobs.json", type=Path)
    parser.add_argument("--samples", type=int, default=REPORT_DRAWS)
    args = parser.parse_args()
    if not (args.bind.is_loopback or args.bind in IPv4Network("100.64.0.0/10")):
        parser.error("Bind to localhost or a Tailscale IPv4 address.")
    if not 1 <= args.samples <= 50_000:
        parser.error("Choose 1–50,000 samples.")
    workbench = Workbench(args.grammar)
    report = workbench.report(REPORT_SEED, args.samples)
    with ThreadingHTTPServer((str(args.bind), args.port), handler_for(workbench, report)) as server:
        print(f"Starfleet grammar workbench on http://{args.bind}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
