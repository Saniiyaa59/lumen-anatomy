"""Checks on one saved session: numbers about how it went (A, reliability) and rules it should follow (B).

Everything here reads a session record written by evaluation/run.py; nothing calls
the backend or Claude, so it is free and can be run again on old runs.

A rule is True (passed), False (broken) or None (doesn't apply to this session,
such as the exam rule in a quiz session). Each broken rule also gets a line in
`problems` saying what was wrong.
"""

from typing import Any, Callable

from app.agent import EXTRA_PREFIX, MAX_ANIMATIONS, PLAN_SIZES
from app.sessions import MAX_EXTRAS

QUESTION_KINDS = {"multiple_choice", "click_case"}  # parts that ask the student something
ANIMATION = "code_animation"

# Runs a saved animation part's code again: {"problems": [...], "unshown": [...]}, or None if it couldn't
# be tried (no Node). `unshown` lists steps whose notes name structures the step doesn't show
# (app.trial.unshown_steps). evaluation/report.py passes one built on app/trial.py.
Retrial = Callable[[dict[str, Any]], "dict[str, Any] | None"]

# Claude Opus 5.5, in dollars per million tokens (December 2026). Update if the model or its prices change.
# Cache writes are the 5-minute kind, 1.25 times the input price.
PRICES = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00}

