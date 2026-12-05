"""Export the Starfleet Jobs grammar and approved Posting policy for the static preview."""

import argparse
from functools import cache
from itertools import product
import json
from math import prod
from pathlib import Path
import random
import re
import sys

import tracery
from tracery.modifiers import base_english


FAMILIES = {
    "engineering": ("engineering_jobs", ("engineering_product",)),
    "research": ("user_research_roles", ("engineering_product",)),
    "counseling": ("preview_counselor", ("counselor_specialty",)),
    "arts": ("arts_jobs", ("event_type", "species")),
    "temporal": ("temporal_roles", ("engineering_product",)),
    "poet": ("arts_jobs", ("interesting_objects",)),
    "sports": ("instructor", ("sports",)),
}

ABBREVIATIONS = {
    "Ensign": "Ens.",
    "Lieutenant Junior Grade": "Lt. JG",
    "Lieutenant": "Lt.",
    "Lieutenant Commander": "Lt. Cmdr.",
    "Commander": "Cmdr",
}

ROLE_CUES = {
    "Counselor": ("peer support", "active listening", "mentoring", "group facilitation", "counseling"),
    "Diagnostic Engineer": ("firmware", "diagnostic", "power grid", "engine repair"),
    "Holophotographer": ("telescope", "observatory", "jupiter", "moon", "photography", "camera"),
    "Librarian": ("library", "libraries", "reading room", "book collection", "interlibrary loan"),
    "Operations Engineer": ("inventory", "dispatch", "cargo", "logistics", "supply chain"),
    "Technician": ("solder", "amateur radio", "antenna", "shortwave", "combadge"),
    "Content Designer": ("content design", "plain language", "information architecture", "microcopy", "style guide"),
    "Painter": ("watercolor", "palette", "canvas", "oil painting", "gouache"),
    "Database Administrator": ("database", "postgres", "sql", "schema migration", "query plan"),
    "User Researcher": ("user interview", "user research", "user testing", "usability", "survey", "fieldwork"),
    "Poet": ("poem", "poetry", "sonnet", "haiku", "verse"),
    "Technical Writer": ("documentation", "technical writing", "manual", "release notes", "readme"),
    "Food Critic": ("recipe", "cooking", "restaurant", "baking", "tasting menu", "cookbook"),
    "Automated Testing Engineer": ("unit test", "integration test", "browser test", "playwright", "test automation"),
    "Service Designer": ("service design", "public service", "journey map", "service delivery", "service blueprint", "government"),
    "Holoprogrammer": ("holodeck", "video game", "simulation", "game design", "rendering", "shader"),
    "Linguist": ("linguistics", "phonology", "etymology", "syntax", "dialect"),
    "Product Manager": ("roadmap", "prioritization", "product strategy", "product planning"),
    "Ceramics Artist (Holo and Physical)": ("ceramic", "kiln", "glaze", "pottery", "wheel throwing"),
    "Data Model Specialist": ("data model", "data modeling", "ontology", "data dictionary", "relational model"),
    "Dance Instructor": ("dance", "ballet", "choreography", "dance class", "salsa dancing"),
    "DevSecOps Engineer": ("kubernetes", "deployment", "infrastructure", "release pipeline", "container", "docker"),
    "Holonovel Writer in Residence": ("novel", "writing fiction", "short story", "worldbuilding", "storytelling"),
    "Interaction Prototyper": ("prototype", "interaction design", "wireframe", "accessibility", "user interface"),
    "Workflow Process Analyst": ("workflow", "process map", "process improvement", "queue management", "document routing"),
    "Dancer": ("dance", "ballet", "choreography"),
    "Archivist": ("archive", "archiving", "digital preservation", "cataloguing"),
    "Frontend Designer": ("frontend", "css", "javascript", "web design"),
    "Developer": ("software development", "programming", "coding"),
    "Trombonist": ("trombone",),
    "Flautist": ("flute",),
    "Vocalist": ("singing", "singer", "choir"),
    "Instrumentalist": ("instrumental music",),
    "Composer in Residence": ("composer", "composition", "songwriting"),
}

