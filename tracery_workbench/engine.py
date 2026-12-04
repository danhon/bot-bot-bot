"""Seeded drafts, expansion trees, lint, and length analysis."""

from collections import Counter, defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
import random
from threading import Lock

import tracery
from tracery.modifiers import base_english

from .compiler import CompiledGrammar, GenerationError, split_parts


REPORT_SEED = 42026
REPORT_DRAWS = 8000
RANDOM_LOCK = Lock()


@dataclass(frozen=True)
class OutputPolicy:
    length: Callable[[str], int] = len
    accepts: Callable[[str], bool] = bool
    unit: str = "characters"
    target: str = ""
    limit: int | None = None
    reply: Callable[[str], str] | None = None


@dataclass(frozen=True)
class DraftFormat:
    title: str
    choices: dict


class TraceGrammar(tracery.Grammar):
    def __init__(self, rules, formats, *, trace_bindings=False):
        super().__init__(rules)
        self.add_modifiers(base_english)
        self.format = None
        self.formats = formats
        self.trace_bindings = trace_bindings
        self.roots = set()
        self.detached = []
        self.action_roots = {}
        self.called_rules = defaultdict(deque)
        self.in_action = False

    def expand(self, rule, allow_escape_chars=False):
        previous = self.in_action
        self.in_action = allow_escape_chars
        try:
            return super().expand(rule, allow_escape_chars)
        finally:
            self.in_action = previous

    def create_root(self, rule):
        root = super().create_root(rule)
        if self.trace_bindings:
            self.roots.add(root)
            if self.in_action:
                self.called_rules[rule].append(root)
        return root

    def select_rule(self, key, node, errors):
        if self.format is None and key in self.formats:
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


def action_trees(action):
    if action.type == 0:
        return [binding_tree(action)]
    if action.type == 2:
        called = action.node.grammar.called_rules.get(action.target)
        if called:
            # The action's rule is expanded outside the visible text tree.
            root = called.popleft()
            return [{**tree(node), "kind": "action"} for node in root.children if node.type == 1]
    return []


def tree(node):
    children = [child for action in node.preactions for child in action_trees(action)]
    for child in node.children:
        if child.type == 1:
            children.append(tree(child))
        elif child.type == 2:
            children.extend(action_trees(child.action))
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
    elif not colon:
        yield from references(raw)


