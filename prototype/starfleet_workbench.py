"""Run the portable Tracery workbench with this repo's Star Trek profiles."""

from pathlib import Path

from atproto_post.text import MAX_GRAPHEMES, graphemes

from tracery_workbench.compiler import load_config, load_grammar, read_json5
from tracery_workbench.engine import DraftFormat, OutputPolicy, Workbench as PortableWorkbench
from tracery_workbench.server import main as serve
from utils.post_text import fits_post, strip_hashtags


ROOT = Path(__file__).resolve().parents[1]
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
PRESENTATION = {
    "draft_name": "vacancy",
    "review_namespace": "starfleet",
    "value_example": "Starbase 234",
    "rule_example": "ships",
    "slot_labels": {
        "this_location": "duty station", "this_ship": "ship", "wanted_type": "deployment notice",
        "wanted_to_apply": "application instructions", "wanted_to_apply_arts": "application instructions",
        "vacancy_type": "vacancy type", "engineering_product": "equipment", "arts_jobs": "arts role",
        "has_led_to": "cause", "multiple_postings_specifically": "urgent role",
    },
}


def starfleet_formats(rules):
    formats = {}
    for name, title in FORMATS.items():
        route = f"#{name}#"
        if name not in rules:
            continue
        choices = {"headline": [route]}
        if name in REGULAR | ENGINEERING:
            choices["headline"] = ["#vacancy_regular#"]
            if name in REGULAR:
                choices["vacancy_regular"] = [option for option in rules["vacancy_regular"] if route in option]
            else:
                choices["vacancy_regular"] = ["#vacancy_engineering#"]
                choices["vacancy_engineering"] = [option for option in rules["vacancy_engineering"] if route in option]
        formats[name] = DraftFormat(title, choices)
    return formats


def profile(compiled, name):
    if name == "starfleet-jobs":
        policy = OutputPolicy(graphemes, fits_post, "graphemes", "Bluesky", MAX_GRAPHEMES, strip_hashtags)
        formats = starfleet_formats(compiled.rules)
        return PortableWorkbench(compiled, title="Starfleet Jobs", policy=policy, formats=formats,
                                 presentation=PRESENTATION,
                                 default_format="multiple_postings" if "multiple_postings" in formats else "auto")
    if name == "grand-designs":
        policy = OutputPolicy(graphemes, fits_post, "graphemes", "Bluesky", MAX_GRAPHEMES)
        return PortableWorkbench(compiled, title="Grand Designs", policy=policy)
    return PortableWorkbench(compiled, title=name.replace("-", " ").title())


def projects(config):
    return {name: profile(load_config(config, name), name) for name in read_json5(config)}


def standalone(path, threaded=False):
    name = "starfleet-jobs" if path.name == "starfleetjobs.json" else path.stem
    return {name: profile(load_grammar(path, threaded=threaded), name)}


def Workbench(path):
    """Keep the original file-based Starfleet preview helper available."""
    return next(iter(standalone(path).values()))


if __name__ == "__main__":
    serve(default_config=ROOT / "bots.json", build_projects=projects, build_standalone=standalone)
