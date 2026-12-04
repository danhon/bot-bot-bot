"""Generate Starfleet examples and label policies from the shipped Tracery grammar."""

import argparse
import json
from pathlib import Path
import random
import re
import sys

import tracery
from atproto_post.text import graphemes
from tracery.modifiers import base_english

HERE = Path(__file__).resolve().parent
if not __package__:
    # Direct script invocation starts with only prototype/ on the import path.
    sys.path.insert(0, str(HERE.parent))

from tracery_workbench.compiler import load_config


RANKS = {
    "ens": ("Ensign", "Ens."),
    "ltjg": ("Lieutenant Junior Grade", "Lt. JG"),
    "lt": ("Lieutenant", "Lt."),
    "ltcmdr": ("Lieutenant Commander", "Lt. Cmdr."),
    "cmdr": ("Commander", "Cmdr"),
}


def sample_vacancy(rules, posting):
    for _ in range(200):
        grammar = tracery.Grammar(rules)
        grammar.add_modifiers(base_english)
        text = grammar.flatten(f"#vacancy_type# #{posting}#").strip()
        if "((" not in text and 70 <= graphemes(text) <= 225 and "\n" not in text:
            return re.sub(r"(?:\s+#[\w-]+)+$", "", text)
    raise RuntimeError(f"Could not draw a compact vacancy from {posting}")


def main(label_policies=False):
    rules = load_config(HERE.parent / "bots.json", "starfleet-jobs", keep_sources=False).rules
    rank_names = {code: name for code, (name, _) in RANKS.items()}
    rank_labels = {code: abbreviation for code, (_, abbreviation) in RANKS.items()}
    if not set(rank_names.values()) <= set(rules["rank"]):
        raise ValueError("A prototype rank is absent from the bot grammar")
    counselor_name, rank_marker, _ = rules["posting_counselor"][0].partition(" (#rank#)")
    if not rank_marker:
        raise ValueError("The counselor posting no longer has the expected ranked title")
    examples = [
        ("Diagnostic Engineer", "engineering_jobs", "posting_engineering", ["lt"],
         ["firmware", "diagnostics", "engine", "engineering", "power grid", "repair"]),
        ("Holophotographer", "arts_jobs", "posting_arts", ["lt", "ltcmdr"],
         ["telescope", "star chart", "survey", "observatory", "jupiter", "moons", "photograph"]),
        (counselor_name, None, "posting_counselor", ["ens"],
         ["peer support", "listening", "counseling", "rehabilitation", "group sessions"]),
        ("Operations Engineer", "engineering_jobs", "posting_engineering", ["cmdr"],
         ["inventory", "dispatch", "cargo", "logistics", "supply"]),
        ("Technician", "engineering_jobs", "posting_engineering", ["ltjg"],
         ["solder", "radio", "antenna", "signal", "shortwave", "combadge"]),
    ]

    random.seed(802)
    roles = []
    definitions = []
    for name, source, posting, ranks, terms in examples:
        selection = {**rules, "rank": [rank_names[ranks[0]]]}
        if source:
            if name not in rules[source]:
                raise ValueError(f"Job {name!r} is absent from {source}")
            selection[source] = [name]
        if source == "engineering_jobs":
            selection["engineering_role"] = [
                option for option in rules["engineering_role"] if option == "#engineering_jobs#"
            ]
            if not selection["engineering_role"]:
                raise ValueError("The bot grammar no longer has an unsuffixed engineering role")
        identifier = re.sub(r"[^a-z]+", "-", name.lower()).strip("-")
        for rank in ranks:
            label = f"{rank_labels[rank]} · {name}"
            value = f"sf-{rank}-{identifier}"
            if graphemes(label) > 64 or len(label.encode("utf-8")) > 640:
                raise ValueError(f"Label name exceeds the Lexicon limits: {label!r}")
            if len(value) > 100 or not re.fullmatch("[a-z-]+", value):
                raise ValueError(f"Invalid label identifier: {value!r}")
            definitions.append({
                "identifier": value,
                "severity": "inform",
                "blurs": "none",
                "defaultSetting": "warn",
                "locales": [{
                    "lang": "en",
                    "name": label,
                    "description": f"Opt-in fictional Starfleet assignment as {rank_names[rank]} · {name}.",
                }],
            })
        roles.append({
            "id": identifier,
            "name": name,
            "ranks": ranks,
            "terms": terms,
            "vacancy": sample_vacancy(selection, posting),
        })

    if label_policies:
        values = [label["identifier"] for label in definitions]
        if len(set(values)) != len(values):
            raise ValueError("Duplicate Starfleet label identifier")
        print(json.dumps({
            "labelValues": values,
            "labelValueDefinitions": definitions,
        }, ensure_ascii=False, indent=2))
        return

    fixtures = json.dumps({
        "roles": roles,
        "rankNames": rank_names,
        "rankLabels": rank_labels,
        "vacancies": [roles[0]["vacancy"], roles[1]["vacancy"], roles[4]["vacancy"]],
    }, indent=2).replace("<", r"\u003c")
    page = HERE / "index.html"
    html = page.read_text(encoding="utf-8")
    html, replacements = re.subn(
        r'(<script id="tracery-fixtures" type="application/json">).*?(</script>)',
        lambda match: f"{match[1]}\n{fixtures}\n{match[2]}",
        html,
        flags=re.DOTALL,
    )
    if replacements != 1:
        raise ValueError("Expected exactly one inline fixture block")
    page.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label-policies", action="store_true", help="Write Bluesky label policies to stdout")
    main(label_policies=parser.parse_args().label_policies)
