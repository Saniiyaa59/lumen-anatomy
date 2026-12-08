"""Read the skill library and the log of what happened to it (app/skills.py). Free: it calls nothing.

Run from backend/ with the venv active:

    python -m scripts.skills                  # the skills on file
    python -m scripts.skills show flowThrough # one skill's code, and what it was tried on
    python -m scripts.skills log              # everything that happened, animation by animation
    python -m scripts.skills log --last 2     # the last two animations only
    python -m scripts.skills summary          # one line per animation: what it reused, added and cost

Nothing here is needed for skills to be saved, used or retired: that happens with no one's
say-so (a skill is retired by itself after SKILL_RETIRE_AFTER strikes). These are for
clearing up by hand while developing:

    python -m scripts.skills retire <name>    # stop offering one, keeping it on file
    python -m scripts.skills remove <name>    # take one off file
    python -m scripts.skills reset --yes      # empty the library and the log, keeping copies beside them

`--dir` reads another library than the one in the settings (SKILLS_DIR), such as one an evaluation run wrote.
"""

import argparse
import sys
import time
from pathlib import Path
from typing import Any

from app.skills import SkillLibrary, describe, get_library


def _list(library: SkillLibrary) -> int:
    skills = library.all()
    if not skills:
        print(f"No skills on file yet ({library.file}).")
        return 0
    print(f"{len(skills)} skill{'' if len(skills) == 1 else 's'} in {library.file}\n")
    for skill in skills:
        state = "" if skill.status == "active" else f"  [{skill.status}]"
        print(f"skills.{skill.name}{skill.inputs}{state}")
        print(f"    {skill.description}")
        print(
            f"    used in {skill.uses} animation{'' if skill.uses == 1 else 's'}, failed {skill.failures} time{'' if skill.failures == 1 else 's'}, "
            f"{skill.strikes} strike{'' if skill.strikes == 1 else 's'}; {len(skill.code):,} characters; written for \"{skill.made_for}\" on {skill.made_at[:10]}\n"
        )
    return 0


def _show(library: SkillLibrary, name: str) -> int:
    skill = library.get(name)
    if skill is None:
        print(f"There is no skill called {name}.")
        return 1
    print(f"skills.{skill.name}{skill.inputs}  [{skill.status}]\n{skill.description}\n")
    print(f"Written for \"{skill.made_for}\" on {skill.made_at}. Used in {skill.uses}, failed {skill.failures}, strikes {skill.strikes}.")
    print("Tried on:", *(f"\n  skills.{skill.name}({example})" for example in skill.examples))
    print(f"\n{skill.code}")
    return 0


def builds(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The log cut into animations: each begins at its `build_started`. What happened between two stands on its own: a change by hand, an animation stopping in a browser."""
    cut: list[list[dict[str, Any]]] = []
    for line in events:
        if line.get("event") == "build_started" or not cut or line.get("event") in ("retired", "removed", "browser_error"):
            cut.append([])
        cut[-1].append(line)
    return cut


def _log(library: SkillLibrary, last: int | None) -> int:
    events = library.events()
    if not events:
        print(f"Nothing has happened yet ({library.log_file}).")
        return 0
    animations = builds(events)
    for animation in animations[-last:] if last else animations:
        first = animation[0]
        print(f"\n{first['at'].replace('T', ' ')}")
        for line in animation:
            print("  " + describe(line))
    return 0


def _summary(library: SkillLibrary) -> int:
    finished = [line for line in library.events() if line.get("event") == "build_finished"]
    if not finished:
        print("No animation has been finished with skills on yet.")
        return 0
    print(f"{'#':>2}  {'on file':>7}  {'reused':>6}  {'added':>5}  {'hand-ins':>8}  {'tokens out':>10}  {'cost':>6}  {'code':>6}  animation")
    for number, line in enumerate(finished, start=1):
        outcome = line["title"] if line.get("ok") else f"GIVEN UP: {line['title']}"
        print(
            f"{number:>2}  {len(line.get('library_before') or []):>7}  {len(line.get('reused') or []):>6}  {len(line.get('saved') or []):>5}  {line.get('hand_ins', 0):>8}  "
            f"{line.get('output_tokens', 0):>10,}  {'$' + format(line.get('cost', 0), '.2f'):>6}  {line.get('code_chars', 0):>6,}  {outcome}"
        )
        if line.get("reused"):
            print(f"{'':>58}reused: {', '.join(line['reused'])}")
        if line.get("saved"):
            print(f"{'':>58}added:  {', '.join(line['saved'])}")
    print("\n\"on file\" is how many skills there were to call when the animation began; \"code\" is the characters of its own code, skills not counted.")
    return 0


def _change(library: SkillLibrary, action: str, name: str) -> int:
    try:
        if action == "remove":
            library.remove(name)
        else:
            library.change(name, status="retired")
    except KeyError:
        print(f"There is no skill called {name}.")
        return 1
    done = {"retire": "retired", "remove": "removed"}[action]
    library.record(done, skill=name)
    print(f"{done.capitalize()} {name}.")
    return 0


def _reset(library: SkillLibrary, yes: bool) -> int:
    if not yes:
        print("This empties the library and the log (copies are kept beside them). Say --yes to do it.")
        return 1
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for file in (library.file, library.log_file):
        if file.is_file():
            kept = file.with_name(f"{file.stem}-{stamp}{file.suffix}")
            file.replace(kept)
            print(f"Moved {file.name} to {kept.name}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read the skill library and its log. Free.")
    parser.add_argument("--dir", type=Path, default=None, help="another library's folder; the SKILLS_DIR setting if not given")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("list", help="the skills on file (the default)")
    commands.add_parser("show", help="one skill's code").add_argument("name")
    commands.add_parser("log", help="what happened, animation by animation").add_argument("--last", type=int, help="only the last N animations")
    commands.add_parser("summary", help="one line per animation: reused, added, cost")
    for action in ("retire", "remove"):
        commands.add_parser(action).add_argument("name")
    commands.add_parser("reset", help="empty the library and the log").add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)
    library = SkillLibrary(args.dir) if args.dir else get_library()
    if args.command in (None, "list"):
        return _list(library)
    if args.command == "show":
        return _show(library, args.name)
    if args.command == "log":
        return _log(library, args.last)
    if args.command == "summary":
        return _summary(library)
    if args.command == "reset":
        return _reset(library, args.yes)
    return _change(library, args.command, args.name)


if __name__ == "__main__":
    sys.exit(main())
