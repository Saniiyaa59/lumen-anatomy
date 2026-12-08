"""Comparing the two animation guides: the one that teaches `kit`, and the one with `lumen` alone.

THIS CALLS CLAUDE AND SPENDS MONEY (about half a dollar an animation), so it asks for
--allow-spend. It needs ANTHROPIC_API_KEY in the repo's .env, and Node with
`npm install` done in frontend/ for the code's trial run. It does not need the server.

Each build is one code_animation part, made the way scripts/try_animation.py makes it:
no planning and no other parts, so the money goes on what `kit` changes. The topics
are in animation_topics.json. Both guides run on the same code, trial, model and
runtime (which always has `kit`); only the guide the agent is given differs
(app/animation_guide.py). Builds are interleaved, topic by topic and arm by arm, so
anything that drifts during a run falls on both arms alike.

Run from backend/ with the venv active:

    python -m evaluation.animations --pilot                    # says what it would spend
    python -m evaluation.animations --pilot --allow-spend      # 1 topic, 2 repeats, both arms
    python -m evaluation.animations --repeats 3 --allow-spend  # every topic, 3 repeats, both arms
    python -m evaluation.animations --report data/eval_runs/animations-<when>   # free: the report again

A third arm, `skills`, is built only when named. There the agent has no `kit`: it has
the skills it saved from earlier animations (app/skills.py). It is trained first: it
builds the `training` topics of animation_topics.json in order, from no skills, into
`library/` in the run's folder. Then it builds the same topics as the other arms, each
from a copy of that library of its own, so no test build sees what another saved and
the order they run in does not matter. One library is trained in a run, so its column
says what that library did, not what any library would.

With `--grow` the library is not frozen for the test: it grows as it would in use.
Within a repeat each skills build begins with what the builds before it saved. Each
repeat begins again from the trained library (carried on, its second build of a topic
would have the skills its first one wrote for that very topic), and every second repeat
takes the topics last to first. This is the tutor as it would run, at the price that a
build's place in the order is now part of its result. `--start-empty` leaves the training
out: the skills arm begins the test with no skills, as a tutor new to the job would.

    python -m evaluation.animations --arms raw skills --repeats 2 --start-empty --grow --allow-spend

    python -m evaluation.animations --arms raw skills --pilot --allow-spend     # 2 training topics, then the pilot
    python -m evaluation.animations --arms kit raw skills --repeats 2 --allow-spend
    python -m evaluation.animations --train-only --allow-spend                  # the training alone
    python -m evaluation.animations --arms raw skills --library data/eval_runs/animations-<when>/library --allow-spend   # no training: an earlier run's library
    python -m evaluation.animations --held-back --arms raw --repeats 1 --allow-spend   # the topics kept back for testing the critic (evaluation/critic.py)

Each run writes data/eval_runs/animations-<when>/: `meta.json` (model, effort, commit,
what was asked), `builds.jsonl` (one line per build, written as it finishes, so a run
that stops keeps what it built), a session of one part for each animation that was
finished, which the app can play, `report.md`, and `claude.jsonl`: every request made to
Claude and its reply, whole, one line each with the build it belongs to (`Recorded`).
That is a record to read afterwards, not a cache to answer from: a repeat that got the
first build's replies back would not be a second build. With the skills arm also `library/`
(the trained skills and the log of the training) and `copies/` (the library each test
build was given, with the log of that build).
"""

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from app.agent import Agent, AgentError, Brief, PlannedPart
from app.config import REPO_ROOT
from app.llm import LLMError, Usage
from app.session_schemas import Scope
from app.skills import SkillLibrary
from evaluation.checks import Retrial, animation_build
from evaluation.run import RUNS_DIR