SPECIALTY_CUES = {
    "Combadge": ("amateur radio", "solder", "antenna", "shortwave"),
    "Deflector Dish": ("antenna", "signal"),
    "Holodeck Programming": ("game development", "simulation", "shader"),
    "Shuttle Logistics": ("shuttle", "cargo", "inventory", "supply chain", "dispatch"),
    "Subspace Communications": ("amateur radio", "radio", "wireless", "antenna"),
    "Crew Roster": ("roster", "staff scheduling"),
    "LCARS Interface": ("interface", "interaction design", "user experience"),
    "Pan-Species Accessibility": ("accessibility", "screen reader", "assistive technology"),
    "Cache Invalidation": ("caching", "cache"),
    "Cryptography Controls": ("cryptography", "encryption"),
    "Identity and Access Management": ("iam", "single sign on", "sso"),
    "Black Hole": ("black holes", "event horizon"),
    "Nebula": ("nebulae", "telescope", "astronomy"),
    "Planet": ("astronomy", "planetary science"),
    "Football (Earth American)": ("american football", "nfl", "football"),
    "Football (Earth Soccer)": ("soccer", "football"),
    "Horseback Riding": ("horse riding", "equestrian", "horses"),
    "Skydiving": ("parachuting",),
    "Billiards": ("billiards", "snooker"),
}

TOKENS = {"{{role}}", "{{specialty}}", "{{rank}}", "{{posting}}"}
UNEXPANDED = re.compile(r"\(\([\w.]+\)\)|#[\w.]+#|\[[\w-]+:")


def distinct(values):
    return list(dict.fromkeys(values))


def cover(choices):
    # Keep small combinations intact. For large products, rotate through each
    # dimension so all its choices appear at least once in the result.
    if prod(map(len, choices)) <= 64:
        return product(*choices)
    return (
        tuple(values[(row + column) % len(values)] for column, values in enumerate(choices))
        for row in range(max(map(len, choices)))
    )


def option_reader(rules):
    """Read complete nested option pools using Tracery parsing and modifiers."""
    @cache
    def expand(symbol):
        options = []
        for template in rules[symbol]:
            sections, errors = tracery.parse(template)
            if errors or any(section["type"] not in {0, 1} for section in sections):
                raise ValueError(f"Option pool {symbol} has an unsupported template: {template!r}")
            choices = []
            for section in sections:
                source = section["raw"]
                if section["type"] == 0:
                    choices.append([source])
                    continue
                key, *modifiers = source.split(".")
                variants = expand(key)
                for modifier in modifiers:
                    variants = [base_english[modifier](value, []) for value in variants]
                choices.append(variants)
            options.extend("".join(row) for row in cover(choices))
        return distinct(options)

    return expand


def normalize_term(value):
    return " ".join(re.findall(r"[^\W_]+", value.lower()))


def entries(names, cues, *, specialty=False):
    for name in distinct(names):
        # Match grammar phrases and their plain-language cues. Word fragments
        # from a medical specialty would match unrelated posts about health.
        parts = re.split(r"[()]", name)
        terms = [name]
        if specialty and cues:
            terms.extend(part.strip() for part in parts if part.strip())
        for part in distinct([name, parts[0].strip(), *(part.strip() for part in parts[1:])]):
            terms.extend(cues.get(part, ()))
        if not specialty and parts[0].strip() in ROLE_CUES:
            terms.append(parts[0].strip())
        yield {"name": name, "terms": distinct(filter(None, map(normalize_term, terms)))}


def postings(policy, grammar):
    published_names = set(grammar["ships"] + grammar["shipyards"])
    definitions = {row["identifier"]: row for row in policy["labelValueDefinitions"]}
    result = []
    for code in policy["labelValues"]:
        english, = (row for row in definitions[code]["locales"] if row["lang"] == "en")
        prefix, _, name = english["name"].partition(" · ")
        if prefix != "Posting" or name not in published_names:
            raise ValueError(f"The approved Posting {code!r} is absent from the grammar: {name!r}")
        result.append({"name": name, "code": code})
    if len(result) != 47 or len({row["name"] for row in result}) != 47 or len(definitions) != 47:
        raise ValueError("Expected the 47 distinct Postings in the starter policy")
    if set(policy["labelValues"]) != definitions.keys():
        raise ValueError("Posting label values and definitions disagree")
    return result


def required_replace(template, before, after):
    if before not in template:
        raise ValueError(f"Expected {before!r} in vacancy grammar: {template!r}")
    return template.replace(before, after)


