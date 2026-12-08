"""The skill library: functions the agent wrote for one animation and kept for the next.

This is the part of Voyager (Wang et al., 2023) that Lumen lacked. There, an agent in
Minecraft writes code for a task, and code that worked is saved under a description and
offered again when a later task resembles it, so later code calls it instead of being
written afresh. Here the task is a code animation, `lumen` is what the agent is given to
build with (frontend/src/session/animation.ts), and a skill is one move with inputs:
blood flowing through whichever structures it is handed, a chamber squeezing.

A skill is JavaScript, one function expression, which sees `lumen`, `THREE` and the
other skills as `skills`. The agent hands new ones in with the animation that uses them
(`new_skills` of submit_code_animation). One is kept only if

  - it breaks no rule that can be read off it (`check_new_skill`): a name of its own,
    no structure written inside it, no caption of its own, none of the forbidden names;
  - the animation that calls it ran through its trial (app/trial.py);
  - it ran again, alone, on each of the other inputs the agent gave as `examples`.

Nobody approves a skill: one that passes all three is saved and offered to the next
animation at once. What protects the library is those checks, and what happens when a
saved skill fails afterwards. Nobody retires one either:

  - a skill that throws is a *failure*, counted every time, whoever's fault it was;
  - a failure is a *strike* only when there is evidence the fault is the skill's: it
    threw in a student's browser, after passing its trial, or it threw in a trial and
    the animation was then finished without it, or given up on with it still throwing.
    A throw the agent cured by calling the skill differently is no strike: that was a
    wrong input;
  - at SKILL_RETIRE_AFTER strikes (two) the skill is retired: kept on file, no longer
    offered or callable. An animation that already carries its code still plays.

The agent module does the trying; this module holds what is kept and writes down what
happened.

Two files, in the `skills_dir` setting (data/skills, not committed):

  - `library.json`: the skills, with how often each was used and how often it failed.
  - `log.jsonl`: one line per event, oldest first: an animation begun (and the skills
    there were then), a skill's code read, each hand-in with the skills its code called
    and what was wrong, a skill failing, kept or dropped, and the animation finished
    (what it reused, what it added, what it cost). `python -m scripts.skills log` reads
    it back.

`kit` (frontend/src/session/kit.ts) is the same idea written by hand. With skills on,
the agent is not told about `kit`, so what it builds can be compared with it.
"""

import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Iterable, Literal

from app.config import REPO_ROOT, settings
from app.region import Region
from app.trial import forbidden_names

log = logging.getLogger("uvicorn.error")

MAX_SKILL_CHARS = 6000
MAX_NEW_SKILLS = 3  # in one hand-in
MIN_EXAMPLES = 2  # other inputs a new skill is run on before it is kept
MAX_EXAMPLES = 3
MAX_EXAMPLE_CHARS = 400
# The agent's first skill ever had a description of 397 characters, and the limit then was 300 and nowhere stated:
# the whole hand-in was written again for it (2026-12-07, about $0.30). The guide and the tool now give the number.
MAX_DESCRIPTION_CHARS = 500
MAX_INPUTS_CHARS = 200
# A skill's name: what the code calls it by, `skills.<name>`.
_NAME = re.compile(r"[a-z][A-Za-z0-9]{2,39}")
_CALL = re.compile(r"(?<![\w$.])skills\.([A-Za-z_$][\w$]*)")
_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_STRING = re.compile(r"""(["'`])((?:\\.|(?!\1).)*)\1""", re.DOTALL)
_OWN_NOTE = re.compile(r"""lumen\s*\.\s*note\s*\(\s*["'`]""")
_FUNCTION = re.compile(r"\s*(async\s+)?(function\b|\(|[A-Za-z_$][\w$]*\s*=>)")
# Names that would hide what every animation is given, or a property every object has.
_TAKEN = {"lumen", "skills", "kit", "constructor", "prototype", "toString", "valueOf", "hasOwnProperty"}

Status = Literal["active", "retired"]


@dataclass
class Skill:
    name: str
    description: str  # one or two sentences: what it does, what its inputs are, what it returns
    inputs: str  # its argument list as the agent wrote it, e.g. "(stops, { color, count = 240 })"
    code: str  # one JavaScript function expression
    examples: list[str] = field(default_factory=list)  # argument lists it was run on before it was kept
    made_for: str = ""  # the title of the animation it was written for
    made_at: str = ""
    status: Status = "active"  # retired: kept on file, no longer offered or callable
    uses: int = 0  # accepted animations whose code called it, the one it came from included
    # Hand-ins sent back because it threw. That counts a fault of its own and a wrong input handed to it alike:
    # the trial's report cannot tell them apart, so a high count means "hard to use right", not always "broken".
    failures: int = 0
    # The failures there is evidence the skill is to blame for (SkillLibrary.strike). Enough of them retire it.
    strikes: int = 0

    def signature(self) -> str:
        return f"skills.{self.name}{self.inputs}"


