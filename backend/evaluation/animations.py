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

Each run writes data/eval_runs/animations-<when>/: `meta.json` (model, effort, commit,
what was asked), `builds.jsonl` (one line per build, written as it finishes, so a run
that stops keeps what it built), a session of one part for each animation that was
finished, which the app can play, and `report.md`.
"""

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from app.agent import Agent, AgentError, Brief, PlannedPart
from app.config import REPO_ROOT
from app.llm import LLMError, Usage
from app.session_schemas import Scope
from evaluation.checks import Retrial, animation_build
from evaluation.run import RUNS_DIR

TOPICS_FILE = Path(__file__).with_name("animation_topics.json")
ARMS = ("kit", "raw")
PART_ID = "p1-animation"
# Dollars per million tokens, Claude Opus 5.5 (December 2026). The cost is worked out from the token counts.
PRICES = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00}
# What one build is expected to cost, for the warning before spending: from the baseline run's animation session.
ESTIMATE_PER_BUILD = 0.55
PILOT_TOPIC = "left-heart"
PILOT_REPEATS = 2

# Makes an agent for one build: told about `kit` or not, adding to the usage given.
AgentMaker = Callable[[bool, Usage], Agent]


def load_topics(chosen: list[str] | None = None) -> list[dict[str, str]]:
    topics = json.loads(TOPICS_FILE.read_text(encoding="utf-8"))["topics"]
    if chosen:
        unknown = sorted(set(chosen) - {topic["id"] for topic in topics})
        if unknown:
            raise SystemExit(f"Unknown animation topics: {', '.join(unknown)}")
        topics = [topic for topic in topics if topic["id"] in chosen]
    return topics


def jobs(topics: list[dict[str, str]], arms: list[str], repeats: int) -> list[tuple[dict[str, str], str, int]]:
    """Every build, interleaved: each repeat goes through every topic, and each topic through every arm."""
    return [(topic, arm, repeat) for repeat in range(1, repeats + 1) for topic in topics for arm in arms]


def cost(usage: dict[str, Any]) -> float:
    """Dollars, from a usage snapshot. Its input tokens are the fresh ones: cache reads and writes are counted apart."""
    return round(
        (usage["input_tokens"] * PRICES["input"] + usage["output_tokens"] * PRICES["output"] + usage["cache_read_tokens"] * PRICES["cache_read"] + usage["cache_write_tokens"] * PRICES["cache_write"])
        / 1_000_000,
        4,
    )


def uses_kit(code: str) -> int:
    """How many times the code calls a `kit` helper. Comments don't count."""
    bare = re.sub(r"/\*.*?\*/|//[^\n]*", " ", code, flags=re.DOTALL)
    return len(re.findall(r"(?<![\w$.])kit\.\w+", bare))