# What each rule means, in the order the report lists them.
RULES = {
    "finished": "The session ran from start to summary without an error",
    "made_a_session": "The request got a planned session, not just a direct answer",
    "plan_size": "The plan has as many parts as its mode and length allow",
    "nothing_dropped": "No part was given up on after failing its checks",
    "quiz_mostly_questions": "Quiz: at most one planned part is not a question",
    "exam_only_questions": "Exam: every part is a question, extra parts included",
    "extras_within_limit": f"At most {MAX_EXTRAS} extra parts, never one straight after another",
    "asked_when_vague": "A vague request got a question before the plan",
    "no_question_when_clear": "A clear request was planned without asking first",
    "no_repeated_titles": "No two parts in the plan have the same title",
    "varied_stories": "No two patient stories in the session open with the same three words (such as 'a 58-year-old man')",
    "animations_within_limit": f"At most {MAX_ANIMATIONS} code animation in a session, and never as an extra part",
    "animation_when_expected": "A topic about movement (blood flowing through the heart) got a code animation",
    "animations_run": "Every code animation the student got runs through all its steps without an error, tried again here in Node",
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


def statements(found: Any) -> list[dict[str, Any]]:
    """Every statement in a part (or any piece of one), wherever it sits: notes, steps, beats, option feedback, near misses."""
    if isinstance(found, dict):
        if "text" in found and isinstance(found.get("source"), dict):
            return [found]
        return [statement for value in found.values() for statement in statements(value)]
    if isinstance(found, list):
        return [statement for value in found for statement in statements(value)]
    return []


def is_unverified(statement: dict[str, Any]) -> bool:
    """Said from the tutor's own knowledge: not checked against any text, and shown to the student as "Unverified"."""
    return statement["source"].get("type") == "tutor"


def animation_build(part: dict[str, Any], timings: list[dict[str, Any]]) -> dict[str, Any]:
    """How building one animation went, from the backend's timings: seconds spent, and hand-ins sent back for the code."""
    stage = [timing for timing in timings if timing.get("stage") == f"part {part['id']}"]
    did = [timing.get("did", "") for timing in stage]
    return {
        "seconds": round(sum(timing.get("claude_seconds", 0) + timing.get("here_seconds", 0) for timing in stage), 1),
        "sent_back": sum("rejected" in what for what in did),
        "code_sent_back": sum("rejected" in what and "part.code:" in what for what in did),
        "repaired": any(timing.get("stage") == f"repair {part['id']}" for timing in timings),
    }


def check_session(record: dict[str, Any], topic: dict[str, Any] | None = None, retrial: Retrial | None = None) -> dict[str, Any]:
    """The numbers and rules for one session record.

    `topic` is its entry in topics.json, for the rules about asking first and about animations.
    `retrial` runs each animation's code again; without one, `animations_run` is left unknown.
    """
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

    # Statements said from the tutor's own knowledge, which nothing checks.
    said = [statement for part in parts for statement in statements(part)]
    unverified = [statement for statement in said if is_unverified(statement)]
    asked_parts = [part for part in parts if part["kind"] in QUESTION_KINDS]
    in_questions = [statement for part in asked_parts for statement in statements(part)]
    numbers["statements"] = len(said)
    numbers["unverified"] = len(unverified)
    numbers["unverified_share"] = round(len(unverified) / len(said), 2) if said else None
    numbers["question_statements"] = len(in_questions)
    numbers["unverified_in_questions"] = sum(map(is_unverified, in_questions))

    # Code animations: how many, what building them took, and whether the code still runs.
    animations = [part for part in parts if part["kind"] == ANIMATION]
    builds = [animation_build(part, timings) for part in animations]
    numbers["animations"] = len(animations)
    numbers["animations_planned"] = sum(item["kind"] == ANIMATION for item in plan)
    planned_titles = {item["title"] for item in plan if item["kind"] == ANIMATION}
    numbers["animations_dropped"] = sum(reason.split(": ", 1)[0] in planned_titles for reason in state.get("dropped", []))
    numbers["animation_steps"] = [len(part["steps"]) for part in animations]
    numbers["animation_seconds"] = [build["seconds"] for build in builds]
    numbers["animation_code_sent_back"] = sum(build["code_sent_back"] for build in builds)
    numbers["animation_sent_back"] = sum(build["sent_back"] for build in builds)
    numbers["animations_repaired"] = sum(build["repaired"] for build in builds)
    tried = {part["id"]: retrial(part) for part in animations} if retrial else {}
    failing = {part_id: found["problems"] for part_id, found in tried.items() if found and found["problems"]}
    numbers["animations_tried"] = sum(found is not None for found in tried.values())
    # Logged, not a rule: steps whose notes name structures the step shows none of.
    unshown = [{"title": part["title"], "step_title": part["steps"][step["step"] - 1]["title"], **step} for part in animations if tried.get(part["id"]) for step in tried[part["id"]]["unshown"]]
    numbers["animation_step_count"] = sum(len(part["steps"]) for part in animations if tried.get(part["id"]))
    numbers["animation_steps_unshown"] = len(unshown)
    numbers["stories_repeating_an_opening"] = sum(openings.count(first) > 1 for first in openings)
    extras_in_a_row = any(is_extra(a) and is_extra(b) for a, b in zip(parts, parts[1:]))
    rules = {
        "finished": record["error"] is None and record["summary"] is not None,
        "made_a_session": bool(plan) if record["start"] else None,
        "plan_size": fewest <= len(plan) <= most if plan and fewest is not None else None,
        "nothing_dropped": numbers["dropped"] == 0 if record["start"] else None,
        "quiz_mostly_questions": sum(part["kind"] not in QUESTION_KINDS for part in planned_parts) <= 1 if job["mode"] == "quiz" and parts else None,
        "exam_only_questions": all(part["kind"] in QUESTION_KINDS for part in parts) if job["mode"] == "exam" and parts else None,
        "extras_within_limit": numbers["extras"] <= MAX_EXTRAS and not extras_in_a_row if parts else None,
        "asked_when_vague": asked > 0 if expect_question else None,
        "no_question_when_clear": asked == 0 if topic is not None and not expect_question else None,
        "no_repeated_titles": len(titles) == len(set(titles)) if plan else None,
        "varied_stories": not repeated if len(openings) > 1 else None,
        "animations_within_limit": len(animations) <= MAX_ANIMATIONS and not any(map(is_extra, animations)) if parts else None,
        "animation_when_expected": bool(animations) if topic and topic.get("expect_animation") and parts else None,
        "animations_run": not failing if numbers["animations_tried"] else None,
    }

    problems = []
    if not rules["finished"]:
        problems.append(f"did not finish: {record['error'] or 'no summary'}")
    if rules["made_a_session"] is False:
        problems.append("answered the request directly instead of planning a session" if record["start"].get("answer") else "the plan is empty")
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
    if rules["animations_within_limit"] is False:
        problems.append(f"{len(animations)} code animations" + (", one of them an extra part" if any(map(is_extra, animations)) else ""))
    if rules["animation_when_expected"] is False:
        problems.append("a topic about movement got no code animation")
    for part_id, found in failing.items():
        title = next(part["title"] for part in animations if part["id"] == part_id)
        problems.append(f"animation \"{title}\" fails when run again: {found[0]}")
    return {"job": job, "file": record.get("file"), "source": state.get("source"), "numbers": numbers, "rules": rules, "problems": problems, "unshown": unshown}