def called(code: str) -> list[str]:
    """The skills a piece of code calls by name, in the order met, once each. Comments don't count."""
    return list(dict.fromkeys(_CALL.findall(_COMMENTS.sub(" ", code))))


def needed(code: str, sources: dict[str, str]) -> tuple[list[str], list[str]]:
    """Every skill some code needs to run: those it calls, and those they call. Returns (found, not among `sources`)."""
    found: list[str] = []
    unknown: list[str] = []
    waiting = called(code)
    while waiting:
        name = waiting.pop(0)
        if name in found or name in unknown:
            continue
        if name not in sources:
            unknown.append(name)
            continue
        found.append(name)
        waiting += called(sources[name])
    return found, unknown


def written_inside(code: str, region: Region) -> list[str]:
    """The structures, groups and centre-line pieces a skill's code names in a string of its own. Comments don't count."""
    known = {*region.structures, *region.groups, *region.pieces}
    strings = (match.group(2) for match in _STRING.finditer(_COMMENTS.sub(" ", code)))
    return list(dict.fromkeys(text for text in strings if text in known))


def check_new_skill(raw: Any, path: str, region: Region, taken: Iterable[str]) -> tuple[Skill | None, list[str]]:
    """Read one skill the agent handed in. Returns it, and what is wrong with it; with problems there is no skill.

    `taken` is the names already in use: the library's, and those earlier in the same hand-in.
    """
    if not isinstance(raw, dict):
        return None, [f"{path}: must be an object with name, description, inputs, code and examples"]
    name, description, inputs, code = (str(raw.get(key) or "").strip() for key in ("name", "description", "inputs", "code"))
    examples = [str(example).strip() for example in raw.get("examples") or [] if str(example).strip()] if isinstance(raw.get("examples"), list) else []
    problems: list[str] = []
    if not _NAME.fullmatch(name) or name in _TAKEN:
        problems.append(f"{path}.name: must be a camelCase name of 3 to 40 letters and digits that says what the skill does, such as flowThrough")
    elif name in set(taken):
        problems.append(f"{path}.name: there is already a skill called {name}. Call that one if it does the job; otherwise give this one a name of its own.")
    if not description or len(description) > MAX_DESCRIPTION_CHARS:
        problems.append(f"{path}.description: one or two sentences, at most {MAX_DESCRIPTION_CHARS} characters: what it does, what its inputs are and what it returns")
    if not inputs.startswith("(") or not inputs.endswith(")") or len(inputs) > MAX_INPUTS_CHARS:
        problems.append(f'{path}.inputs: the argument list as it is called, in brackets, such as "(stops, {{ color, count = 240 }})", at most {MAX_INPUTS_CHARS} characters')
    if not code or len(code) > MAX_SKILL_CHARS:
        problems.append(f"{path}.code: must not be empty, and at most {MAX_SKILL_CHARS:,} characters ({len(code):,} here). A skill is one move; split a longer one.")
    elif not _FUNCTION.match(_COMMENTS.sub(" ", code)):
        problems.append(f"{path}.code: must be one function expression and nothing else, such as `function (stops, options = {{}}) {{ ... }}`")
    else:
        bad = forbidden_names(code)
        if bad:
            problems.append(f"{path}.code: uses {', '.join(bad)}, which a skill may not. Only `lumen`, `THREE`, `skills` and plain JavaScript are there.")
        inside = written_inside(code, region)
        if inside:
            problems.append(
                f"{path}.code: names {', '.join(inside)} inside it. A skill takes its structures as inputs, so that it works on others too: "
                "pass them in from the animation's code."
            )
        if _OWN_NOTE.search(_COMMENTS.sub(" ", code)):
            problems.append(f"{path}.code: writes a caption of its own with lumen.note. A skill holds no words: take captions as inputs, or leave them to the animation's code.")
    if not MIN_EXAMPLES <= len(examples) <= MAX_EXAMPLES or len(set(examples)) != len(examples):
        problems.append(
            f"{path}.examples: give {MIN_EXAMPLES} to {MAX_EXAMPLES} different argument lists as JavaScript, on structures other than this animation's, "
            'such as `["right_atrium", "right_ventricle"], { color: lumen.colors.oxygenPoor }`. Each is run before the skill is kept.'
        )
    for index, example in enumerate(examples):
        if len(example) > MAX_EXAMPLE_CHARS or forbidden_names(example):
            problems.append(f"{path}.examples[{index}]: an argument list of at most {MAX_EXAMPLE_CHARS} characters, made of ids, numbers, `lumen` and `THREE` only")
    if problems:
        return None, problems
    return Skill(name=name, description=description, inputs=inputs, code=code, examples=examples), []