TOPICS_FILE = Path(__file__).with_name("animation_topics.json")
ARMS = ("kit", "raw", "skills")
# The arms built when none is named: the two guides. `skills` is asked for by name, since it pays for its training first.
DEFAULT_ARMS = ("kit", "raw")
PART_ID = "p1-animation"
# Dollars per million tokens, Claude Opus 5.5 (December 2026). The cost is worked out from the token counts.
PRICES = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00}
# What one build is expected to cost, for the warning before spending: from the baseline run's animation session.
ESTIMATE_PER_BUILD = 0.55
# A training build writes skills as well as an animation: the first one built with skills cost $1.01 (2026-12-07).
ESTIMATE_PER_TRAINING_BUILD = 1.00
PILOT_TOPIC = "left-heart"
PILOT_REPEATS = 2
PILOT_TRAINING = 2  # how many training topics a pilot with the skills arm builds first

# Makes an agent for one build, adding to the usage given: `make(kit, usage)`, told about `kit` or not.
# For the skills arm it is called `make(False, usage, library)`, with the library that build is to use.
AgentMaker = Callable[..., Agent]


def _plain(thing: Any) -> Any:
    """Something JSON can hold, for a block of a request or a reply: the SDK's objects, and the tests' stand-ins for them."""
    if hasattr(thing, "model_dump"):
        return thing.model_dump(mode="json")
    if hasattr(thing, "__dict__"):
        return dict(vars(thing))
    return str(thing)


_record_lock = threading.Lock()


class Recorded:
    """An LLM that writes down what it is asked and what it answers, and is otherwise the one it wraps.

    One line per request in `file`: when, the build it was for (`about`), the model, the request (the instructions,
    the conversation so far and the tools offered) and the reply as it came, with its reasoning, its tool calls,
    why it stopped and what it used; or the error, if the request failed. Each request carries the whole
    conversation again, so a build of four requests holds its first one four times.
    """

    def __init__(self, llm: Any, file: Path, about: dict[str, Any]):
        self.llm, self.file, self.about = llm, file, about

    def __getattr__(self, name: str) -> Any:
        return getattr(self.llm, name)

    def ask(self, *, system: str, messages: list[dict], tools: list[dict] | None = None) -> Any:
        # Made plain now: the agent adds to this same list of messages as soon as the reply is back.
        asked = json.loads(json.dumps({"system": system, "messages": messages, "tools": tools}, default=_plain))
        line: dict[str, Any] = {"at": datetime.now().isoformat(timespec="seconds"), **self.about, "model": getattr(self.llm, "model", None), "effort": getattr(self.llm, "effort", None), "request": asked}
        started = time.monotonic()
        try:
            response = self.llm.ask(system=system, messages=messages, tools=tools)
        except Exception as error:
            self._write(line | {"seconds": round(time.monotonic() - started, 1), "error": f"{type(error).__name__}: {error}", "usage": getattr(error, "usage", None)})
            raise
        self._write(line | {"seconds": round(time.monotonic() - started, 1), "response": response})
        return response

    def _write(self, line: dict[str, Any]) -> None:
        try:
            with _record_lock, self.file.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(line, default=_plain) + "\n")
        except (OSError, TypeError, ValueError) as error:  # the reply is paid for: the build goes on without its record
            print(f"    could not write this request to {self.file.name}: {error}", flush=True)


def load_topics(chosen: list[str] | None = None, key: str = "topics") -> list[dict[str, str]]:
    """The topics every arm is tested on; with `key="training"` those the skills arm builds first, with `key="held_back"` those kept for a later test."""
    topics = json.loads(TOPICS_FILE.read_text(encoding="utf-8"))[key]
    if chosen:
        unknown = sorted(set(chosen) - {topic["id"] for topic in topics})
        if unknown:
            raise SystemExit(f"Unknown animation topics: {', '.join(unknown)}")
        topics = [topic for topic in topics if topic["id"] in chosen]
    return topics


def jobs(topics: list[dict[str, str]], arms: list[str], repeats: int, turn_about: bool = False) -> list[tuple[dict[str, str], str, int]]:
    """Every build, interleaved: each repeat goes through every topic, and each topic through every arm.

    With `turn_about` every second repeat takes the topics last to first, for a library that grows as it goes:
    the topic that came first, with the fewest skills, comes last the next time.
    """
    return [(topic, arm, repeat) for repeat in range(1, repeats + 1) for topic in (topics if repeat % 2 or not turn_about else topics[::-1]) for arm in arms]


