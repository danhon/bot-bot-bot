"""Export the approved Job and Posting choices from the labeler policy."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.claims import read_assignment_policy


JOB_GROUPS = {
    "Arts, culture & events": (
        "archivist", "artist", "choreographer", "conference administrator", "dance instructor",
        "food critic", "librarian", "painter", "playwright", "poet", "theatre director", "trombonist", "vocalist",
    ),
    "Counseling & rehabilitation": ("counselor",),
    "Engineering, testing & security": ("engineer", "infosec specialist", "integr. spec.", "tester"),
    "Product, design & delivery": ("coach", "designer", "product manager", "scrum master"),
    "Research & ethics": ("ethicist", "researcher", "xenosociologist"),
}


def job_group(role: str) -> str:
    role = role.casefold()
    for group, keywords in JOB_GROUPS.items():
        if any(keyword in role for keyword in keywords):
            return group
    return "Other jobs"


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
    job_groups = {name: [] for name in (*JOB_GROUPS, "Other jobs")}
    for code, title in jobs.items():
        rank, separator, job = title.partition(" · ")
        role = job.split(" · ", 1)[0] if separator else title
        choice = f"{job} · {rank}" if separator else title
        job_groups[job_group(role)].append((code, choice, title))
    posting_groups = {name: [] for name in ("Ships", "Starbases and stations", "Shipyards", "Other duty stations")}
    for code, title in sorted(postings.items(), key=lambda entry: entry[1].casefold()):
        station = title.removeprefix("Posting · ")
        posting_groups[posting_group(station)].append((code, station, title))
    return {
        "jobs": [(name, sorted(entries, key=lambda entry: entry[1].casefold()))
                 for name, entries in job_groups.items() if entries],
        "postings": [(name, entries) for name, entries in posting_groups.items() if entries],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    args = parser.parse_args()
    payload = catalog(args.policy)
    print("// Generated from the approved Starfleet label policy. See generate_label_picker.py.")
    print("const STARFLEET_LABEL_CHOICES = {")
    for slot, groups in payload.items():
        print(f"  {slot}: [")
        for group, entries in groups:
            print("    [" + json.dumps(group) + ", [")
            for entry in entries:
                print("      " + json.dumps(entry, ensure_ascii=False) + ",")
            print("    ]],")
        print("  ],")
    print("};")


if __name__ == "__main__":
    main()
