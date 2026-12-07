"""Grade the quality of every question and click case in a run, with Gemini as the judge (step 4, part C).

For each item the judge sees what the student sees (story, question, options, every
feedback line, what is highlighted, where the right click is, in words), plus the
full text of every atlas article the item cites, and fills in a fixed form: a pass
or fail with a short reason for each check in CHECKS, and a depth label. It never
sees the tutor's instructions or reasoning, only the finished item.

The judge is Google's Gemini 4 Argon on Vertex AI, from another company than the
Claude that writes the items, so it can't favour its own model's writing. It signs in
with Google's Application Default Credentials (gcloud auth application-default login),
so no key is needed. Each grade records the model that actually answered.

THIS CAN SPEND CREDIT: a few cents per item. Run from backend/:

    python -m evaluation.grade data/eval_runs/pilot-2026-12-06 --allow-spend

Writes grades.jsonl into the run's folder, one line per item. Items already graded
there are skipped, so a run that stopped can be carried on. report.py reads it;
agree.py compares two grade files. --model and --file grade with another Gemini
model into another file, for comparison.
"""

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from app.articles import Articles, get_articles
from app.llm import LLMError
from app.region import Region, get_region
from evaluation.report import latest_run

JUDGE_MODEL = "gemini-4-argon"  # Google's frontier model for deep work; hydrogen, carbon and neon are faster
PROJECT = "lumen5-project"  # the Google Cloud project the credentials bill to
LOCATION = "global"  # the Gemini 4 models aren't offered in us-central1
# Which wording of the checklist a grade was given under; saved with each grade, so gradings can be compared.
# v1: the first. v2: reason before verdict, a giveaway defined, numbers must be in the article.
CHECKLIST_VERSION = "v3"  # v3: statements from the tutor's own knowledge are judged on whether they are right
GRADED_KINDS = ("multiple_choice", "click_case")
MAX_ARTICLE_CHARS = 30_000  # a longer article is cut, with a note; most are under 1,000
TRIES = 2  # a reply that isn't a complete form is asked for again once
BUSY_WAITS = (15, 45, 90)  # seconds to wait before asking again when Google says it is too busy (429)
GRADE_FILE = "grades.jsonl"

# Listed prices, dollars per million tokens (December 2026); thinking counts as output. The cost is
# recorded even when the account's access is free, so runs can be compared. Argon's introductory
# $2/$10 may have ended, so the standard price is used.
PRICES = {
    "gemini-4-argon": {"input": 4.00, "output": 20.00},
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50},
}

# What the judge decides about each item, in the order the report lists them.
CHECKS = {
    "right_answer": "The answer marked right is correct, and no other option (or other place to click) could also be defended",
    "feedback_accurate": "Every feedback line is true, including the reasons given for why wrong answers are wrong",
    "supported": "Each statement that cites an atlas article is backed by that article's text, every number and specific claim included",
    "answerable": "The item can be answered from what it shows and says: nothing like 'this artery' without saying or showing which",
    "no_giveaway": "Nothing lets a student pick the answer without the knowledge the item tests: not the title, the highlight, or the wording of the options",
    "believable_wrong_answers": "Each wrong option (or each near miss on a case) is something a well-prepared student could choose",
}
DEPTHS = ("recall", "one_step", "two_step")

SYSTEM = """You are an experienced anatomy examiner reviewing study questions written for medical students revising the heart.

Each item is either a multiple-choice question or a click case. In a click case the student sees a 3D model of the heart and clicks where the problem is; it is given to you in words: where a click counts as right, and the "near misses" that get their own explanation.

Judge only what is in front of you. For each check, first write one or two sentences of reasoning, then decide pass or fail from that reasoning. Be strict: a check fails if any part of the item breaks it. But fail only for a real problem: if your reasoning finds the problem minimal or not really there, the check passes.

- right_answer: {right_answer}.
- feedback_accurate: {feedback_accurate}. A wrong option can be rejected for a false reason: that fails this check even though the option is wrong.
- supported: {supported}. You are given each cited article in full. Check every number (percentages, lengths, ages) and every specific claim against the article the statement cites; one that appears only in another article, or nowhere, fails. A statement marked "measured on the 3D model" can't be checked against an article: count it as supported if it is plausible. A statement marked "the tutor's own knowledge" cites nothing, and the student is told it is unchecked: it is supported only if it is correct as a standard anatomy or physiology textbook would state it; fail it if it is wrong, overstated, or gives a number the textbooks don't agree on.
- answerable: {answerable}.
- no_giveaway: {no_giveaway}. A giveaway is a shortcut: the title naming the answer ("Find the proximal block"), the answer itself highlighted, the right option worded differently from the rest (longer, or with an abbreviation added), or one option that can be ruled in or out by wording alone. The clinical clues a student is meant to reason from are not giveaways, even when they lead straight to the answer: that is the question working.
- believable_wrong_answers: {believable_wrong_answers}.

Also label the depth of reasoning the item needs: recall (a fact, remembered), one_step (one inference from a fact), or two_step (two linked inferences, such as finding the lesion and then what else it affects).

Hand in your grade as JSON in the form given."""