def cost(usage: dict[str, Any]) -> float:
    """Dollars, from a usage snapshot. Its input tokens are the fresh ones: cache reads and writes are counted apart."""
    return round(
        (usage["input_tokens"] * PRICES["input"] + usage["output_tokens"] * PRICES["output"] + usage["cache_read_tokens"] * PRICES["cache_read"] + usage["cache_write_tokens"] * PRICES["cache_write"])
        / 1_000_000,
        4,
    )


def _calls(code: str, of: str) -> int:
    bare = re.sub(r"/\*.*?\*/|//[^\n]*", " ", code, flags=re.DOTALL)
    return len(re.findall(rf"(?<![\w$.]){of}\.\w+", bare))


def uses_kit(code: str) -> int:
    """How many times the code calls a `kit` helper. Comments don't count."""
    return _calls(code, "kit")


def uses_skills(code: str) -> int:
    """How many times the code calls a skill, saved before or handed in with it. Comments don't count."""
    return _calls(code, "skills")


def skill_numbers(events: list[dict[str, Any]], part: dict[str, Any] | None) -> dict[str, Any]:
    """What the library's log says of one build with skills (app/skills.py): what there was to call, and what came of it."""
    ended = next((event for event in reversed(events) if event["event"] == "build_finished"), {})
    on_file = ended.get("library_before") or next((event.get("library", []) for event in events if event["event"] == "build_started"), [])
    return {
        "skills_on_file": on_file,
        "skills_read": list(dict.fromkeys(event["skill"] for event in events if event["event"] == "skill_read")),
        "skills_reused": ended.get("reused", []),  # saved before this build, and called by the code that was accepted
        "skills_added": ended.get("saved", []),
        # Each time a hand-in was sent back because a skill that was on file threw: its own fault or a wrong input, the trial cannot say.
        "skills_failed": [event["skill"] for event in events if event["event"] == "skill_failed" and event.get("on_file")],
        "skill_calls": uses_skills(part["code"]) if part else None,
        # What it wrote this time that was not the animation's own code: the skills its code carries that were not on file before.
        "new_skill_chars": sum(len(skill["code"]) for skill in part.get("skills", []) if skill["name"] not in on_file) if part else None,
    }


