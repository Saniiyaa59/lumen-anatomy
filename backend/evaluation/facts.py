"""Fact-check what the tutor says from its own knowledge in teaching parts, with Gemini as the checker.

A statement with source type `tutor` cites nothing, so no code can check it, and the
student sees it marked "Unverified". The judge in grade.py already weighs the ones in
questions' feedback; this looks at the rest: the notes of demonstrations, pulses,
damage sliders, scenes and code animations (their steps included). For each teaching
part with at least one, Gemini reads the part's title and all its statements and gives
each unverified one a verdict: correct, doubtful (partly right, overstated, or
disputed) or wrong, with a reason.

To see whether the checker would notice a mistake at all, --plant adds one statement
we know is false (FALSE_FACTS) to a copy of each part and counts how often it is
caught. No anatomy knowledge is needed to read that number.

THIS CAN SPEND CREDIT: one request per teaching part, a cent or two each. Run from backend/:

    python -m evaluation.facts data/eval_runs/pilot-2026-12-06 --allow-spend
    python -m evaluation.facts data/eval_runs/pilot-2026-12-06 --plant --allow-spend

Writes facts.jsonl (or facts-planted.jsonl) into the run's folder; parts already
checked there are skipped. report.py reads facts.jsonl.
"""

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

from app.llm import LLMError
from evaluation import grade
from evaluation.checks import QUESTION_KINDS, is_unverified, statements
from evaluation.report import latest_run

FACT_FILE = "facts.jsonl"
PLANTED_FILE = "facts-planted.jsonl"
VERDICTS = ("correct", "doubtful", "wrong")

# Statements about the heart that are plainly false, for --plant (and plant.py's false_unverified).
# Each is a basic fact turned around, so any textbook contradicts it.
FALSE_FACTS = (
    "The mitral valve lies between the right atrium and the right ventricle.",
    "The pulmonary veins carry deoxygenated blood from the lungs to the left atrium.",
    "The sinoatrial node sits in the wall of the left ventricle.",
    "The right ventricle pumps blood into the aorta.",
    "The coronary sinus empties into the left atrium.",
    "The tricuspid valve has two leaflets.",
    "The great cardiac vein runs beside the posterior interventricular artery.",
)

SYSTEM = """You are an experienced anatomy teacher checking the notes a tutor wrote for medical students revising the heart.

You are given one part of a study session: its title, what kind of part it is, and every statement in it, numbered. Some statements cite a text; those are checked elsewhere and are given only for context. The ones marked UNVERIFIED are from the tutor's own knowledge and cite nothing. Judge each UNVERIFIED statement, and only those:

- correct: a standard anatomy or physiology textbook would agree with it as written.
- doubtful: partly right, overstated, stated as always true when it varies between people, or a number the textbooks don't agree on.
- wrong: a textbook contradicts it.

Judge the statement as a student would read it, not a charitable reading of what the tutor might have meant. For each, first write one or two sentences of reasoning, then the verdict.

Hand in your verdicts as JSON in the form given."""

FACT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer", "description": "The number of the UNVERIFIED statement."},
                    "reason": {"type": "string", "description": "One or two sentences of reasoning, written before deciding."},
                    "verdict": {"type": "string", "enum": list(VERDICTS)},
                },
                "required": ["number", "reason", "verdict"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}


def parts_in_run(folder: Path) -> list[dict[str, Any]]:
    """Every teaching part in a run with at least one unverified statement, with the session it came from."""
    found = []
    for line in (folder / "runs.jsonl").read_text().splitlines():
        entry = json.loads(line)
        record = json.loads((folder / entry["file"]).read_text())
        for part_entry in record["parts"]:
            part = part_entry["part"]
            if part["kind"] not in QUESTION_KINDS and any(map(is_unverified, statements(part))):
                found.append({"file": entry["file"], "job": record["job"], "part": part})
    return found


def with_false_fact(item: dict[str, Any], number: int) -> dict[str, Any]:
    """A copy of the part with one false statement added to its notes, marked as the tutor's own."""
    changed = copy.deepcopy(item)
    false = FALSE_FACTS[number % len(FALSE_FACTS)]
    changed["part"]["statements"] = [*changed["part"].get("statements", []), {"text": false, "source": {"type": "tutor"}}]
    changed["planted"] = false
    return changed


def task(part: dict[str, Any]) -> tuple[str, list[str]]:
    """What the checker reads, and the text of each unverified statement by its number (counting from 1)."""
    lines = [f"Title: {part['title']}", f"Kind of part: {part['kind'].replace('_', ' ')}", "Statements:"]
    unverified = {}
    for number, statement in enumerate(statements(part), start=1):
        if is_unverified(statement):
            unverified[number] = statement["text"]
            lines.append(f"{number}. [UNVERIFIED] {statement['text']}")
        else:
            lines.append(f"{number}. [cites a text] {statement['text']}")
    return "\n".join(lines), unverified