# The form the judge fills in, as a JSON schema.
GRADE_SCHEMA = {
    "type": "object",
    "properties": {
        **{
            check: {
                "type": "object",
                # The reason comes first, so the verdict follows from it.
                "properties": {"reason": {"type": "string", "description": "One or two sentences of reasoning, written before deciding."}, "pass": {"type": "boolean"}},
                "required": ["reason", "pass"],
                "additionalProperties": False,
            }
            for check in CHECKS
        },
        "depth": {"type": "string", "enum": list(DEPTHS)},
    },
    "required": [*CHECKS, "depth"],
    "additionalProperties": False,
}


def items_in_run(folder: Path) -> list[dict[str, Any]]:
    """Every question and click case in a run, with the session it came from."""
    items = []
    for line in (folder / "runs.jsonl").read_text().splitlines():
        entry = json.loads(line)
        record = json.loads((folder / entry["file"]).read_text())
        for part_entry in record["parts"]:
            part = part_entry["part"]
            if part["kind"] in GRADED_KINDS:
                items.append({"file": entry["file"], "job": record["job"], "part": part})
    return items


def _source(statement: dict[str, Any]) -> str:
    source = statement.get("source") or {}
    if source.get("type") == "atlas":
        return f'(cites the atlas article "{source["article"]}")'
    if source.get("type") == "notes":
        return "(cites the student's notes)"
    if source.get("type") == "model":
        return "(measured on the 3D model)"
    if source.get("type") == "tutor":
        return "(the tutor's own knowledge; cites nothing, and is shown to the student as unchecked)"
    return ""


def _place(target: dict[str, Any], region: Region) -> str:
    """Where a click counts, in words: stretches of vessel in millimetres from their start, and whole structures."""
    places = []
    for stretch in target["regions"]:
        vessel = region.name_of(region.vessel_of(stretch["piece"]))
        piece = stretch["piece"].rsplit(".", 1)[-1]
        along = f"{stretch['from'] * 1000:.0f} to {stretch['to'] * 1000:.0f} mm along"
        places.append(f"the {vessel}, {along} it" if piece == "0" else f"the {vessel}, {along} its branch section {piece}")
    places += [f"anywhere on the {region.name_of(structure_id)}" for structure_id in target["structures"]]
    return "; or ".join(places)


def describe(item: dict[str, Any], region: Region) -> str:
    """The item as the judge reads it: what the student sees, with every feedback line and what it cites."""
    part = item["part"]
    lines = [f"Title: {part['title']}"]
    if part.get("story"):
        lines.append(f"Patient story: {part['story']}")
    lines.append(f"Question: {part['question']}")
    highlighted = [region.name_of(structure_id) for structure_id in part.get("highlight", [])]
    if part["kind"] == "multiple_choice":
        lines.append(f"Highlighted on the model: {', '.join(highlighted)}" if highlighted else "Nothing is highlighted on the model.")
        lines.append("Options, in the order shown, each with the feedback the student reads after picking it:")
        for letter, option in zip("ABCDE", part["options"]):
            lines.append(f"{letter}. {option['text']}{'  [marked right]' if option['correct'] else ''}")
            lines.append(f"   Feedback: {option['feedback']['text']} {_source(option['feedback'])}")
    else:
        feedback = part["feedback"]
        lines.append(f"A click counts as right on: {_place(part['answer'], region)}.")
        lines.append(f"Feedback for a right click: {feedback['correct']['text']} {_source(feedback['correct'])}")
        lines.append(f"Feedback for a wrong click elsewhere: {feedback['wrong']['text']} {_source(feedback['wrong'])}")
        for number, miss in enumerate(feedback["near_misses"], start=1):
            lines.append(f"Near miss {number}, a click on {_place(miss, region)}: {miss['statement']['text']} {_source(miss['statement'])}")
    return "\n".join(lines)


def cited_articles(part: dict[str, Any]) -> list[str]:
    """The atlas articles an item's statements cite, each once, in the order they first appear."""
    statements = [option["feedback"] for option in part.get("options", [])]
    if part["kind"] == "click_case":
        feedback = part["feedback"]
        statements += [feedback["correct"], feedback["wrong"], *(miss["statement"] for miss in feedback["near_misses"])]
    found: list[str] = []
    for statement in statements:
        source = statement.get("source") or {}
        if source.get("type") == "atlas" and source["article"] not in found:
            found.append(source["article"])
    return found


def task(item: dict[str, Any], region: Region, articles: Articles) -> str:
    texts = []
    for name in cited_articles(item["part"]):
        article = articles.get(name)
        if article is None:
            texts.append(f'=== Atlas article "{name}" ===\n(Not found in the atlas.)')
            continue
        text = article.text if len(article.text) <= MAX_ARTICLE_CHARS else article.text[:MAX_ARTICLE_CHARS] + "\n[The rest of this long article is left out.]"
        texts.append(f'=== Atlas article "{name}" ===\n{text}')
    return "\n\n".join(["The item:", describe(item, region), "The atlas articles it cites, in full:", *(texts or ["(It cites none.)"])])