def build_one(
    make_agent: AgentMaker,
    topic: dict[str, str],
    arm: str,
    repeat: int,
    retrial: Retrial | None = None,
    library: SkillLibrary | None = None,
    phase: str = "test",
    record: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Build one animation. Returns its line for builds.jsonl, and the part (as JSON) if it was finished.

    `library` is the skills the skills arm builds with, and adds to. `phase` is "train" for a build
    that is there to fill the library, which the report keeps out of the comparison. `record` is
    the file every request to Claude and its reply are written to, whole (`Recorded`).
    """
    usage = Usage()
    agent = make_agent(False, usage, library) if arm == "skills" else make_agent(arm == "kit", usage)
    if record is not None:
        agent.llm = Recorded(agent.llm, record, {"topic": topic["id"], "arm": arm, "repeat": repeat, "phase": phase})
    logged = len(library.events()) if library is not None else 0
    item = PlannedPart(PART_ID, topic["title"], "code_animation", topic["intent"])
    brief = Brief(request=topic["title"], scope=Scope(can_show=[topic["title"]], words_only=[]), plan=[item])
    started = time.monotonic()
    part, error = None, None
    try:
        part = agent.build(brief, item).model_dump(mode="json", by_alias=True)
    except AgentError as given_up:
        error = "given up: " + " | ".join(given_up.problems)[:2000]
    except LLMError as stopped:
        error = f"stopped: {stopped}"[:2000]
    seconds = round(time.monotonic() - started, 1)

    spent = usage.snapshot()
    timings = spent.pop("timings")
    built = animation_build({"id": PART_ID}, timings)
    hand_ins = [timing.get("did", "") for timing in timings if timing.get("stage") == f"part {PART_ID}" and timing.get("did", "").startswith("submit_code_animation")]
    line: dict[str, Any] = {
        "topic": topic["id"],
        "arm": arm,
        "repeat": repeat,
        "phase": phase,
        "ok": part is not None,
        "error": error,
        "seconds": seconds,
        "claude_calls": spent["calls"],
        "input_tokens": spent["input_tokens"],
        "output_tokens": spent["output_tokens"],
        "cache_read_tokens": spent["cache_read_tokens"],
        "cache_write_tokens": spent["cache_write_tokens"],
        "cost": cost(spent),
        "hand_ins": len(hand_ins),
        "first_try": bool(hand_ins) and "accepted" in hand_ins[0],
        "sent_back": built["sent_back"],
        "code_sent_back": built["code_sent_back"],
        "code_chars": len(part["code"]) if part else None,
        "steps": len(part["steps"]) if part else None,
        "kit_calls": uses_kit(part["code"]) if part else None,
        "retrial_problems": None,
        "unshown_steps": None,
        "timings": timings,
    }
    if library is not None:
        line |= skill_numbers(library.events()[logged:], part)
    if part is not None and retrial is not None:
        found = retrial(part)
        if found is not None:
            line["retrial_problems"] = found["problems"]
            line["unshown_steps"] = len(found["unshown"])
    return line, part


def session_of(part: dict[str, Any], topic: dict[str, str]) -> dict[str, Any]:
    """A session of one part, which the app can play: what scripts/try_animation.py writes."""
    return {
        "format": "lumen.session/0.1",
        "session_id": "animation-trial",
        "region": "heart",
        "request": topic["title"],
        "scope": {"can_show": [topic["title"]], "words_only": []},
        "plan": [{"part_id": PART_ID, "title": topic["title"], "kind": "code_animation"}],
        "parts": [part],
        "summary": {"solid": [], "shaky": [], "sources": []},
    }


def commit() -> str:
    """The commit the run was made on, marked when the working tree has changes not committed."""
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{head}+changes" if dirty else head


# The report


def _median(values: list[float]) -> str:
    present = [value for value in values if value is not None]
    if not present:
        return "-"
    middle = statistics.median(present)
    return f"{middle:,.0f}" if middle >= 100 else f"{middle:.2f}".rstrip("0").rstrip(".")


def _share(count: int, total: int) -> str:
    return f"{count}/{total}" if total else "-"


def first_hand_in_tokens(line: dict[str, Any]) -> int | None:
    """Output tokens of the reply that first handed the animation in: the writing of it, before anything was read again or sent back.

    A build's whole cost turns a good deal on luck (a quotation got wrong, an article more read). This is the part of it the guide decides.
    """
    return next(
        (timing.get("output_tokens") for timing in line.get("timings") or [] if timing.get("stage") == f"part {PART_ID}" and timing.get("did", "").startswith("submit_code_animation")),
        None,
    )


def _names(names: list[str] | None) -> str:
    return ", ".join(names) if names else "-"


def skills_section(folder: Path, meta: dict[str, Any], trained: list[dict[str, Any]], tested: list[dict[str, Any]]) -> list[str]:
    """The report on the skills arm: its training, the library that came of it, and what the test builds did with that."""
    out = ["", "## The skills arm", ""]
    if trained:
        out += [
            f"Trained on {len(trained)} animations, in this order, beginning with no skills: ${sum(line['cost'] for line in trained):.2f} in all. "
            "That is paid once, before any test build, and is not in the table by arm.",
            "",
            "| | Training topic | Finished | Hand-ins | Cost, $ | Skills on file | Called | Added |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for number, line in enumerate(trained, start=1):
            out.append(
                f"| {number} | {line['topic']} | {'yes' if line['ok'] else 'no'} | {line['hand_ins']} | {line['cost']:.2f} | {len(line.get('skills_on_file') or [])} "
                f"| {_names(line.get('skills_reused'))} | {_names(line.get('skills_added'))} |"
            )
    elif meta.get("library_from"):
        out.append(f"Not trained in this run: the library is a copy of `{meta['library_from']}`.")
    elif meta.get("start_empty"):
        out.append("Not trained: the skills arm began the test with no skills at all, so every skill it called was one a test build had saved.")

    library = SkillLibrary(folder / "library").all()
    began = "the library above" if library else "no skills"
    if meta.get("grow"):
        how = (
            "The library grew through the test, as it would in use: within a repeat each build began with what the builds before it had saved. "
            f"Each repeat began again from {began}, and every second one took the topics last to first. So a build's place in the order is part of its result."
        )
    else:
        how = f"Each test build began from {began}, in a copy of its own, so what one saved no other saw."
    if library:
        out += ["", "### The library the test builds began with", ""]
        out += ["| Skill | Written for | Characters | Animations that used it before the test | Test builds that call it | Times it threw in a test |", "|---|---|---|---|---|---|"]
        for skill in library:
            calling = sum(skill.name in (line.get("skills_reused") or []) for line in tested)
            threw = sum((line.get("skills_failed") or []).count(skill.name) for line in tested)
            out.append(f"| `{skill.signature().replace('|', chr(92) + '|')}` | {skill.made_for} | {len(skill.code):,} | {skill.uses} | {_share(calling, len(tested))} | {threw} |")
    elif trained:
        out += ["", "The training saved no skill, so the test builds began with none."]

    if tested:
        finished = [line for line in tested if line["ok"]]
        wrote = [line for line in tested if line.get("skills_added")]
        rows = {
            "Finished builds that call a saved skill": _share(sum(bool(line.get("skills_reused")) for line in finished), len(finished)),
            "Calls of skills in the code (median, finished)": _median([line.get("skill_calls") for line in finished]),
            "Builds that read a skill's code": _share(sum(bool(line.get("skills_read")) for line in tested), len(tested)),
            "Hand-ins sent back because a saved skill threw (all)": str(sum(len(line.get("skills_failed") or []) for line in tested)),
            "Builds that saved a new skill": _share(len(wrote), len(tested)),
            "Characters of new skills, where some were written (median)": _median([line.get("new_skill_chars") for line in finished if line.get("new_skill_chars")]),
            "Characters written, code and new skills (median, finished)": _median([line["code_chars"] + (line.get("new_skill_chars") or 0) for line in finished]),
        }
        began_with = {skill.name for skill in library}

        def later(line: dict[str, Any]) -> list[str]:
            """The skills a build called that an earlier test build saved, not the training."""
            return [name for name in line.get("skills_reused") or [] if name not in began_with]

        if meta.get("grow"):
            rows["Finished builds that call a skill saved earlier in the test"] = _share(sum(bool(later(line)) for line in finished), len(finished))
        out += ["", "### What the test builds did", "", how, "", "| | skills |", "|---|---|", *(f"| {name} | {value} |" for name, value in rows.items())]
        out += ["", "In the order they were built. Called: the skills on file that the accepted code calls; those saved earlier in the test, not in training, are in italics.", ""]
        out += ["| Topic | Repeat | Skills on file | Called | Added |", "|---|---|---|---|---|"]
        for line in tested:
            called = [f"*{name}*" if name in later(line) else name for name in line.get("skills_reused") or []]
            out.append(f"| {line['topic']} | {line['repeat']} | {len(line.get('skills_on_file') or [])} | {_names(called)} | {_names(line.get('skills_added'))} |")
    return out


def arm_numbers(lines: list[dict[str, Any]]) -> dict[str, str]:
    """The row of the summary table for one arm's builds."""
    finished = [line for line in lines if line["ok"]]
    retried = [line for line in finished if line["retrial_problems"] is not None]
    shown = [line for line in finished if line["unshown_steps"] is not None]
    return {
        "Builds": str(len(lines)),
        "Finished": _share(len(finished), len(lines)),
        "Passed the trial on the first hand-in": _share(sum(line["first_try"] for line in lines), len(lines)),
        "Hand-ins sent back for the code (all)": str(sum(line["code_sent_back"] for line in lines)),
        "Hand-ins sent back (all)": str(sum(line["sent_back"] for line in lines)),
        "Hand-ins per build (median)": _median([line["hand_ins"] for line in lines]),
        "Output tokens (median)": _median([line["output_tokens"] for line in lines]),
        "Output tokens of the first hand-in (median)": _median([first_hand_in_tokens(line) for line in lines]),
        "Cost per build, $ (median)": _median([line["cost"] for line in lines]),
        "Cost, $ (all)": f"{sum(line['cost'] for line in lines):.2f}",
        "Seconds to build (median)": _median([line["seconds"] for line in lines]),
        "Code characters (median, finished)": _median([line["code_chars"] for line in finished]),
        "Steps (median, finished)": _median([line["steps"] for line in finished]),
        "Finished builds that call `kit`": _share(sum(bool(line["kit_calls"]) for line in finished), len(finished)),
        "Finished builds that fail the trial run again": _share(sum(bool(line["retrial_problems"]) for line in retried), len(retried)) if retried else "-",
        "Steps that don't show what their notes name": _share(sum(line["unshown_steps"] for line in shown), sum(line["steps"] for line in shown)) if shown else "-",
    }


def _about_skills_arm(meta: dict[str, Any]) -> str:
    """One sentence for the top of the report: where the skills arm's skills came from in this run."""
    if meta.get("start_empty"):
        return "`skills` is `lumen` and whatever skills the agent saved in earlier builds of this test: it began with none (below). "
    if meta.get("library_from"):
        return "`skills` is `lumen` and the skills of a library saved in an earlier run (below): one library, so the column says what that one did. "
    return "`skills` is `lumen` and the skills the agent saved while it was trained, on other animations than these (below): one library, so the column says what that one did. "


def report(folder: Path) -> str:
    """The report for a run's builds.jsonl, as markdown."""
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8")) if (folder / "meta.json").exists() else {}
    every = [json.loads(row) for row in (folder / "builds.jsonl").read_text(encoding="utf-8").splitlines() if row.strip()]
    # The skills arm's training builds fill its library: they are reported apart, and compared with nothing.
    trained = [line for line in every if line.get("phase") == "train"]
    lines = [line for line in every if line.get("phase") != "train"]
    arms = [arm for arm in ARMS if any(line["arm"] == arm for line in lines)]
    with_skills = bool(trained) or "skills" in arms
    out = [
        "# Animations: `kit`, `lumen` alone, and skills the agent saved" if with_skills else "# Animation guides: `kit` against `lumen` alone",
        "",
        f"Run `{folder.name}`: model {meta.get('model', '?')}, effort {meta.get('effort', '?')}, commit {meta.get('commit', '?')}. "
        f"{len(lines)} builds. `kit` is the guide that teaches the helpers; `raw` is the guide with `lumen` alone. "
        + (_about_skills_arm(meta) if with_skills else "")
        + "With this few builds a difference is a lead to look into, not a proven effect.",
    ]
    if lines:
        out += ["", "## By arm", "", "| | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
        rows = {arm: arm_numbers([line for line in lines if line["arm"] == arm]) for arm in arms}
        for name in rows[arms[0]]:
            out.append(f"| {name} | " + " | ".join(rows[arm][name] for arm in arms) + " |")
        out += ["", "## By topic", "", "Finished, passed on the first hand-in, and median cost in dollars, for each arm.", "", "| Topic | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
        for topic in dict.fromkeys(line["topic"] for line in lines):
            cells = []
            for arm in arms:
                mine = [line for line in lines if line["topic"] == topic and line["arm"] == arm]
                cells.append(f"{sum(line['ok'] for line in mine)}/{len(mine)} done, {sum(line['first_try'] for line in mine)} first try, ${_median([line['cost'] for line in mine])}")
            out.append(f"| {topic} | " + " | ".join(cells) + " |")
    if with_skills:
        out += skills_section(folder, meta, trained, [line for line in lines if line["arm"] == "skills"])
    failures = [line for line in every if not line["ok"] or line["retrial_problems"]]
    if failures:
        out += ["", "## What went wrong", ""]
        for line in failures:
            said = line["error"] or "; ".join(line["retrial_problems"])
            where = "training" if line.get("phase") == "train" else f"repeat {line['repeat']}"
            out.append(f"- {line['topic']} ({line['arm']}, {where}): {said[:300]}")
    return "\n".join(out) + "\n"


# Running


def default_maker() -> AgentMaker:
    from app.articles import get_articles
    from app.llm import ClaudeLLM
    from app.region import get_region

    llm, region, articles = ClaudeLLM(), get_region(), get_articles()
    # Skills off for the two guides whatever .env says: with ANIMATION_SKILLS=true they would otherwise be given skills in place of their guide.
    # The skills arm hands in the library its build is to use, never the one in the settings.
    # The critic off too, whatever .env says: this measures what the agent builds by itself, and evaluation/critic.py reads it afterwards.
    return lambda kit, usage, skills=False: Agent(llm, region, articles, usage, animation_kit=kit, skills=skills, critic=False)


def default_retrial() -> Retrial:
    from evaluation.report import node_retrial

    return node_retrial()


def main(argv: list[str] | None = None, make_agent: AgentMaker | None = None, retrial: Retrial | None = None, runs_dir: Path = RUNS_DIR) -> int:
    parser = argparse.ArgumentParser(description="Compare the animation guide that teaches `kit` with the one that gives `lumen` alone, and with skills the agent saved. Spends API credit.")
    parser.add_argument("--topics", nargs="+", help="topic ids from animation_topics.json; every topic if not given")
    parser.add_argument("--held-back", action="store_true", help="build the `held_back` topics of animation_topics.json in place of the usual ones: topics the critic was not developed on")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=list(DEFAULT_ARMS), help="kit and raw if not given; skills is trained first, unless --library is given")
    parser.add_argument("--repeats", type=int, default=3, help="how many times each topic is built in each arm")
    parser.add_argument("--pilot", action="store_true", help=f"a small first run: {PILOT_TOPIC}, {PILOT_REPEATS} repeats, each arm; the skills arm trains on {PILOT_TRAINING} topics only")
    parser.add_argument("--library", type=Path, metavar="FOLDER", help="for the skills arm: test with the library.json in this folder, such as an earlier run's `library`, and train nothing")
    parser.add_argument("--train-only", action="store_true", help="build the skills arm's training topics into a library, and stop")
    parser.add_argument("--start-empty", action="store_true", help="the skills arm is not trained: it begins the test with no skills, and has what its own test builds save (with --grow) or nothing")
    parser.add_argument(
        "--grow",
        action="store_true",
        help="the skills arm keeps what its test builds save: within a repeat each begins with the library the one before it left. Every repeat begins again from the trained library, and every second one takes the topics last to first",
    )
    parser.add_argument("--allow-spend", action="store_true", help="needed: every build calls Claude")
    parser.add_argument("--no-node", action="store_true", help="don't run each finished animation through the trial again (free, about a second each)")
    parser.add_argument("--report", type=Path, metavar="FOLDER", help="write the report for a run that already happened, and spend nothing")
    args = parser.parse_args(argv)

    if args.report:
        (args.report / "report.md").write_text(report(args.report), encoding="utf-8")
        print(f"Written to {args.report / 'report.md'}")
        return 0

    if args.library and args.train_only:
        raise SystemExit("--train-only trains a new library: leave --library out.")
    if args.start_empty and (args.library or args.train_only):
        raise SystemExit("--start-empty begins with no skills: leave --library and --train-only out.")
    if args.library and not (args.library / "library.json").is_file():
        raise SystemExit(f"There is no library.json in {args.library}")
    arms = [] if args.train_only else args.arms
    topics = load_topics([PILOT_TOPIC] if args.pilot else args.topics, key="held_back" if args.held_back and not args.pilot else "topics")
    repeats = PILOT_REPEATS if args.pilot else args.repeats
    todo = jobs(topics, arms, repeats, turn_about=args.grow)
    training: list[dict[str, str]] = []
    if args.train_only or ("skills" in arms and not args.library and not args.start_empty):
        training = load_topics(key="training")[: PILOT_TRAINING if args.pilot else None]
    if not args.allow_spend:
        said = [] if args.train_only else [f"{len(todo)} animations to build ({len(topics)} topics × {len(arms)} arms × {repeats} repeats), about ${ESTIMATE_PER_BUILD * len(todo):.0f} at ${ESTIMATE_PER_BUILD} each."]
        if training:
            said.append(f"{len(training)} training animations for the skills arm{'' if args.train_only else ' before them'}, about ${ESTIMATE_PER_TRAINING_BUILD * len(training):.0f} at ${ESTIMATE_PER_TRAINING_BUILD:.2f} each.")
        print(" ".join(said) + " Add --allow-spend to build them.")
        return 1

    make_agent = make_agent or default_maker()
    if retrial is None and not args.no_node:
        retrial = default_retrial()
    folder = runs_dir / f"animations-{datetime.now():%Y-%m-%d_%H%M%S}"
    folder.mkdir(parents=True)
    probe = make_agent(True, Usage())
    meta = {
        "started": datetime.now().isoformat(timespec="seconds"),
        "model": getattr(probe.llm, "model", "?"),
        "effort": getattr(probe.llm, "effort", "?"),
        "commit": commit(),
        "topics": [topic["id"] for topic in topics],
        "held_back": bool(args.held_back and not args.pilot),
        "arms": arms,
        "repeats": repeats,
    }
    # The library the skills arm is tested with: trained here, or a copy of one trained before.
    trained: SkillLibrary | None = None
    if training or "skills" in arms:
        trained = SkillLibrary(folder / "library")
        trained.directory.mkdir()
        if args.library:
            shutil.copyfile(args.library / "library.json", trained.file)
        meta |= {"training": [topic["id"] for topic in training], "library_from": str(args.library) if args.library else None, "grow": args.grow, "start_empty": args.start_empty}
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    spent = 0.0
    record = folder / "claude.jsonl"
    with (folder / "builds.jsonl").open("a", encoding="utf-8") as builds:

        def keep(line: dict[str, Any], part: dict[str, Any] | None, topic: dict[str, str], name: str) -> None:
            nonlocal spent
            builds.write(json.dumps(line) + "\n")
            builds.flush()
            if part is not None:
                (folder / f"{name}.json").write_text(json.dumps(session_of(part, topic), indent=2) + "\n", encoding="utf-8")
            spent += line["cost"]
            outcome = "finished" if line["ok"] else line["error"][:120]
            print(f"    {outcome}; {line['hand_ins']} hand-ins, {line['seconds']:.0f} s, ${line['cost']:.2f} (${spent:.2f} so far)", flush=True)
            if "skills_on_file" in line:
                print(f"    skills: {len(line['skills_on_file'])} on file; called {_names(line['skills_reused'])}; added {_names(line['skills_added'])}", flush=True)

        for number, topic in enumerate(training, start=1):
            print(f"[training {number}/{len(training)}] {topic['id']} ...", flush=True)
            line, part = build_one(make_agent, topic, "skills", 1, retrial, library=trained, phase="train", record=record)
            keep(line, part, topic, f"train-{topic['id']}")
        for number, (topic, arm, repeat) in enumerate(todo, start=1):
            print(f"[{number}/{len(todo)}] {topic['id']} ({arm}, repeat {repeat}) ...", flush=True)
            library = None
            if arm == "skills" and trained is not None:
                # A copy of the trained library, never the library itself. Frozen: a copy for this build alone, so that it may save
                # skills like any build and no other test build sees them. Growing: one copy for the whole repeat, which each build adds to.
                library = SkillLibrary(folder / "copies" / (f"repeat-{repeat}" if args.grow else f"{topic['id']}-{repeat}"))
                if not library.directory.is_dir():
                    library.directory.mkdir(parents=True)
                    if trained.file.is_file():
                        shutil.copyfile(trained.file, library.file)
            line, part = build_one(make_agent, topic, arm, repeat, retrial, library=library, record=record)
            keep(line, part, topic, f"{topic['id']}-{arm}-{repeat}")

    (folder / "report.md").write_text(report(folder), encoding="utf-8")
    print(f"\nWritten to {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
