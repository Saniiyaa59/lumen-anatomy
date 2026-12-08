"""Have the agent write one code animation, from the command line, and show what it took.

THIS CALLS CLAUDE AND SPENDS MONEY: one part's worth, a fraction of a full session.
It needs ANTHROPIC_API_KEY in the repo's .env, and Node with `npm install` done in
frontend/ for the code's trial run. It does not need the server.

Run from backend/ with the venv active:

    python -m scripts.try_animation "Watch: blood through the left side of the heart" "Follow blood from the pulmonary veins to the aorta."

`--arm raw` gives the agent the guide without `kit` (app/animation_guide.py), whatever
ANIMATION_KIT says; `--arm kit` the guide with it. To compare the two over many
animations, use evaluation/animations.py.

`--arm skills` gives it `lumen` and the skills it has saved from earlier animations
(app/skills.py), which it may call and add to. Run it twice on related topics to see
the second reuse what the first saved; what the library held before and after is
printed, and `python -m scripts.skills log` shows every step.

There is no planning: the part is built as if a plan had asked for it. Every hand-in
is printed with what the checks and the trial run said, so it can be seen how many
tries the code took and why. The part is written to a JSON file as a session of one
part, which the app can play.
"""

import argparse
import json
import sys
import time
from pathlib import Path

from app.agent import Agent, AgentError, Brief, PlannedPart, sources_used
from app.articles import get_articles
from app.llm import ClaudeLLM, LLMError, Usage
from app.region import get_region
from app.session_schemas import Scope

# Dollars per million tokens, for a rough cost. Check the current prices before relying on it.
PRICES = {"input": 4.0, "output": 20.0, "cache_read": 0.20, "cache_write": 5.0}


def cost(usage: Usage) -> float:
    return (
        usage.input_tokens * PRICES["input"] + usage.output_tokens * PRICES["output"] + usage.cache_read_tokens * PRICES["cache_read"] + usage.cache_write_tokens * PRICES["cache_write"]
    ) / 1_000_000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Have the agent write one code animation. Spends API credit.")
    parser.add_argument("title", help="the part's title, as a plan would give it")
    parser.add_argument("intent", help="what the part should teach, as the plan's note to the builder")
    parser.add_argument("--request", help="what the student asked for; the title if not given")
    parser.add_argument("--arm", choices=["kit", "raw", "skills"], help="teach the agent `kit`, give it `lumen` alone, or `lumen` and its own saved skills; the settings if not given")
    parser.add_argument("--out", type=Path, default=Path("animation_trial.json"), help="where to write the session of one part")
    args = parser.parse_args(argv)

    usage = Usage()
    llm = ClaudeLLM()
    agent = Agent(llm, get_region(), get_articles(), usage, animation_kit=None if args.arm is None else args.arm == "kit", skills=None if args.arm is None else args.arm == "skills")
    before = [skill.name for skill in agent.skills.active()] if agent.skills else []
    request = args.request or args.title
    item = PlannedPart("p1-animation", args.title, "code_animation", args.intent)
    brief = Brief(request=request, scope=Scope(can_show=[args.title], words_only=[]), plan=[item])
    started = time.time()
    print(f"Model: {llm.model}, effort: {llm.effort}, guide: {'skills' if agent.skills else 'kit' if agent.animation_kit else 'raw'}")
    if agent.skills:
        print(f"Skills on file before: {', '.join(before) or 'none'}")
    print(f"Building [code_animation] {args.title} ...")

    part = None
    try:
        part = agent.build(brief, item)
    except AgentError as error:
        print("GIVEN UP ON:", *[f"\n  - {problem}" for problem in error.problems])
    except LLMError as error:
        print(f"Stopped: {error}")

    print("\nRequests to Claude, in order:")
    for timing in usage.timings:
        print(f"  {timing['claude_seconds']:6.1f} s  out {timing['output_tokens']:>6,} tok  {timing['did']}")
    print(
        f"\n{usage.calls} requests in {time.time() - started:.0f} s. "
        f"Tokens in: {usage.input_tokens:,} fresh, {usage.cache_read_tokens:,} read from cache, {usage.cache_write_tokens:,} written to cache. "
        f"Tokens out: {usage.output_tokens:,}. About ${cost(usage):.2f}."
    )
    if agent.skills:
        after = [skill.name for skill in agent.skills.active()]
        used = [skill.name for skill in part.skills] if part else []
        print(
            f"\nSkills on file before: {', '.join(before) or 'none'}\n"
            f"Reused from before:    {', '.join(name for name in used if name in before) or 'none'}\n"
            f"Added by this one:     {', '.join(name for name in after if name not in before) or 'none'}\n"
            f"Skills on file now:    {', '.join(after) or 'none'}\n"
            "Every hand-in, and what failed: python -m scripts.skills log --last 1"
        )
    if part is None:
        return 1

    print(f"\n{len(part.steps)} steps, {len(part.code):,} characters of code:")
    for index, step in enumerate(part.steps):
        print(f"  {index + 1}. {step.title} ({step.seconds:g} s)")
        for statement in step.statements:
            print(f"       [{statement.source.type}] {statement.text}")
    session = {
        "format": "lumen.session/0.1", "session_id": "animation-trial", "region": agent.region.id, "request": request,
        "scope": brief.scope.model_dump(),
        "plan": [{"part_id": item.part_id, "title": item.title, "kind": item.kind}],
        "parts": [part.model_dump(mode="json", by_alias=True)],
        "summary": {"solid": [], "shaky": [], "sources": [source.model_dump(mode="json") for source in sources_used([part])]},
    }  # fmt: skip
    args.out.write_text(json.dumps(session, indent=2) + "\n", encoding="utf-8")
    print(f"\nWritten to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