def example_code(skill: Skill, example: str) -> str:
    """An animation of one step that does nothing but call a skill on one of its examples, for the trial to run."""
    return (
        f"const made = skills.{skill.name}({example});\n"
        "return made && (typeof made.enter === 'function' || typeof made.update === 'function') ? made : () => {};\n"
    )


def listing(skills: list[Skill]) -> str:
    """The end of the animation guide: the skills there are now, as the agent is shown them."""
    if not skills:
        return "## The skills you have now\n\nNone yet: this is the first animation written with skills. Write what it needs with `lumen`, and save as skills the moves a later animation could call."
    lines = [f"- `{skill.signature()}`: {skill.description} (used in {skill.uses} animation{'' if skill.uses == 1 else 's'})" for skill in skills]
    return "## The skills you have now\n\nCall these where they fit, before writing the same thing again. `read_skill` shows one's code.\n\n" + "\n".join(lines)


class SkillLibrary:
    """The skills on file, and the log of what happened to them. Safe to use from several builders at once."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.file = self.directory / "library.json"
        self.log_file = self.directory / "log.jsonl"
        self._lock = threading.RLock()

    # The skills

    def all(self) -> list[Skill]:
        """Every skill on file, oldest first. Read from the file each time, so a change made from the command line is seen at once."""
        with self._lock:
            if not self.file.is_file():
                return []
            return [Skill(**entry) for entry in json.loads(self.file.read_text(encoding="utf-8"))["skills"]]

    def active(self) -> list[Skill]:
        return [skill for skill in self.all() if skill.status == "active"]

    def get(self, name: str) -> Skill | None:
        return next((skill for skill in self.all() if skill.name == name), None)

    def _write(self, skills: list[Skill]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"about": "Skills the agent wrote and kept for later animations (backend/app/skills.py).", "skills": [asdict(skill) for skill in skills]}, indent=2)
        # Written beside the file and moved over it, so a reader never finds half a library.
        beside = self.file.with_suffix(".json.tmp")
        beside.write_text(text + "\n", encoding="utf-8", newline="\n")
        beside.replace(self.file)

    def add(self, skill: Skill) -> None:
        with self._lock:
            skills = self.all()
            if any(kept.name == skill.name for kept in skills):
                raise ValueError(f"There is already a skill called {skill.name}")
            self._write([*skills, skill])

    def change(self, name: str, **fields: Any) -> Skill:
        """Set fields of one skill. Raises KeyError if there is none by that name."""
        with self._lock:
            skills = self.all()
            for skill in skills:
                if skill.name == name:
                    for key, value in fields.items():
                        setattr(skill, key, value)
                    self._write(skills)
                    return skill
        raise KeyError(name)

    def count(self, names: Iterable[str], what: Literal["uses", "failures"]) -> None:
        """Add one to a count of each skill named that is on file."""
        wanted = set(names)
        if not wanted:
            return
        with self._lock:
            skills = self.all()
            for skill in skills:
                if skill.name in wanted:
                    setattr(skill, what, getattr(skill, what) + 1)
            self._write(skills)

    def strike(self, name: str, why: str, part: str | None = None, retire_after: int | None = None) -> Skill | None:
        """Hold one failure against a skill that is to blame for it, and retire the skill if that makes enough.

        Returns the skill as it is now, or None if there is no active one by that name.
        `retire_after` is the SKILL_RETIRE_AFTER setting unless given; 0 never retires.
        """
        limit = settings.skill_retire_after if retire_after is None else retire_after
        with self._lock:
            skills = self.all()
            skill = next((kept for kept in skills if kept.name == name and kept.status == "active"), None)
            if skill is None:
                return None
            skill.strikes += 1
            retired = 0 < limit <= skill.strikes
            if retired:
                skill.status = "retired"
            self._write(skills)
            self.record("skill_strike", part=part, skill=name, strikes=skill.strikes, retire_after=limit, why=why)
            if retired:
                self.record("skill_retired", part=part, skill=name, strikes=skill.strikes, why=why)
            return skill

    def remove(self, name: str) -> None:
        with self._lock:
            skills = self.all()
            if not any(skill.name == name for skill in skills):
                raise KeyError(name)
            self._write([skill for skill in skills if skill.name != name])

    # The log

    def record(self, event: str, **fields: Any) -> None:
        """Write one line of the log, and say it in the terminal."""
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **fields}
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with open(self.log_file, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(line) + "\n")
        log.info("skills | %s", describe(line))

    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.log_file.is_file():
                return []
            return [json.loads(line) for line in self.log_file.read_text(encoding="utf-8").splitlines() if line.strip()]


# Dollars per million tokens, Claude Opus 5.5 (December 2026), as in evaluation/animations.py.
PRICES = {"input": 4.00, "output": 20.00, "cache_read": 0.20}


def rough_cost(timings: list[dict[str, Any]]) -> float:
    """About what the requests of one piece of work cost, from their timings (Agent._timed).

    A timing has the tokens in, and the share of them read from the cache; what was
    written to the cache is priced as fresh input, which is a little low.
    """
    spent = 0.0
    for timing in timings:
        cached = timing.get("input_tokens", 0) * timing.get("cached_share", 0.0)
        spent += timing.get("output_tokens", 0) * PRICES["output"] + cached * PRICES["cache_read"] + (timing.get("input_tokens", 0) - cached) * PRICES["input"]
    return round(spent / 1_000_000, 4)


def _names(names: Any) -> str:
    return ", ".join(names) if names else "none"


def describe(line: dict[str, Any]) -> str:
    """One event of the log as a sentence, for the terminal and for `python -m scripts.skills log`."""
    event = line.get("event")
    if event == "build_started":
        return f'began "{line.get("title")}". Skills on file: {_names(line.get("library"))}'
    if event == "skill_read":
        return f'read the code of {line.get("skill")}'
    if event == "hand_in":
        outcome = "accepted" if line.get("accepted") else "sent back"
        said = f'hand-in {line.get("number")} {outcome}. Called: {_names(line.get("called"))}. New: {_names(line.get("new"))}'
        return said + "".join(f"\n      - {problem}" for problem in line.get("problems") or [])
    if event == "skill_failed":
        return f'{line.get("skill")} FAILED {line.get("where")}: {line.get("error")}'
    if event == "skill_saved":
        return f'SAVED {line.get("skill")}{line.get("inputs", "")}: {line.get("description")}'
    if event == "skill_dropped":
        return f'DROPPED {line.get("skill")}, not saved: {line.get("why")}'
    if event == "build_finished":
        if not line.get("ok"):
            return f'gave up on "{line.get("title")}" after {line.get("hand_ins")} hand-ins: {line.get("error")}'
        return (
            f'finished "{line.get("title")}" in {line.get("hand_ins")} hand-in{"" if line.get("hand_ins") == 1 else "s"}, {line.get("seconds")} s, '
            f'{line.get("output_tokens", 0):,} tokens out, about ${line.get("cost", 0):.2f}, {line.get("code_chars", 0):,} characters of code. '
            f'REUSED: {_names(line.get("reused"))}. ADDED: {_names(line.get("saved"))}. Skills on file now: {_names(line.get("library_after"))}'
        )
    if event == "skill_strike":
        limit = line.get("retire_after") or 0
        return f'strike {line.get("strikes")}{f" of {limit}" if limit else ""} against {line.get("skill")}: {line.get("why")}'
    if event == "skill_retired":
        return f'RETIRED {line.get("skill")} after {line.get("strikes")} strikes: no longer offered or callable'
    if event == "browser_error":
        blamed = f'Thrown inside {line.get("blamed")}.' if line.get("blamed") else "No saved skill is named in it, so none is blamed."
        return f'"{line.get("title")}" stopped in a student\'s browser: {line.get("error")}\n      {blamed}'
    if event == "critic":
        said = f'the critic read "{line.get("title")}" (hand-in {line.get("hand_in")}): {str(line.get("outcome")).upper()}. {line.get("summary") or ""}'
        said += "".join(f'\n      - step {problem.get("step")}: {problem.get("problem")}' for problem in line.get("problems") or [])
        return said + "".join(f"\n      - dropped, not in the record: {unfounded}" for unfounded in line.get("unfounded") or [])
    if event in ("retired", "removed"):
        return f'{event} {line.get("skill")} by hand'
    return json.dumps(line)


@cache
def get_library() -> SkillLibrary:
    """The library in the settings. A relative SKILLS_DIR is from the repo root, wherever the backend was started."""
    return SkillLibrary(REPO_ROOT / settings.skills_dir)
