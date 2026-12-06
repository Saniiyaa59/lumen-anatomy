"""Checks on one saved session: numbers about how it went (A, reliability) and rules it should follow (B).

Everything here reads a session record written by evaluation/run.py; nothing calls
the backend or Claude, so it is free and can be run again on old runs.

A rule is True (passed), False (broken) or None (doesn't apply to this session,
such as the exam rule in a quiz session). Each broken rule also gets a line in
`problems` saying what was wrong.
"""

from typing import Any

from app.agent import EXTRA_PREFIX, PLAN_SIZES
from app.sessions import MAX_EXTRAS

QUESTION_KINDS = {"multiple_choice", "click_case"}  # parts that ask the student something

# Claude Opus 5.5, in dollars per million tokens (December 2026). Update if the model or its prices change.
# Cache writes are the 5-minute kind, 1.25 times the input price.
PRICES = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00}

# What each rule means, in the order the report lists them.
RULES = {
    "finished": "The session ran from start to summary without an error",
    "plan_size": "The plan has as many parts as its mode and length allow",
    "nothing_dropped": "No part was given up on after failing its checks",
    "quiz_mostly_questions": "Quiz: at most one planned part is not a question",
    "exam_only_questions": "Exam: every part is a question, extra parts included",
    "extras_within_limit": f"At most {MAX_EXTRAS} extra parts, never one straight after another",
    "asked_when_vague": "A vague request got a question before the plan",
    "no_question_when_clear": "A clear request was planned without asking first",
    "no_repeated_titles": "No two parts in the plan have the same title",
    "varied_stories": "No two patient stories in the session open with the same three words (such as 'a 58-year-old man')",
}


def opening(story: str) -> str:
    """The first three words of a patient story, usually its age and sex, to spot stories written from one template."""
    return " ".join(story.lower().replace(",", " ").split()[:3])


def cost(state: dict[str, Any]) -> float | None:
    """What the session cost in dollars, from the backend's token counts. None for a session with no record of them."""
    if not state or state.get("input_tokens") is None:
        return None
    read, write = state.get("cache_read_tokens", 0), state.get("cache_write_tokens", 0)
    fresh = state["input_tokens"] - read - write
    dollars = fresh * PRICES["input"] + read * PRICES["cache_read"] + write * PRICES["cache_write"] + state["output_tokens"] * PRICES["output"]
    return round(dollars / 1_000_000, 4)


def is_extra(part: dict[str, Any]) -> bool:
    return part["id"].startswith(EXTRA_PREFIX)


def check_session(record: dict[str, Any], topic: dict[str, Any] | None = None) -> dict[str, Any]:
    """The numbers and rules for one session record. `topic` is its entry in topics.json, for the rules about asking first."""
    job = record["job"]
    parts = [entry["part"] for entry in record["parts"]]
    plan = (record["start"] or {}).get("plan", [])
    state = record["state"] or {}
    timings = state.get("timings", [])
    planned_parts = [part for part in parts if not is_extra(part)]
    asked = len(record["questions"])
    expect_question = bool(topic and topic.get("expect_question"))

    # After a wrong answer: was the next part an extra one the tutor added for it?
    missed = [index for index, entry in enumerate(record["parts"]) if any(not answer["correct"] for answer in entry["answers"])]
    followed = [index for index in missed if index + 1 < len(parts) and is_extra(parts[index + 1])]
    waits = [entry["waited"] for entry in record["parts"][1:]]

    numbers = {
        "parts": len(parts),
        "planned": len(plan),
        "extras": sum(map(is_extra, parts)),
        "dropped": len(state.get("dropped", [])),
        "questions": sum(part["kind"] in QUESTION_KINDS for part in parts),
        "question_share": round(sum(part["kind"] in QUESTION_KINDS for part in parts) / len(parts), 2) if parts else None,
        "asked_first": asked,
        "missed": len(missed),
        "missed_then_extra": len(followed),
        "right_positions": [next(i for i, option in enumerate(part["options"]) if option["correct"]) for part in parts if part["kind"] == "multiple_choice"],
        "option_counts": [len(part["options"]) for part in parts if part["kind"] == "multiple_choice"],
        "claude_calls": state.get("claude_calls"),
        "sent_back": sum("rejected" in timing.get("did", "") for timing in timings),
        "cost": cost(state),
        "to_plan": record["seconds"].get("to_plan"),
        "to_first_part": record["seconds"].get("to_first_part"),
        "longest_wait": max(waits) if waits else None,
        "total_seconds": record["seconds"].get("total"),
    }

    fewest, most = PLAN_SIZES.get((job["mode"], job["length"]), (None, None))
    titles = [item["title"].strip().lower() for item in plan]
    openings = [opening(part["story"]) for part in parts if part.get("story")]
    repeated = sorted({first for first in openings if openings.count(first) > 1})
    numbers["stories"] = len(openings)
    numbers["stories_repeating_an_opening"] = sum(openings.count(first) > 1 for first in openings)
    extras_in_a_row = any(is_extra(a) and is_extra(b) for a, b in zip(parts, parts[1:]))
    rules = {
        "finished": record["error"] is None and record["summary"] is not None,
        "plan_size": fewest <= len(plan) <= most if plan and fewest is not None else None,
        "nothing_dropped": numbers["dropped"] == 0 if record["start"] else None,
        "quiz_mostly_questions": sum(part["kind"] not in QUESTION_KINDS for part in planned_parts) <= 1 if job["mode"] == "quiz" and parts else None,
        "exam_only_questions": all(part["kind"] in QUESTION_KINDS for part in parts) if job["mode"] == "exam" and parts else None,
        "extras_within_limit": numbers["extras"] <= MAX_EXTRAS and not extras_in_a_row if parts else None,
        "asked_when_vague": asked > 0 if expect_question else None,
        "no_question_when_clear": asked == 0 if topic is not None and not expect_question else None,
        "no_repeated_titles": len(titles) == len(set(titles)) if plan else None,
        "varied_stories": not repeated if len(openings) > 1 else None,
    }

    problems = []
    if not rules["finished"]:
        problems.append(f"did not finish: {record['error'] or 'no summary'}")
    if rules["plan_size"] is False:
        problems.append(f"plan has {len(plan)} parts; a {job['length']} {job['mode']} session takes {fewest} to {most}")
    if rules["nothing_dropped"] is False:
        problems += [f"dropped: {reason}" for reason in state["dropped"]]
    if rules["quiz_mostly_questions"] is False or rules["exam_only_questions"] is False:
        others = [f"{part['title']} ({part['kind']})" for part in parts if part["kind"] not in QUESTION_KINDS]
        problems.append(f"{job['mode']} session has parts that are not questions: {'; '.join(others)}")
    if rules["extras_within_limit"] is False:
        problems.append(f"{numbers['extras']} extra parts" + (", two in a row" if extras_in_a_row else ""))
    if rules["asked_when_vague"] is False:
        problems.append("planned a vague request without asking what to cover")
    if rules["no_question_when_clear"] is False:
        problems.append(f"asked {asked} question(s) before planning a clear request")
    if rules["no_repeated_titles"] is False:
        problems.append("the plan repeats a title")
    if rules["varied_stories"] is False:
        problems += [f'{openings.count(first)} stories open with "{first}…"' for first in repeated]
    return {"job": job, "file": record.get("file"), "source": state.get("source"), "numbers": numbers, "rules": rules, "problems": problems}