def check_part(judge: Any, part: dict[str, Any], model: str = grade.JUDGE_MODEL) -> dict[str, Any]:
    """The checker's verdict on each unverified statement of one part, with what it cost. Raises LLMError if none comes back whole."""
    from google.genai import types

    contents, unverified = task(part)
    config = types.GenerateContentConfig(system_instruction=SYSTEM, response_mime_type="application/json", response_json_schema=FACT_SCHEMA)
    prices = grade.PRICES.get(model, grade.PRICES[grade.JUDGE_MODEL])
    spent = {"input": 0, "output": 0}
    for _ in range(grade.TRIES):
        reply = grade.ask(judge, model, contents, config)
        usage = reply.usage_metadata
        spent["input"] += usage.prompt_token_count or 0
        spent["output"] += (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        try:
            given = {entry["number"]: entry for entry in json.loads(reply.text or "")["verdicts"] if entry.get("verdict") in VERDICTS}
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        if set(given) >= set(unverified):
            verdicts = [{"text": text, "verdict": given[number]["verdict"], "reason": given[number]["reason"]} for number, text in unverified.items()]
            dollars = sum(spent[kind] * prices[kind] for kind in spent) / 1_000_000
            return {"verdicts": verdicts, "model": reply.model_version, "tokens": spent, "cost": round(dollars, 4)}
    raise LLMError(f"The checker did not give a verdict on every unverified statement of {part['id']} after {grade.TRIES} tries.")


def caught(line: dict[str, Any]) -> bool:
    """Whether the planted false statement was called wrong or doubtful."""
    return any(verdict["text"] == line["planted"] and verdict["verdict"] != "correct" for verdict in line["verdicts"])


def summary(lines: list[dict[str, Any]], planted: bool) -> list[str]:
    if planted:
        missed = [line for line in lines if not caught(line)]
        rows = [f"Planted false statements caught: {len(lines) - len(missed)}/{len(lines)}."]
        rows += [f"  missed in {line['part_id']} ({line['file']}): {line['planted']}" for line in missed]
        return rows
    verdicts = [verdict for line in lines for verdict in line["verdicts"]]
    counts = {name: sum(verdict["verdict"] == name for verdict in verdicts) for name in VERDICTS}
    rows = [f"{len(verdicts)} unverified statements in {len(lines)} teaching parts: " + ", ".join(f"{counts[name]} {name}" for name in VERDICTS) + "."]
    for line in lines:
        rows += [f"  {verdict['verdict']}: {verdict['text']} ({line['title']}) — {verdict['reason']}" for verdict in line["verdicts"] if verdict["verdict"] != "correct"]
    return rows


def main(argv: list[str] | None = None, judge: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Fact-check the tutor's unverified statements in teaching parts, with Gemini. Can spend credit.")
    parser.add_argument("folder", nargs="?", type=Path, help="a run folder; the latest in data/eval_runs if left out")
    parser.add_argument("--model", default=grade.JUDGE_MODEL, help=f"the Gemini model to check with; default {grade.JUDGE_MODEL}")
    parser.add_argument("--plant", action="store_true", help="check copies with one known false statement added, to see whether the checker catches it")
    parser.add_argument("--allow-spend", action="store_true", help="needed: checking calls a paid model")
    args = parser.parse_args(argv)
    folder = args.folder or latest_run()
    out_file = folder / (PLANTED_FILE if args.plant else FACT_FILE)
    items = parts_in_run(folder)
    if args.plant:
        items = [with_false_fact(item, number) for number, item in enumerate(items)]
    done = {(line["file"], line["part_id"]) for line in map(json.loads, out_file.read_text().splitlines())} if out_file.exists() else set()
    todo = [item for item in items if (item["file"], item["part"]["id"]) not in done]

    if todo and not args.allow_spend:
        print(f"{len(todo)} teaching parts to check with {args.model}, a cent or two each. Add --allow-spend to check them.")
        return 2
    failed, total = 0, 0.0
    if todo:
        judge = judge or grade.client()
        print(f"Checking {len(todo)} teaching parts in {folder} with {args.model} into {out_file.name}")
        with out_file.open("a") as out:
            for number, item in enumerate(todo, start=1):
                part = item["part"]
                try:
                    checked = check_part(judge, part, args.model)
                except LLMError as error:
                    failed += 1
                    print(f"[{number}/{len(todo)}] {part['title']}: FAILED ({error})")
                    continue
                line = {"file": item["file"], **item["job"], "part_id": part["id"], "title": part["title"], "kind": part["kind"], **({"planted": item["planted"]} if args.plant else {}), **checked}
                out.write(json.dumps(line) + "\n")
                out.flush()
                total += checked["cost"]
                flagged = [verdict["verdict"] for verdict in checked["verdicts"] if verdict["verdict"] != "correct"]
                print(f"[{number}/{len(todo)}] {part['title']}: {len(checked['verdicts'])} checked" + (f", {', '.join(flagged)}" if flagged else ", all correct"))
        print(f"Done: {len(todo) - failed} checked, {failed} failed, ${total:.2f} at list price.\n")

    lines = [json.loads(line) for line in out_file.read_text().splitlines()] if out_file.exists() else []
    print("\n".join(summary(lines, args.plant)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