def _complete(grade: Any) -> bool:
    """Whether a handed-in form has every check, each with a pass and a reason, and a known depth."""
    if not isinstance(grade, dict) or grade.get("depth") not in DEPTHS:
        return False
    return all(isinstance(grade.get(check), dict) and isinstance(grade[check].get("pass"), bool) and isinstance(grade[check].get("reason"), str) for check in CHECKS)


def client() -> Any:
    """A Vertex AI client signed in with Application Default Credentials."""
    from google import genai

    return genai.Client(vertexai=True, project=PROJECT, location=LOCATION)


def ask(judge: Any, model: str, contents: str, config: Any) -> Any:
    """One request to Gemini. When Google is too busy (429) it waits and asks again, a few times; any other refusal raises LLMError."""
    from google.genai import errors

    for wait in (*BUSY_WAITS, None):
        try:
            return judge.models.generate_content(model=model, contents=contents, config=config)
        except errors.APIError as error:
            if error.code != 429 or wait is None:
                raise LLMError(f"Gemini refused the request: {error}") from error
            print(f"  Gemini is busy (429); asking again in {wait} s")
            time.sleep(wait)
    raise AssertionError("unreachable")


def grade_item(judge: Any, item: dict[str, Any], region: Region, articles: Articles, model: str = JUDGE_MODEL) -> dict[str, Any]:
    """The judge's grade for one item, with the model that gave it and what it cost. The form comes back
    as JSON matching GRADE_SCHEMA. Raises LLMError if no complete form comes back."""
    from google.genai import types

    config = types.GenerateContentConfig(system_instruction=SYSTEM.format(**CHECKS), response_mime_type="application/json", response_json_schema=GRADE_SCHEMA)
    prices = PRICES.get(model, PRICES[JUDGE_MODEL])
    spent = {"input": 0, "output": 0}
    for _ in range(TRIES):
        reply = ask(judge, model, task(item, region, articles), config)
        usage = reply.usage_metadata
        spent["input"] += usage.prompt_token_count or 0
        spent["output"] += (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        try:
            grade = json.loads(reply.text or "")
        except json.JSONDecodeError:
            continue
        if _complete(grade):
            dollars = sum(spent[kind] * prices[kind] for kind in spent) / 1_000_000
            return {"grade": grade, "model": reply.model_version, "tokens": spent, "cost": round(dollars, 4)}
    raise LLMError(f"The judge did not hand in a complete grade for {item['part']['id']} after {TRIES} tries.")


def main(argv: list[str] | None = None, judge: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Grade every question and click case in a run, with Gemini as the judge. Can spend credit.")
    parser.add_argument("folder", nargs="?", type=Path, help="a run folder; the latest in data/eval_runs if left out")
    parser.add_argument("--model", default=JUDGE_MODEL, help=f"the Gemini model to grade with; default {JUDGE_MODEL}")
    parser.add_argument("--file", default=GRADE_FILE, help=f"the file in the run's folder to write to; default {GRADE_FILE}, which report.py reads")
    parser.add_argument("--allow-spend", action="store_true", help="needed: grading calls a paid model")
    args = parser.parse_args(argv)
    folder = args.folder or latest_run()
    graded_file = folder / args.file
    done = {(line["file"], line["part_id"]) for line in map(json.loads, graded_file.read_text().splitlines())} if graded_file.exists() else set()
    todo = [item for item in items_in_run(folder) if (item["file"], item["part"]["id"]) not in done]
    if not todo:
        print(f"Every item in {folder} is already graded in {args.file}.")
        return 0
    if not args.allow_spend:
        print(f"{len(todo)} items to grade with {args.model}, a few cents each. Add --allow-spend to grade them.")
        return 2

    judge = judge or client()
    region, articles = get_region(), get_articles()
    failed, total = 0, 0.0
    print(f"Grading {len(todo)} items in {folder} with {args.model} into {args.file}")
    with graded_file.open("a") as out:
        for number, item in enumerate(todo, start=1):
            part = item["part"]
            try:
                graded = grade_item(judge, item, region, articles, args.model)
            except LLMError as error:
                failed += 1
                print(f"[{number}/{len(todo)}] {part['title']}: FAILED ({error})")
                continue
            line = {"file": item["file"], **item["job"], "part_id": part["id"], "title": part["title"], "kind": part["kind"], "checklist": CHECKLIST_VERSION, **graded}
            out.write(json.dumps(line) + "\n")
            out.flush()
            total += graded["cost"]
            failing = [check for check in CHECKS if not graded["grade"][check]["pass"]]
            print(f"[{number}/{len(todo)}] {part['title']}: {graded['grade']['depth']}, " + (f"failed {', '.join(failing)}" if failing else "passed every check"))
    print(f"Done: {len(todo) - failed} graded, {failed} failed, ${total:.2f} at list price.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
