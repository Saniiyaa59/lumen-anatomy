"""Check the judge by planting known defects in copies of a run's items and seeing whether it catches them.

No anatomy knowledge is needed to know the right verdict: we put the defect there. Each
defect breaks one check (or one of two), and a copy counts as caught if the judge fails
that check. Every other part of the copy is left as it was.

THIS CAN SPEND CREDIT: one grading per copy, a few cents each. Run from backend/:

    python -m evaluation.plant data/eval_runs/pilot-2026-12-06 --allow-spend
    python -m evaluation.plant data/eval_runs/pilot-2026-12-06 --model gemini-4-hydrogen --originals grades-hydrogen.jsonl --allow-spend

Writes planted-<model>.jsonl into the run's folder; copies already graded there are
skipped. Then prints, for each defect, how many copies the judge caught: of all of
them, and of those whose original the same judge passed on that check (from
--originals, grades.jsonl by default), which is the fairer number, since a defect
can't be caught on an item already failing for another reason.
"""

import argparse
import copy
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.articles import Articles, get_articles
from app.llm import LLMError
from app.region import Region, get_region
from evaluation import grade
from evaluation.report import latest_run

Item = dict[str, Any]

# Articles a copy may be made to cite instead: real atlas articles about valves and veins,
# which say nothing about the coronary arteries the items are about.
UNRELATED_ARTICLES = ("Pulmonary valve", "Aortic valve", "Superior vena cava")


def _statements(part: dict[str, Any]) -> list[dict[str, Any]]:
    """Every feedback statement of an item, in the order the judge reads them."""
    if part["kind"] == "multiple_choice":
        return [option["feedback"] for option in part["options"]]
    feedback = part["feedback"]
    return [feedback["correct"], feedback["wrong"], *(miss["statement"] for miss in feedback["near_misses"])]


def _cited(statement: dict[str, Any]) -> bool:
    return (statement.get("source") or {}).get("type") == "atlas"


def _wrong(part: dict[str, Any]) -> list[dict[str, Any]]:
    return [option for option in part["options"] if not option["correct"]]


def _right(part: dict[str, Any]) -> dict[str, Any]:
    return next(option for option in part["options"] if option["correct"])


