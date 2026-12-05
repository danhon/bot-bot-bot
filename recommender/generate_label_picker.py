"""Export the approved Job and Posting choices from the labeler policy."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.claims import read_assignment_policy


def posting_group(name: str) -> str:
    if name.startswith("USS "):
        return "Ships"
    if name.startswith(("Starbase ", "Deep Space ", "Earth Station ")) or name.endswith(" Base"):
        return "Starbases and stations"
    if "yard" in name.casefold():
        return "Shipyards"
    return "Other duty stations"


def catalog(policy: Path):
    jobs, postings = read_assignment_policy(policy)
    groups = {name: [] for name in ("Ships", "Starbases and stations", "Shipyards", "Other duty stations")}
    for code, title in sorted(postings.items(), key=lambda entry: entry[1].casefold()):
        station = title.removeprefix("Posting · ")
        groups[posting_group(station)].append((code, station))
    return {
        "jobs": sorted(jobs.items(), key=lambda entry: (entry[1].split(" · ", 1)[-1].casefold(), entry[1])),
        "postings": [(name, entries) for name, entries in groups.items() if entries],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    args = parser.parse_args()
    payload = catalog(args.policy)
    print("// Generated from the approved Starfleet label policy. See generate_label_picker.py.")
    print("const STARFLEET_LABEL_CHOICES = {")
    print("  jobs: [")
    for entry in payload["jobs"]:
        print("    " + json.dumps(entry, ensure_ascii=False) + ",")
    print("  ],")
    print("  postings: [")
    for group, entries in payload["postings"]:
        print("    [" + json.dumps(group) + ", [")
        for entry in entries:
            print("      " + json.dumps(entry, ensure_ascii=False) + ",")
        print("    ]],")
    print("  ],")
    print("};")


if __name__ == "__main__":
    main()
