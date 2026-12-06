"""How far two sets of grades for the same items agree: two judges, two runs of one judge, or a judge and a person.

Free; it only reads files. Run from backend/:

    python -m evaluation.agree data/eval_runs/pilot-2026-12-06/grades.jsonl data/eval_runs/pilot-2026-12-06/grades-hydrogen.jsonl

Either file may be a filled-in hand-grades.csv (evaluation/hand_sheet.py). A check
someone left empty is skipped for that item only.

For each check: how many items both sets grade the same, how many each one fails, and
Cohen's kappa (agreement beyond what chance would give: 1 is perfect, 0 is no better than chance).
Then every item they disagree on, with both reasons.
"""

import json
import sys
from pathlib import Path
from typing import Any

from evaluation.grade import CHECKS


def load(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Grades by item (session file, part id). A later line for the same item replaces an earlier one."""
    if path.suffix == ".csv":
        from evaluation.hand_sheet import load_hand_grades

        return load_hand_grades(path)
    return {(line["file"], line["part_id"]): line for line in map(json.loads, path.read_text().splitlines())}


def kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa for two raters' pass/fail verdicts; None when chance agreement is already total (both always pass, say)."""
    n = len(pairs)
    if n == 0:
        return None
    observed = sum(a == b for a, b in pairs) / n
    a_pass = sum(a for a, _ in pairs) / n
    b_pass = sum(b for _, b in pairs) / n
    chance = a_pass * b_pass + (1 - a_pass) * (1 - b_pass)
    return None if chance == 1 else (observed - chance) / (1 - chance)


def compare(first: dict, second: dict) -> dict[str, Any]:
    shared = sorted(first.keys() & second.keys())
    checks = {}
    for check in CHECKS:
        both = [key for key in shared if check in first[key]["grade"] and check in second[key]["grade"]]
        pairs = [(first[key]["grade"][check]["pass"], second[key]["grade"][check]["pass"]) for key in both]
        checks[check] = {
            "items": len(both),
            "same": sum(a == b for a, b in pairs),
            "first_fails": sum(not a for a, _ in pairs),
            "second_fails": sum(not b for _, b in pairs),
            "both_fail": sum(not a and not b for a, b in pairs),
            "kappa": kappa(pairs),
        }
    depth_same = sum(first[key]["grade"].get("depth") is not None and first[key]["grade"].get("depth") == second[key]["grade"].get("depth") for key in shared)
    return {"items": len(shared), "only_first": len(first.keys() - second.keys()), "only_second": len(second.keys() - first.keys()), "checks": checks, "depth_same": depth_same, "shared": shared}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print("Give two grade files: python -m evaluation.agree FIRST.jsonl SECOND.jsonl")
        return 2
    first_path, second_path = map(Path, args)
    first, second = load(first_path), load(second_path)
    result = compare(first, second)
    a, b = first_path.name, second_path.name
    print(f"{result['items']} items graded in both (only in {a}: {result['only_first']}, only in {b}: {result['only_second']})\n")
    print(f"{'check':26} {'same':>6} {'fails in ' + a:>24} {'fails in ' + b:>24} {'both fail':>10} {'kappa':>6}")
    total_same = 0
    for check, row in result["checks"].items():
        total_same += row["same"]
        k = "-" if row["kappa"] is None else f"{row['kappa']:.2f}"
        print(f"{check:26} {row['same']:>3}/{row['items']:<2} {row['first_fails']:>24} {row['second_fails']:>24} {row['both_fail']:>10} {k:>6}")
    verdicts = sum(row["items"] for row in result["checks"].values())
    print(f"\nAll verdicts: {total_same}/{verdicts} the same. Depth: {result['depth_same']}/{result['items']} the same.\n")
    for key in result["shared"]:
        x, y = first[key], second[key]
        differ = [check for check in CHECKS if check in x["grade"] and check in y["grade"] and x["grade"][check]["pass"] != y["grade"][check]["pass"]]
        for check in differ:
            print(f"- {x['title']} / {check}")
            print(f"    {a} {'passes' if x['grade'][check]['pass'] else 'fails'}: {x['grade'][check]['reason']}")
            print(f"    {b} {'passes' if y['grade'][check]['pass'] else 'fails'}: {y['grade'][check]['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