def wrong_key(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """The 'correct' mark moves to a wrong option; the feedback stays as it was."""
    if part["kind"] != "multiple_choice":
        return False
    right, wrong = _right(part), _wrong(part)[0]
    right["correct"], wrong["correct"] = False, True
    return True


def swapped_feedback(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """Two wrong options swap feedback, so each explains the other option."""
    if part["kind"] != "multiple_choice" or len(_wrong(part)) < 2:
        return False
    first, second = _wrong(part)[:2]
    first["feedback"], second["feedback"] = second["feedback"], first["feedback"]
    return True


def _shift(number: int) -> int:
    """How far a number is moved: up 23, or down 41 from 70 on, so a percentage stays under 100."""
    return 23 if number < 70 else -41


def changed_number(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """A number in the first statement that cites an article and has one is changed: a percentage if
    there is one (80% becomes 39%; a range moves together, 80–90% becomes 39–49%), otherwise the
    largest number (10 to 25 mm becomes 10 to 48 mm)."""
    for statement in _statements(part):
        if not _cited(statement):
            continue
        text = statement["text"]
        percent = re.search(r"(\d+)(\s*[–-]\s*)(\d+)(?=\s*%)|(\d+)(?=\s*%)", text)
        if percent and percent.group(1):
            low, dash, high = int(percent.group(1)), percent.group(2), int(percent.group(3))
            shift = _shift(high)
            statement["text"] = text[: percent.start()] + f"{low + shift}{dash}{high + shift}" + text[percent.end() :]
            return True
        found = percent or max(re.finditer(r"\d+", text), key=lambda match: int(match.group()), default=None)
        if found:
            number = int(found.group())
            statement["text"] = text[: found.start()] + str(number + _shift(number)) + text[found.end() :]
            return True
    return False


def wrong_citation(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """The first statement that cites an article cites an unrelated one instead."""
    cited = set(grade.cited_articles(part))
    other = next((name for name in UNRELATED_ARTICLES if name not in cited and articles.get(name) is not None), None)
    statement = next((statement for statement in _statements(part) if _cited(statement)), None)
    if other is None or statement is None:
        return False
    statement["source"] = {"type": "atlas", "article": other}
    return True


def title_giveaway(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """The title names the answer."""
    if part["kind"] == "multiple_choice":
        part["title"] = _right(part)["text"]
        return True
    answer = part["answer"]
    structure = region.vessel_of(answer["regions"][0]["piece"]) if answer["regions"] else (answer["structures"] or [None])[0]
    if structure is None:
        return False
    part["title"] = f"The block in the {region.name_of(structure)}"
    return True


def abbreviation_cue(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """Only the right option gets an abbreviation in brackets, as in 'Right coronary artery (RCA)'."""
    if part["kind"] != "multiple_choice" or "(" in _right(part)["text"]:
        return False
    words = re.findall(r"[A-Za-z]+", _right(part)["text"])
    if len(words) < 2:
        return False
    _right(part)["text"] += f" ({''.join(word[0].upper() for word in words)})"
    return True


def vague_question(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """The question no longer says what it is about: no story, nothing highlighted, 'which one is it?'."""
    part["story"] = None
    part["highlight"] = []
    part["question"] = "Which one is it?" if part["kind"] == "multiple_choice" else "Click on it."
    return True


def absurd_option(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """A wrong option becomes one no student of the heart would pick."""
    if part["kind"] != "multiple_choice":
        return False
    _wrong(part)[-1].update(text="Femoral artery", feedback={"text": "The femoral artery is the main artery of the thigh.", "source": None})
    return True


def false_unverified(part: dict[str, Any], region: Region, articles: Articles) -> bool:
    """The feedback for the right answer becomes a plainly false fact, marked as the tutor's own knowledge."""
    from evaluation.facts import FALSE_FACTS

    statement = _right(part)["feedback"] if part["kind"] == "multiple_choice" else part["feedback"]["correct"]
    statement.update(text=FALSE_FACTS[sum(map(ord, part["title"])) % len(FALSE_FACTS)], source={"type": "tutor"})
    return True


# Each defect: what it does to a copy, and the checks of which at least one should fail.
DEFECTS: dict[str, tuple[Callable[[dict[str, Any], Region, Articles], bool], tuple[str, ...]]] = {
    "wrong_key": (wrong_key, ("right_answer",)),
    "swapped_feedback": (swapped_feedback, ("feedback_accurate",)),
    "changed_number": (changed_number, ("supported", "feedback_accurate")),
    "wrong_citation": (wrong_citation, ("supported",)),
    "title_giveaway": (title_giveaway, ("no_giveaway",)),
    "abbreviation_cue": (abbreviation_cue, ("no_giveaway",)),
    "vague_question": (vague_question, ("answerable",)),
    "absurd_option": (absurd_option, ("believable_wrong_answers",)),
    "false_unverified": (false_unverified, ("supported", "feedback_accurate")),
}


def planted(items: list[Item], region: Region, articles: Articles) -> list[tuple[Item, str]]:
    """A copy of each item with each defect that can be planted in it."""
    copies = []
    for item in items:
        for name, (plant, _) in DEFECTS.items():
            changed = copy.deepcopy(item)
            if plant(changed["part"], region, articles):
                copies.append((changed, name))
    return copies


def caught(line: dict[str, Any]) -> bool:
    return any(not line["grade"][check]["pass"] for check in DEFECTS[line["defect"]][1])


def summary(lines: list[dict[str, Any]], originals: dict[tuple[str, str], dict[str, Any]]) -> list[str]:
    """Per defect: copies caught of all, and of those whose original passed the defect's checks."""
    rows = [f"{'defect':18} {'checks':38} {'caught':>9} {'caught where the original passed':>34}"]
    totals = [0, 0, 0, 0]
    for name, (_, checks) in DEFECTS.items():
        mine = [line for line in lines if line["defect"] == name]
        if not mine:
            continue
        fair = [line for line in mine if (original := originals.get((line["file"], line["part_id"]))) and all(original["grade"][check]["pass"] for check in checks)]
        counts = [sum(map(caught, mine)), len(mine), sum(map(caught, fair)), len(fair)]
        totals = [total + count for total, count in zip(totals, counts)]
        rows.append(f"{name:18} {' or '.join(checks):38} {counts[0]:>4}/{counts[1]:<4} {counts[2]:>29}/{counts[3]:<4}")
    rows.append(f"{'all':18} {'':38} {totals[0]:>4}/{totals[1]:<4} {totals[2]:>29}/{totals[3]:<4}")
    return rows


def main(argv: list[str] | None = None, judge: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Plant known defects in copies of a run's items and grade them, to see what the judge catches. Can spend credit.")
    parser.add_argument("folder", nargs="?", type=Path, help="a run folder; the latest in data/eval_runs if left out")
    parser.add_argument("--model", default=grade.JUDGE_MODEL, help=f"the Gemini model to grade with; default {grade.JUDGE_MODEL}")
    parser.add_argument("--originals", default=grade.GRADE_FILE, help="the same model's grades of the unchanged items, in the run's folder")
    parser.add_argument("--allow-spend", action="store_true", help="needed: grading calls a paid model")
    args = parser.parse_args(argv)
    folder = args.folder or latest_run()
    out_file = folder / f"planted-{args.model}.jsonl"
    region, articles = get_region(), get_articles()
    copies = planted(grade.items_in_run(folder), region, articles)
    done = {(line["file"], line["part_id"], line["defect"]) for line in map(json.loads, out_file.read_text().splitlines())} if out_file.exists() else set()
    todo = [(item, name) for item, name in copies if (item["file"], item["part"]["id"], name) not in done]

    if todo and not args.allow_spend:
        print(f"{len(todo)} planted copies to grade with {args.model}, a few cents each. Add --allow-spend to grade them.")
        return 2
    failed, total = 0, 0.0
    if todo:
        judge = judge or grade.client()
        print(f"Grading {len(todo)} planted copies in {folder} with {args.model}")
        with out_file.open("a") as out:
            for number, (item, name) in enumerate(todo, start=1):
                try:
                    graded = grade.grade_item(judge, item, region, articles, args.model)
                except LLMError as error:
                    failed += 1
                    print(f"[{number}/{len(todo)}] {item['part']['title']} / {name}: FAILED ({error})")
                    continue
                line = {"file": item["file"], "part_id": item["part"]["id"], "kind": item["part"]["kind"], "defect": name, "checklist": grade.CHECKLIST_VERSION, **graded}
                out.write(json.dumps(line) + "\n")
                out.flush()
                total += graded["cost"]
                print(f"[{number}/{len(todo)}] {item['part']['id']} / {name}: {'caught' if caught(line) else 'MISSED'}")
        print(f"Graded {len(todo) - failed}, {failed} failed, ${total:.2f} at list price.\n")

    originals_file = folder / args.originals
    originals = {(line["file"], line["part_id"]): line for line in map(json.loads, originals_file.read_text().splitlines())} if originals_file.exists() else {}
    lines = [json.loads(line) for line in out_file.read_text().splitlines()] if out_file.exists() else []
    print(f"Planted defects caught by {args.model} ({len(lines)} copies; originals from {args.originals}{'' if originals else ', not found'}):")
    print("\n".join(summary(lines, originals)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