class Workbench:
    def __init__(
        self,
        compiled: CompiledGrammar,
        *,
        title: str = "Tracery workbench",
        formats: dict[str, DraftFormat] | None = None,
        policy: OutputPolicy = OutputPolicy(),
        default_format: str = "auto",
        presentation: dict | None = None,
    ):
        self.revision = compiled.revision
        self.rules = compiled.rules
        self.threaded = compiled.threaded
        self.title = title
        self.formats = formats or {}
        self.policy = policy
        self.default_format = default_format
        self.presentation = presentation or {}
        self.choices = {
            name: [value] if isinstance(value, str) else
            [choice for choice in value if isinstance(choice, str)] if isinstance(value, list) else []
            for name, value in self.rules.items()
        }
        self.source = {
            name: {**entry, "choices": self.choices[name]}
            for name, entry in compiled.sources.items()
        }

    def rules_for(self, format_id):
        if format_id == "auto":
            return self.rules
        return {**self.rules, **self.formats[format_id].choices}

    def _expand(self, rules, *, trace=False):
        grammar = TraceGrammar(rules, self.formats, trace_bindings=trace)
        try:
            root = grammar.expand("#origin#")
        except RecursionError as error:
            raise GenerationError("The grammar exceeded its expansion recursion limit.") from error
        except Exception as error:
            # PyTracery's malformed-tag error is a plain Exception.
            if type(error) is Exception or isinstance(error, (IndexError, TypeError, ValueError)):
                raise GenerationError("The grammar could not expand a rule. Check Source & lint.") from error
            raise
        return grammar, root

    def _fits(self, parts):
        return bool(parts) and all(part and self.policy.accepts(part) for part in parts)

    def draft(self, seed, format_id="auto", fit_only=False):
        rules = self.rules_for(format_id)
        with RANDOM_LOCK:
            state = random.getstate()
            try:
                random.seed(seed)
                for attempt in range(1, 31 if fit_only else 2):
                    grammar, root = self._expand(rules, trace=True)
                    text = root.finished_text.strip()
                    parts = split_parts(text, self.threaded)
                    fits = self._fits(parts)
                    if not fit_only or fits:
                        break
            finally:
                random.setstate(state)
        result = tree(root.children[0])
        result["output"] = text
        lengths = [self.policy.length(part) for part in parts]
        draft = {
            "id": f"{self.revision}:{seed}:{format_id}:{int(fit_only)}",
            "seed": seed, "requested": format_id, "fit_only": fit_only, "attempts": attempt,
            "format": grammar.format or "other", "text": text, "fits": fits,
            "length": self.policy.length(text), "parts": list(parts), "part_lengths": lengths,
            "longest_part": max(lengths, default=0), "tree": result,
        }
        if self.policy.reply:
            reply = self.policy.reply(text)
            draft.update(reply_length=self.policy.length(reply), reply_fits=self.policy.accepts(reply))
        return draft

    def lint(self):
        refs = {key: {ref for option in choices for ref in references(option)}
                for key, choices in self.choices.items()}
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
            source = self.source.get(rule, {})
            issues.append({"rule": rule, "kind": kind, "detail": detail,
                           "line": source.get("line"), "file": source.get("file")})

        for name, entries in refs.items():
            severity = "error" if name in reached else "dormant"
            for kind, value in sorted(entries):
                if kind == "syntax":
                    add(name, severity, value)
                elif kind == "rule" and value not in refs and value not in bindings:
                    add(name, severity, f"Missing rule #{value}#")
                elif kind == "modifier" and value not in base_english:
                    add(name, severity, f"Unknown modifier .{value}")
            choices = self.choices[name]
            raw = self.rules[name]
            if not isinstance(raw, (str, list)) or (isinstance(raw, list) and len(raw) != len(choices)):
                add(name, severity, "Expected a string or an array of strings")
            elif not choices:
                add(name, severity, "Empty rule")
            if self.source.get(name, {}).get("definitions", 0) > 1:
                add(name, severity, "Duplicate rule definition in this file")
            repeated = [f"{choice} ×{count}" for choice, count in Counter(choices).items() if count > 1]
            if repeated:
                add(name, "weight", " · ".join(repeated))
            if name not in reached:
                add(name, "unused", "Outside the entry rule")
        return sorted(issues, key=lambda item: (("error", "dormant", "weight", "unused").index(item["kind"]),
                                               item["file"] or "", item["line"] or 0))

    def report(self, seed, samples):
        series = defaultdict(list)
        scheduled = Counter()
        replies = Counter()
        failure = None
        with RANDOM_LOCK:
            state = random.getstate()
            try:
                random.seed(seed)
                for _ in range(samples):
                    grammar, root = self._expand(self.rules)
                    text = root.finished_text.strip()
                    name = grammar.format or "other"
                    parts = split_parts(text, self.threaded)
                    series[name].append(max((self.policy.length(part) for part in parts), default=0))
                    scheduled[name] += self._fits(parts)
                    if self.policy.reply:
                        replies[name] += self.policy.accepts(self.policy.reply(text))
            except GenerationError as error:
                failure = str(error)
            finally:
                random.setstate(state)
        rows = []
        for name in dict.fromkeys([*self.formats, *series]):
            lengths = sorted(series[name])
            size = len(lengths)
            rows.append({
                "format": name, "draws": size, "fits": scheduled[name], "reply_fits": replies[name],
                "median": lengths[(size - 1) // 2] if size else None,
                "p95": lengths[(size - 1) * 95 // 100] if size else None,
                "min": lengths[0] if size else None, "max": lengths[-1] if size else None,
            })
        return {"seed": seed, "draws": sum(len(lengths) for lengths in series.values()),
                "fits": sum(scheduled.values()), "reply_fits": sum(replies.values()),
                "rows": rows, "error": failure}