def vacancy_options(rules, family):
    """Adapt each grammar format to one position at the selected Posting."""
    regular = {
        "engineering": "posting_engineering",
        "research": "posting_user_research",
        "counseling": "posting_counselor",
        "arts": "posting_arts",
    }
    requirements = {
        "engineering": "#engineering_recruitment_required#",
        "research": "#engineering_recruitment_required#",
        "counseling": "#counselor_recruitment_required#",
        "arts": "#arts_recruitment_required#",
    }
    organizations = {
        "engineering": "#starfleet_group#",
        "counseling": "Starfleet Medical",
        "arts": "#arts_employer#",
    }
    if family in regular:
        requirement = f"Mandatory requirements: {requirements[family]}.#nl#"
        for prefix in rules["vacancy_type"]:
            for body in rules[regular[family]]:
                yield f"{prefix} {body}", requirement

    if family in organizations:
        for source in rules["posting_wanted_location"]:
            if requirements[family] in source:
                job_end = f"#nl#Mandatory requirements: {requirements[family]}"
                # Shared URLs identify the browser template by its full text.
                yield required_replace(source, job_end, f" in {organizations[family]}.{job_end}"), None

        # When the incident affects several vacancies, call out this opening
        # and its requirements alongside the original incident and contact.
        for source in rules["multiple_postings_story"]:
            source = source.replace(" (#multiple_postings_specifically#)", "").replace(", #multiple_postings_specifically#", "")
            detail = f"One opening is for #preview_ranked_role# in {organizations[family]}."
            requirement = f"Mandatory requirements: {requirements[family]}."
            yield required_replace(
                source, " #wanted_to_apply#", f"#nl#{detail} {requirement}#nl##wanted_to_apply#"
            ), None

    if family == "engineering":
        for source in rules["posting_spotlight_engineering_mobile"]:
            source = required_replace(source, "#engineering_jobs#", "#preview_ranked_role#")
            yield required_replace(source, " experience", " experience in #engineering_product#"), None

    if family == "temporal":
        for source in rules["posting_temporal"]:
            source = required_replace(source, "#temporal_roles.s#\\", "#preview_ranked_role#")
            yield required_replace(source, "in #engineering_product# systems", "in #engineering_product#"), ""

    if family == "poet":
        for source in rules["posting_sent_a_poet"]:
            yield source, ""

    if family == "sports":
        for source in rules["sports_wanted"]:
            yield source, ""


def family_rules(rules):
    counselor, marker, _ = rules["posting_counselor"][0].partition(" (#rank#)")
    if not marker or "Starfleet Medical" not in rules["group_kind"]:
        raise ValueError("The counselor title or division is absent from the Starfleet grammar")
    return {**rules, "preview_counselor": [counselor]}


def vacancy_rules(rules, family):
    counselor, = rules["preview_counselor"]
    arts_requirements = [
        source.replace("#species# species experience", "#preview_specialty# experience")
        .replace("#event_type# experience", "#preview_specialty# experience")
        for source in rules["arts_recruitment_required"]
    ]
    result = {
        **rules,
        "preview_ranked_role": ["#preview_role# (#rank#)"],
        "preview_role": ["{{role}}"],
        "preview_specialty": ["{{specialty}}"],
        "rank": ["{{rank}}"],
        "ships": ["{{posting}}"],
        "shipyards": ["{{posting}}"],
        "this_location": ["{{posting}}"],
        "engineering_jobs": ["#preview_role#"],
        "engineering_role": [f"{source} (#rank#)" for source in rules["engineering_role"]],
        "user_research_roles": ["#preview_ranked_role#"],
        "arts_jobs": ["#preview_role#" if family == "poet" else "#preview_ranked_role#"],
        "instructor": ["#preview_role#"],
        "arts_experience": [
            required_replace(source, "#event_type#", "#preview_specialty#") for source in rules["experience_event"]
        ],
        "arts_recruitment_required": distinct(arts_requirements),
        "posting_counselor": [
            required_replace(source, f"{counselor} (#rank#)", "#preview_ranked_role#")
            for source in rules["posting_counselor"]
        ],
    }
    if family in {"engineering", "research", "temporal"}:
        result["engineering_product"] = ["#preview_specialty#"]
    if family == "counseling":
        result["counselor_specialty"] = ["#preview_specialty#"]
    if family == "poet":
        result["interesting_objects"] = ["#preview_specialty#"]
        result["posting_sent_a_poet_story"] = [
            required_replace(source, "#poet.capitalize# urgently", "#poet.capitalize# (#rank#) urgently")
            for source in rules["posting_sent_a_poet_story"]
        ]
    if family == "sports":
        # Keep the main sport consistent while leaving cross-training open.
        result["sports_wanted"] = [
            required_replace(source, "[sport:#sports#]", "[sport:#preview_specialty#]")
            for source in rules["sports_wanted"]
        ]
        result["sports_wanted_story"] = [
            required_replace(source, "#instructor_role# with", "#instructor_role# (#rank#) with")
            for source in rules["sports_wanted_story"]
        ]
    return result