def build_one(make_agent: AgentMaker, topic: dict[str, str], arm: str, repeat: int, retrial: Retrial | None = None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Build one animation. Returns its line for builds.jsonl, and the part (as JSON) if it was finished."""
    usage = Usage()
    agent = make_agent(arm == "kit", usage)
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
        "Cost per build, $ (median)": _median([line["cost"] for line in lines]),
        "Cost, $ (all)": f"{sum(line['cost'] for line in lines):.2f}",
        "Seconds to build (median)": _median([line["seconds"] for line in lines]),
        "Code characters (median, finished)": _median([line["code_chars"] for line in finished]),
        "Steps (median, finished)": _median([line["steps"] for line in finished]),
        "Finished builds that call `kit`": _share(sum(bool(line["kit_calls"]) for line in finished), len(finished)),
        "Finished builds that fail the trial run again": _share(sum(bool(line["retrial_problems"]) for line in retried), len(retried)) if retried else "-",
        "Steps that don't show what their notes name": _share(sum(line["unshown_steps"] for line in shown), sum(line["steps"] for line in shown)) if shown else "-",
    }


def report(folder: Path) -> str:
    """The report for a run's builds.jsonl, as markdown."""
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8")) if (folder / "meta.json").exists() else {}
    lines = [json.loads(row) for row in (folder / "builds.jsonl").read_text(encoding="utf-8").splitlines() if row.strip()]
    arms = [arm for arm in ARMS if any(line["arm"] == arm for line in lines)]
    out = [
        "# Animation guides: `kit` against `lumen` alone",
        "",
        f"Run `{folder.name}`: model {meta.get('model', '?')}, effort {meta.get('effort', '?')}, commit {meta.get('commit', '?')}. "
        f"{len(lines)} builds. `kit` is the guide that teaches the helpers; `raw` is the guide with `lumen` alone. "
        "With this few builds a difference is a lead to look into, not a proven effect.",
        "",
        "## By arm",
        "",
        "| | " + " | ".join(arms) + " |",
        "|---|" + "---|" * len(arms),
    ]
    rows = {arm: arm_numbers([line for line in lines if line["arm"] == arm]) for arm in arms}
    for name in rows[arms[0]] if arms else []:
        out.append(f"| {name} | " + " | ".join(rows[arm][name] for arm in arms) + " |")
    out += ["", "## By topic", "", "Finished, passed on the first hand-in, and median cost in dollars, for each arm.", "", "| Topic | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
    for topic in dict.fromkeys(line["topic"] for line in lines):
        cells = []
        for arm in arms:
            mine = [line for line in lines if line["topic"] == topic and line["arm"] == arm]
            cells.append(f"{sum(line['ok'] for line in mine)}/{len(mine)} done, {sum(line['first_try'] for line in mine)} first try, ${_median([line['cost'] for line in mine])}")
        out.append(f"| {topic} | " + " | ".join(cells) + " |")
    failures = [line for line in lines if not line["ok"] or line["retrial_problems"]]
    if failures:
        out += ["", "## What went wrong", ""]
        for line in failures:
            said = line["error"] or "; ".join(line["retrial_problems"])
            out.append(f"- {line['topic']} ({line['arm']}, repeat {line['repeat']}): {said[:300]}")
    return "\n".join(out) + "\n"


# Running


def default_maker() -> AgentMaker:
    from app.articles import get_articles
    from app.llm import ClaudeLLM
    from app.region import get_region

    llm, region, articles = ClaudeLLM(), get_region(), get_articles()
    return lambda kit, usage: Agent(llm, region, articles, usage, animation_kit=kit)


def default_retrial() -> Retrial:
    from evaluation.report import node_retrial

    return node_retrial()


def main(argv: list[str] | None = None, make_agent: AgentMaker | None = None, retrial: Retrial | None = None, runs_dir: Path = RUNS_DIR) -> int:
    parser = argparse.ArgumentParser(description="Compare the animation guide that teaches `kit` with the one that gives `lumen` alone. Spends API credit.")
    parser.add_argument("--topics", nargs="+", help="topic ids from animation_topics.json; every topic if not given")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=list(ARMS))
    parser.add_argument("--repeats", type=int, default=3, help="how many times each topic is built in each arm")
    parser.add_argument("--pilot", action="store_true", help=f"a small first run: {PILOT_TOPIC}, {PILOT_REPEATS} repeats, both arms")
    parser.add_argument("--allow-spend", action="store_true", help="needed: every build calls Claude")
    parser.add_argument("--no-node", action="store_true", help="don't run each finished animation through the trial again (free, about a second each)")
    parser.add_argument("--report", type=Path, metavar="FOLDER", help="write the report for a run that already happened, and spend nothing")
    args = parser.parse_args(argv)

    if args.report:
        (args.report / "report.md").write_text(report(args.report), encoding="utf-8")
        print(f"Written to {args.report / 'report.md'}")
        return 0

    topics = load_topics([PILOT_TOPIC] if args.pilot else args.topics)
    repeats = PILOT_REPEATS if args.pilot else args.repeats
    todo = jobs(topics, args.arms, repeats)
    if not args.allow_spend:
        print(f"{len(todo)} animations to build ({len(topics)} topics × {len(args.arms)} arms × {repeats} repeats), about ${ESTIMATE_PER_BUILD * len(todo):.0f} at ${ESTIMATE_PER_BUILD} each. Add --allow-spend to build them.")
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
        "arms": args.arms,
        "repeats": repeats,
    }
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    spent = 0.0
    with (folder / "builds.jsonl").open("a", encoding="utf-8") as builds:
        for number, (topic, arm, repeat) in enumerate(todo, start=1):
            print(f"[{number}/{len(todo)}] {topic['id']} ({arm}, repeat {repeat}) ...", flush=True)
            line, part = build_one(make_agent, topic, arm, repeat, retrial)
            builds.write(json.dumps(line) + "\n")
            builds.flush()
            if part is not None:
                (folder / f"{topic['id']}-{arm}-{repeat}.json").write_text(json.dumps(session_of(part, topic), indent=2) + "\n", encoding="utf-8")
            spent += line["cost"]
            outcome = "finished" if line["ok"] else line["error"][:120]
            print(f"    {outcome}; {line['hand_ins']} hand-ins, {line['seconds']:.0f} s, ${line['cost']:.2f} (${spent:.2f} so far)", flush=True)

    (folder / "report.md").write_text(report(folder), encoding="utf-8")
    print(f"\nWritten to {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