def vacancy_templates(rules, family):
    overrides = vacancy_rules(rules, family)
    apply, = rules["wanted_to_apply"]
    apply = required_replace(apply, "\n\n#hashtag#", "")
    counselor, = rules["preview_counselor"]
    result = []
    for source, requirements in vacancy_options(overrides, family):
        active = overrides
        if requirements is not None:
            active = {
                **overrides,
                "hashtag": [f"#nl#{requirements}{apply}#nl#{tag}" for tag in rules["hashtag"]],
            }
        if family == "counseling" and f"{counselor} (#rank#)" in source:
            source = required_replace(source, f"{counselor} (#rank#)", "#preview_ranked_role#")
        for _ in range(2):
            grammar = tracery.Grammar(active)
            grammar.add_modifiers(base_english)
            rendered = grammar.flatten(source).strip()
            rendered = re.sub(r"[ \t]+\n", "\n", rendered)
            if grammar.errors or UNEXPANDED.search(rendered) or set(re.findall(r"\{\{\w+\}\}", rendered)) != TOKENS:
                raise ValueError(f"Invalid vacancy template for {family}: {rendered!r} {grammar.errors!r}")
            result.append(rendered)
    return distinct(result)


def build_catalog(rules, policy):
    rules = family_rules(rules)
    expand = option_reader(rules)
    random.seed(802)
    families = []
    for family, (role, specialties) in FAMILIES.items():
        specialty_names = [name for symbol in specialties for name in expand(symbol)]
        specialty_cues = {} if family == "counseling" else SPECIALTY_CUES
        families.append({
            "id": family,
            "roles": list(entries(expand(role), ROLE_CUES)),
            "specialties": list(entries(specialty_names, specialty_cues, specialty=True)),
            "vacancies": vacancy_templates(rules, family),
        })
    return {
        "families": families,
        "ranks": [{"name": name, "abbreviation": ABBREVIATIONS[name]} for name in expand("rank")],
        "postings": postings(policy, rules),
    }


def write_catalog(catalog):
    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def write_array(rows):
        return "[\n" + ",\n".join(map(encode, rows)) + "\n]"

    # Several families draw the same option pools. Share those arrays in the
    # shipped JavaScript so the browser loads each source pool only once.
    families = {family["id"]: family for family in catalog["families"]}
    print("// Generated by generate_catalog.py from the Starfleet Jobs grammar and approved Posting policy.")
    print("const artsRoles = " + write_array(families["arts"]["roles"]) + ";")
    print("const equipmentSpecialties = " + write_array(families["engineering"]["specialties"]) + ";")
    print("const CATALOG = {families:[")
    for family in catalog["families"]:
        roles = "artsRoles" if family["roles"] == families["arts"]["roles"] else write_array(family["roles"])
        specialties = (
            "equipmentSpecialties" if family["specialties"] == families["engineering"]["specialties"]
            else write_array(family["specialties"])
        )
        print(f'{{id:{encode(family["id"])},roles:{roles},specialties:{specialties},')
        print('vacancies:' + write_array(family["vacancies"]) + '},')
    print("],ranks:" + write_array(catalog["ranks"]) + ",postings:" + write_array(catalog["postings"]) + "};")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "repository", nargs="?", type=Path, default=Path(__file__).resolve().parents[1],
        help="Repository root with bots.json and labeler/",
    )
    args = parser.parse_args()

    repository = args.repository.resolve()
    sys.path.insert(0, str(repository))
    from utils.tracery import load_bot_rules

    rules, _ = load_bot_rules(repository / "bots.json", "starfleet-jobs")
    policy = json.loads((repository / "labeler/starter-posting-policy.json").read_text(encoding="utf-8"))
    write_catalog(build_catalog(rules, policy))


if __name__ == "__main__":
    main()
