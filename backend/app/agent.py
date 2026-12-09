"""The session agent: Claude building a study session, held to what can be checked.

Claude decides what to teach, which structures to use, what to look up and how
to put it. Plain code decides whether the result is allowed:

  - every distance and branch comes from a lookup tool, never from memory;
  - every part must fit the session format and refer only to real things;
  - every statement says where it comes from: a word-for-word quote from an
    atlas article, a fact read from the student's notes, a measurement, or the
    tutor's own knowledge. The first three are checked here. The last can't be,
    so the student sees it marked as unchecked, and it may not give a length;
  - what a part is about must be visible in the view it opens with;
  - an animation's code is run through every step before the student gets it
    (app/trial.py), and again by the agent if the student's browser reports
    that it stopped.

When a part fails a check, Claude is told exactly which field and why, and
tries again. After a few failures the part is given up on.
"""

import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Sequence

from pydantic import BaseModel, TypeAdapter, ValidationError

from app import measure, notes
from app.agent_tools import (
    ANSWER_STUDENT_TOOL, ASK_STUDENT_TOOL, DECIDE_TOOL, LOOKUP_TOOLS, MAX_ASK_OPTIONS, MUST_SEE, READ_SKILL_TOOL, SUBMIT_ANIMATION_WITH_SKILLS_TOOL,
    SUBMIT_PART_TOOLS, SUBMIT_PLAN_TOOL, SUBMIT_SUMMARY_TOOL, run_lookup,
)  # fmt: skip
from app.animation_guide import MAX_AGENT_CODE_CHARS
from app.animation_guide import guide as animation_guide
from app.articles import Articles
from app.config import settings
from app.critic import Critic
from app.llm import LLM, ClaudeLLM, LLMError, Usage
from app.progress import Progress, describe_lookup
from app.region import Region
from app.session_check import check_part
from app.session_schemas import ChoiceAnswer, ClickAnswer, ClickCase, CodeAnimation, DamageSlider, Demonstration, MultipleChoice, Part, PartKind, Pulse, Scope, SessionLength, SessionMode, Source, Statement, StudentAnswer
from app.skills import MAX_NEW_SKILLS, Skill, SkillLibrary, called, check_new_skill, example_code, get_library, listing, needed, rough_cost
from app.trial import Trial, forbidden_names, try_animation

# Shown in the terminal the backend runs in, next to uvicorn's own lines.
log = logging.getLogger("uvicorn.error")

MAX_TURNS = 24  # requests to Claude for one piece of work, lookups included
MAX_HAND_INS = 4  # times one part may be handed in before it is given up on
MAX_NOTE_FACTS = 40
MAX_QUESTIONS = 2  # questions the tutor may ask before it must plan
EXTRA_PREFIX = "extra"  # starts the id of a part the agent added after a wrong answer
MIN_QUOTE_CHARS = 20
# A part that shows something carries the notes the student revises from: fewer statements than this is a caption, not notes.
MIN_TEACHING_STATEMENTS = 3
MAX_TEACHING_STATEMENTS = 6
MAX_ANIMATIONS = 1  # code animations in one plan: each takes far longer to build than any other part
# An answer to a question before planning that only says "something else": "Other", "Other (please say)", "None of these".
_OTHER = re.compile(r"(others?|something else|none of (these|the above))(\s*[(:,.…-].*)?", re.IGNORECASE)
MAX_NOTEBOOK = 30  # checked quotes kept per session for later work to reuse, newest kept
EXAMPLE_SECONDS = 3.0  # how long a new skill is run on each of its examples before it is kept
# A skill named in what a trial reported: the runner starts an error thrown inside one with its name.
_SKILL_ERROR = re.compile(r"skills\.([A-Za-z_$][\w$]*):")

# How many parts a plan may have, by the session's mode and length: (fewest, most).
PLAN_SIZES: dict[tuple[str, str], tuple[int, int]] = {
    ("teach", "short"): (2, 3),
    ("teach", "standard"): (2, 5),
    ("teach", "long"): (5, 7),
    ("quiz", "short"): (4, 5),
    ("quiz", "standard"): (6, 8),
    ("quiz", "long"): (10, 12),
    ("exam", "short"): (3, 4),
    ("exam", "standard"): (5, 6),
    ("exam", "long"): (8, 10),
}
MAX_PLAN = max(most for _, most in PLAN_SIZES.values())

# A line of the planning task on which kinds of part to choose, by mode.
KIND_ADVICE: dict[str, str] = {
    "teach": "",
    "quiz": "Make nearly all of them multiple_choice or click_case questions, on different points. ",
    "exam": "Make them all multiple_choice or click_case questions, mostly built on a short patient story. ",
}

# What each mode means, for every task of the session (see Agent._background).
MODE_NOTES: dict[str, str] = {
    "teach": "",
    "quiz": (
        "This is a quiz session: the student wants to be tested, not taught. Nearly every part is a multiple_choice or click_case question; "
        "at most one short demonstration, and only where a question needs something shown first. Each question tests a different point, "
        "easier ones first. Keep statements to one per part, and feedback short."
    ),
    "exam": (
        "This is exam practice: harder questions in the style of a written or practical exam, with no teaching parts. "
        "Prefer clinical vignettes and questions that need two steps of reasoning (where is the lesion, so what else is affected), "
        "with wrong answers a well-prepared student could still pick. Feedback explains the reasoning fully."
    ),
}
CLICK_TOLERANCE = 0.002  # metres past the end of an answer region that still count
# A length as a student would read it: "46 mm", "4.5 cm", "12 millimetres".
_LENGTH = re.compile(r"\d\s*(mm|cm|millimet|centimet)", re.IGNORECASE)


PART_ADAPTER: TypeAdapter[Part] = TypeAdapter(Part)

SYSTEM = """You are the tutor inside Lumen, a study tool built on a 3D anatomy model. A student says what they need to be ready for. You build a short study session that plays on the model of the {region_name}, one part at a time.

# The six kinds of part

- demonstration: the camera frames some structures, hides what is in the way and tints the ones being discussed, beside a line or two of explanation.
- pulse: a pulse runs along a vessel from one place to another, or spreads into every branch beyond a place, to show a course and its branching.
- damage_slider: the student drags a blockage along one piece of a vessel; everything beyond it greys out. Text can change as the blockage enters different zones.
- click_case: a short story about an invented patient, then "click where the problem is". The student answers by clicking the model and is graded by the exact place.
- multiple_choice: a question, optionally after a short patient story, with two to five answers to pick from. To have the student name something, highlight it and ask what it is. Without a highlight it quizzes what the model can't show, such as which wall an artery feeds or where the artery to a node comes from.
- code_animation: an animation you program in JavaScript, which the student walks through step by step, each step with its own reading. Blood drawn as moving dots, a chamber squeezing, the camera following along. It is for a process that passes through several structures in order, such as blood through the chambers and valves of one side of the heart, which no other kind can show. It takes much longer to build than the others, so plan at most one in a session, and only where movement is the point: a pulse already shows the course of a single vessel. You are told how to write one when you build it.

The student's request decides what a session covers; the model only decides how it can be shown. Where the topic allows, build around reasoning rather than naming: what follows if this is blocked here, and where must the problem be given these findings.

# The model

Structures are listed below as `id | name | kind | inside`. A group has no shape; it only gathers structures. A tube is a vessel with a centre line made of pieces named `<structure id>.<n>`; piece `.0` is the trunk and the others are branches. A place on a vessel is a piece and a distance along it in metres.

{structure_list}

What this model cannot show: which part of an organ's wall a vessel supplies (there are no territories), and anything not in the list above. Nothing on it moves by itself: movement is there only where a code_animation draws it, and what one draws inside a chamber is a sketch, not something measured. Some branches are drawn but have no name of their own; `branches_of` marks them as unnamed. Say so plainly when a request depends on something the model lacks.

# Rules that are checked

1. Never state a distance, the order of branches, or what lies beyond a point from memory. Ask the tools. All distances are metres.
2. Every statement the student reads says where it comes from:
   - notes: when the student gave notes, either the number of a fact listed from them, or a page and a quote copied word for word from that page. Look in the notes before the atlas: search_notes finds what the listed facts left out, and read_notes_page gives a whole page. Prefer the notes. If the notes and the atlas disagree, follow the notes and say that they differ.
   - atlas: the article's key and a quote copied word for word from it that says what your statement says. Search, then read the article, then quote.
   - model: only for what you measured with the tools, such as a length or where a branch leaves.
   - tutor: what you know of anatomy and physiology yourself. The atlas is short and uneven, and a session held to its sentences alone is too thin to revise from. So teach what the student needs: what a structure does, why it matters, how the parts work together, what goes wrong and what follows. Where the notes or the atlas say it, quote them, because a quote is checked and the student is told so. Where they don't, say it from your own knowledge with this source. The student sees such a statement marked as not checked, so give only what a standard textbook would agree with, and say so when something varies between people. It may not give a length or a distance: measure those (rule 1).
   A statement with a notes or atlas source says only what that source says. Don't add to it a fact from somewhere else: give a further fact its own statement and source. Leave out remarks about the session itself, such as what a later part covers.
3. The student must be able to see what a part is about when it opens. The code sees to this: leave `view.side` out, put in `view.look_at` what the camera should frame, and the code picks the side and adds what is in front to `hide`. It never hides the part's subject, and hides what you frame only when it must. Don't mention the side in what you write unless you chose it with `find_view`. Give a side yourself only to insist on it; if too little shows from there, the code picks another.
4. A click case needs exactly one right place. Give findings that only that place explains, and check with `beyond` that they match what the model shows. Add near misses for the wrong clicks a student is likely to make, each with its own short explanation. A near miss may not overlap the answer.
5. A multiple-choice question has exactly one right answer, and neither the question nor the story may contain its words. The wrong answers are things a student could believe: the same kind of thing as the right one (all arteries, say), never silly. Each option is a different answer: none repeats another's words with something added. Each answer's feedback says why it is right or wrong and has a source like any statement. The right answer's feedback may be shown after the student has picked wrong ones, so it does not begin with "Right" or "Correct": it just says why that answer is the one.

# Writing

Write notes a student could revise from without opening a textbook. Keep the sentences short and plain, one idea each, but make what they say specific. A high-level line such as "The left coronary artery supplies the left side of the heart" is not enough: say where it arises, what it runs between, how it divides, what each branch supplies, and what is lost when it is blocked.

A part that shows something (demonstration, pulse, damage_slider) has {min_statements} to {max_statements} statements, each one to three sentences. Between them, cover whichever of these apply to what is on screen:
- where it starts, the course it takes and what it lies next to;
- its branches or parts, by name, and what each one supplies or drains;
- what it does and how: the mechanism, not just the name of the function;
- how it commonly differs from one person to the next;
- what goes wrong, which findings follow, and why they follow.
Give a structure its anatomical name, with the name or abbreviation a student will meet in clinic in brackets the first time: "anterior interventricular artery (LAD)". Don't pad: every statement adds a fact, and none repeats another.

A code_animation's notes are in its steps: each step has one to four statements, written the same way, about the stage that step shows.

Feedback on a case or a question gives the reasoning, not only the verdict: why this place or this answer fits the findings, and why the likely wrong ones don't.

A patient story is three sentences at most and uses findings, not the name of the answer. Titles are a few words.

The tools and the hand-in fields work in metres. The student does not: in anything they read, give a length in millimetres, rounded to a whole number ("about 46 mm"), and never show a piece id such as `left_coronary_artery.0`. Use a measurement only where it helps; most statements need none.

In the plan, `can_show` and `words_only` are for the student too: at most four short sentences each, with no measurements and no ids.

You finish each piece of work by calling the hand-in tool you are given. If it is not accepted, it says which field is wrong and why: fix that and hand it in again."""


class AgentError(Exception):
    """The agent could not produce something usable."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class _Rejected(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class NoteFact:
    """Something the student's notes say, with the page it is on. Read by Claude; the page and quote come from the API."""

    number: int
    text: str
    file: str
    page: int
    quote: str


@dataclass
class Turn:
    """One line of what the tutor and the student said to each other, before the plan or during the session."""

    who: Literal["tutor", "student"]
    text: str


@dataclass
class Question:
    """What the agent wants to ask the student before it can plan."""

    text: str
    options: list[str]


@dataclass
class StepAsked:
    """The step of a code animation the student asked about: where it is in the animation, and what they read beside it."""

    number: int  # counted from 1
    of: int
    title: str
    notes: list[str]


@dataclass
class ChatAnswer:
    """The agent's answer to something the student said mid-session."""

    statements: list[Statement]
    point_to: list[str]  # structures to select on the model
    new_plan: list["PlannedPart"] | None  # replaces the parts not yet given, when the agent changes direction


@dataclass
class Checked:
    """A quote the code has confirmed is in its source word for word, kept so later work can reuse it without looking it up again."""

    source: Literal["atlas", "notes"]
    quote: str
    article: str | None = None  # atlas
    page: int | None = None  # notes
    said: str = ""  # the statement it backed, or what the planner meant it for

    def same_as(self, other: "Checked") -> bool:
        return (self.source, self.article, self.page, _squash(self.quote)) == (other.source, other.article, other.page, _squash(other.quote))

    def as_evidence(self) -> str:
        """How the agent is shown it: ready to copy into a statement's source."""
        where = f'atlas, article "{self.article}"' if self.source == "atlas" else f"notes, page {self.page}"
        backed = f" (used for: {self.said})" if self.said else ""
        return f'- {where}: "{self.quote}"{backed}'

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Checked":
        return cls(**data)


@dataclass
class PlannedPart:
    part_id: str
    title: str
    kind: PartKind
    intent: str  # the agent's own note of what the part should teach
    evidence: list[Checked] = field(default_factory=list)  # quotes the planner read and checked for this part

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "PlannedPart":
        return cls(**{**data, "evidence": [Checked.from_json(e) for e in data.get("evidence", [])]})


@dataclass
class Brief:
    """What every stage of one session needs to know."""

    request: str
    facts: list[NoteFact] = field(default_factory=list)
    notes_file: str | None = None  # the notes' file name, when the student gave notes
    pages: list[str] = field(default_factory=list)  # the text of each page of the notes, for search_notes; empty if it couldn't be read
    conversation: list[Turn] = field(default_factory=list)  # what the tutor and student said, oldest first
    scope: Scope | None = None
    plan: list[PlannedPart] = field(default_factory=list)
    built: list[Part] = field(default_factory=list)  # parts already handed to the student, in order
    history: str = ""  # what earlier sessions showed about this student (app/learners.py), taken when the session started
    notebook: list[Checked] = field(default_factory=list)  # quotes accepted in work handed in this session, oldest first, for later work to reuse
    mode: SessionMode = "teach"  # how the session is run, chosen by the student (MODE_NOTES)
    length: SessionLength = "standard"  # how many parts it has (PLAN_SIZES)
    selected: list[str] = field(default_factory=list)  # structure ids the student had selected on the model when they made the request

    def plan_size(self) -> tuple[int, int]:
        return PLAN_SIZES[(self.mode, self.length)]

def _squash(text: str) -> str:
    """Text with case and spacing ironed out, for comparing a quote with its article."""
    return re.sub(r"\s+", " ", text).strip().lower()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:32] or "part"


def _read_parts(parts: Any, make_id: Callable[[int, str], str], most: int = 5) -> tuple[list["PlannedPart"], list[str]]:
    """Planned parts from what the agent handed in, with the problems found. `make_id` gives each its part id."""
    if not isinstance(parts, list) or not 1 <= len(parts) <= most:
        return [], [f"parts: plan between one and {most} parts"]
    animations = sum(1 for item in parts if isinstance(item, dict) and item.get("kind") == "code_animation")
    if animations > MAX_ANIMATIONS:
        return [], [f"parts: there are {animations} code animations; plan at most {MAX_ANIMATIONS}, since each takes long to build. Show the others with a pulse or a demonstration."]
    planned: list[PlannedPart] = []
    problems: list[str] = []
    for index, item in enumerate(parts):
        kind = item.get("kind") if isinstance(item, dict) else None
        title = str(item.get("title", "")).strip() if isinstance(item, dict) else ""
        if kind not in SUBMIT_PART_TOOLS:
            problems.append(f"parts[{index}].kind: must be one of {', '.join(SUBMIT_PART_TOOLS)}")
        elif not title:
            problems.append(f"parts[{index}].title: must not be empty")
        else:
            planned.append(PlannedPart(make_id(index, title), title, kind, str(item.get("intent", "")).strip()))
    return planned, problems


# A lookup of the agent's own, offered for one task beside the usual ones: its tool, and what answers a call (ValueError to refuse).
OwnLookups = dict[str, tuple[dict[str, Any], Callable[[dict], str]]]


@dataclass
class _SkillBuild:
    """One animation being built with skills on: what there was to call when it began, and what has happened since."""

    title: str
    before: list[str]  # the skills on file when it began
    started: float
    hand_ins: int = 0
    sent_back_for_examples: bool = False  # a new skill gets one chance to be fixed after failing an example
    keep: list[Skill] = field(default_factory=list)  # the new skills of the hand-in being checked that may be saved if it is accepted
    saved: list[str] = field(default_factory=list)
    # The skills on file that threw in this build's trials, and whether the last hand-in was one of those times:
    # what decides, when the build ends, whether a throw is held against the skill (SkillLibrary.strike).
    threw: set[str] = field(default_factory=set)
    threw_last: set[str] = field(default_factory=set)


@dataclass
class _Critique:
    """One animation being built with the critic on: how often it was handed in and sent back on the critic's word, and how that ended."""

    hand_ins: int = 0
    sent_back: int = 0
    # "passed"; "shown anyway" (still wrong when it could be sent back no more); "could not judge". None while it is being built.
    outcome: str | None = None


class Agent:
    def __init__(
        self,
        llm: LLM,
        region: Region,
        articles: Articles,
        usage: Usage | None = None,
        trial: Trial = try_animation,
        animation_kit: bool | None = None,
        skills: SkillLibrary | bool | None = None,
        critic: Critic | bool | None = None,
    ):
        self.llm = llm
        # Who reads a code animation once more before it is accepted (app/critic.py), or None when that is off.
        # `critic` is one to use, True for one made from the settings, False for none; the `animation_critic` setting if not given.
        reads = settings.animation_critic if critic is None else critic
        self.critic: Critic | None = reads if isinstance(reads, Critic) else Critic(ClaudeLLM(model=settings.critic_model) if settings.critic_model else llm) if reads else None
        self._critiques: dict[str, _Critique] = {}  # by part id, while each is built
        self.critiques: list[dict[str, Any]] = []  # every reading the critic made for this agent, oldest first
        # The skills it has saved from earlier animations and may add to (app/skills.py), or None when that is off.
        # `skills` is a library to use, True for the one in the settings, False for none; the `animation_skills` setting if not given.
        wanted = settings.animation_skills if skills is None else skills
        self.skills: SkillLibrary | None = wanted if isinstance(wanted, SkillLibrary) else get_library() if wanted else None
        # Whether it is taught `kit` for code animations; the setting's value if not given. Never with skills: there it builds its own.
        self.animation_kit = False if self.skills is not None else settings.animation_kit if animation_kit is None else animation_kit
        self.animation_guide = animation_guide(self.animation_kit, skills=self.skills is not None)
        self._skill_builds: dict[str, _SkillBuild] = {}  # by part id, while each is built
        self.region = region
        self.articles = articles
        self.trial = trial  # runs an animation's code before it is accepted; tests pass a stand-in
        self.usage = usage or Usage()
        self.progress = Progress()  # what it is doing now, for the student to read while they wait
        self._noting = threading.Lock()  # parts built side by side add to one notebook
        listing = [f"{group.id} | {group.name} | group | {group.parent or '-'}" for group in region.groups.values()]
        listing += [f"{s.id} | {region.name_of(s.id)} | {s.kind} | {s.parent or '-'}" for s in region.structures.values()]
        self.system = SYSTEM.format(
            region_name=region.name.lower(), structure_list="\n".join(listing), min_statements=MIN_TEACHING_STATEMENTS, max_statements=MAX_TEACHING_STATEMENTS
        )

    # Talking to Claude

    def _ask(self, messages: list[dict], tools: list[dict] | None = None) -> tuple[Any, float]:
        """One request. Returns Claude's reply and how many seconds it took."""
        started = time.monotonic()
        try:
            response = self.llm.ask(system=self.system, messages=messages, tools=tools)
        except LLMError as error:
            if error.usage is not None:  # a reply came and was thrown away: it still cost what it cost
                self.usage.add(error.usage, time.monotonic() - started)
            raise
        seconds = time.monotonic() - started
        self.usage.add(getattr(response, "usage", None), seconds)
        return response, seconds

    def _timed(self, stage: str, response: Any, claude: float, here: float, did: str) -> None:
        """Note how long one request took, and what came of it, in the session's usage and the terminal.

        `claude` is the wait for Claude; `here` is the backend's own work on the reply
        (lookups, checking a hand-in). `did` says what the reply was: lookups (and
        which), a hand-in that was accepted or rejected, or text with no tool call.
        """
        used = getattr(response, "usage", None)
        output = getattr(used, "output_tokens", 0) or 0
        fresh = getattr(used, "input_tokens", 0) or 0
        cached = getattr(used, "cache_read_input_tokens", 0) or 0
        written = getattr(used, "cache_creation_input_tokens", 0) or 0
        total = fresh + cached + written
        timing = {
            "at": round(time.time(), 2),  # when the reply came, so overlapping builders can be lined up
            "stage": stage,
            "claude_seconds": round(claude, 2),
            "here_seconds": round(here, 2),
            "did": did,
            "output_tokens": output,
            "input_tokens": total,
            "cached_share": round(cached / total, 2) if total else 0.0,
        }
        self.usage.record(timing)
        log.info(
            "claude %5.1fs + here %4.1fs | %s | %s | out %s tok, in %s tok (%d%% cached)",
            claude, here, stage, did, f"{output:,}", f"{total:,}", round(100 * timing["cached_share"]),
        )

    def _work(
        self,
        task: str,
        hand_in: dict[str, Any],
        accept: Callable[[dict], Any],
        also: Sequence[tuple[dict[str, Any], Callable[[dict], Any]]] = (),
        stage: str | None = None,
        brief: "Brief | None" = None,
        doing: str | None = None,
        lookups: OwnLookups | None = None,
    ) -> Any:
        """Let Claude work on a task with the lookup tools until what it hands in is accepted.

        `also` offers other ways to finish, each with its own check. The main hand-in
        stays last in the tool list. `stage` names the task in the timings (the
        hand-in tool's name if not given). `brief` gives the lookups the student's notes.
        `doing` says what the work is, for the student while they wait (see app/progress.py).
        `lookups` adds lookups of this task's own to the usual ones.
        """
        stage = stage or hand_in["name"]
        self.progress.begin(stage, doing or "Thinking")
        try:
            return self._work_on(task, hand_in, accept, also, stage, brief, lookups or {})
        finally:
            self.progress.end(stage)

    def _work_on(
        self,
        task: str,
        hand_in: dict[str, Any],
        accept: Callable[[dict], Any],
        also: Sequence[tuple[dict[str, Any], Callable[[dict], Any]]],
        stage: str,
        brief: "Brief | None",
        own: OwnLookups,
    ) -> Any:
        """The loop behind _work: ask, run lookups, check hand-ins, until one is accepted."""
        accepts = {hand_in["name"]: accept, **{tool["name"]: check for tool, check in also}}
        tools = [*LOOKUP_TOOLS, *(tool for tool, _ in own.values()), *(tool for tool, _ in also), hand_in]
        finish = " or ".join(accepts)
        messages: list[dict] = [{"role": "user", "content": task}]
        problems = ["nothing was handed in"]
        hand_ins = 0
        began = time.monotonic()
        claude_total = 0.0

        def done(how: str, requests: int) -> None:
            took = time.monotonic() - began
            rejected = hand_ins - 1 if how == "accepted" else hand_ins
            log.info("%s: %s after %d requests, %.1fs (Claude %.1fs, here %.1fs, %d rejected)", stage, how, requests, took, claude_total, took - claude_total, rejected)

        for turn in range(1, MAX_TURNS + 1):
            response, claude = self._ask(messages, tools)
            claude_total += claude
            handled = time.monotonic()
            messages.append({"role": "assistant", "content": response.content})
            calls = [block for block in response.content if block.type == "tool_use"]
            if not calls:
                self._timed(stage, response, claude, time.monotonic() - handled, "text, no tool call")
                messages.append({"role": "user", "content": f"Finish by calling {finish}."})
                continue
            results = []
            lookups = []
            for call in calls:
                failed = False
                if call.name in accepts:
                    hand_ins += 1
                    self.progress.step(stage, "Checking it against the model and the sources")
                    try:
                        accepted = accepts[call.name](call.input)
                    except _Rejected as rejected:
                        problems = rejected.problems
                        content = "Not accepted. Fix these and hand it in again:\n- " + "\n- ".join(problems)
                        failed = True
                        self.progress.step(stage, "Fixing something the checks found")
                    else:
                        self._timed(stage, response, claude, time.monotonic() - handled, f"{call.name} accepted")
                        done("accepted", turn)
                        return accepted
                else:
                    lookups.append(call.name)
                    try:
                        if call.name in own:
                            self.progress.step(stage, "Reading something saved from an earlier animation")
                            content = own[call.name][1](call.input)
                        else:
                            self.progress.step(stage, describe_lookup(call.name, call.input, self.region, self.articles))
                            content = run_lookup(call.name, call.input, self.region, self.articles, brief.pages if brief else [])
                    except (ValueError, TypeError) as error:
                        content, failed = str(error), True
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": content, **({"is_error": True} if failed else {})})
            did = [f"lookups: {', '.join(lookups)}"] if lookups else []
            # What was wrong, cut short: enough to see in the timings which checks cost retries.
            why = "; ".join(problem if len(problem) <= 160 else problem[:157] + "..." for problem in problems[:3])
            did += [f"{name} rejected: {why}" for name in (c.name for c in calls) if name in accepts]
            self._timed(stage, response, claude, time.monotonic() - handled, "; ".join(did))
            if hand_ins >= MAX_HAND_INS:
                done("given up", turn)
                raise AgentError(problems)
            # Every result of a turn goes back in one message.
            messages.append({"role": "user", "content": results})
        done("ran out of turns", MAX_TURNS)
        raise AgentError(["ran out of turns", *problems])

    def _background(self, brief: Brief) -> str:
        """What the session is for and what has happened so far, as text for a task."""
        lines = [f"The student asked: {brief.request}" if brief.request else "The student opened the model to explore it; they have not asked for anything yet."]
        if brief.request and brief.selected:
            lines.append(
                "When they asked, they had selected on the model: "
                + ", ".join(f"{self.region.name_of(i)} ({i})" for i in brief.selected)
                + '. If what they asked points at something ("this", "here"), it means these.'
            )
        if MODE_NOTES[brief.mode]:
            lines.append(MODE_NOTES[brief.mode])
        if brief.conversation:
            lines.append("Then:")
            lines += [f"- {'You said' if turn.who == 'tutor' else 'The student said'}: {turn.text}" for turn in brief.conversation]
        lines.append("")
        if brief.facts:
            lines.append("Facts from the student's notes (cite one as source type notes with its number):")
            lines += [f"{fact.number}. {fact.text} (page {fact.page})" for fact in brief.facts]
        if brief.pages:
            lines.append(f"The notes have {len(brief.pages)} pages. Search them with search_notes for anything these facts leave out.")
        if not brief.facts and not brief.pages:
            lines.append("The student gave no notes that could be read. Use the atlas.")
        if brief.notebook:
            lines += [
                "",
                "Quotes already checked against their source in this session. To back a statement with one, copy it exactly into the source; there is no need to read the article or page again:",
                *(checked.as_evidence() for checked in brief.notebook),
            ]
        if brief.history:
            lines += [
                "",
                "From this student's earlier sessions (kept by the app, not said by them; no source, so never quote it as a statement):",
                brief.history,
            ]
        if brief.plan:
            lines += ["", "The plan:"]
            lines += [f"- [{item.kind}] {item.title}: {item.intent}" for item in brief.plan]
        if brief.built:
            lines += ["", "Parts the student has already been given (do not repeat what they said):"]
            for part in brief.built:
                statements = [*part.statements, *(statement for step in part.steps for statement in step.statements)] if isinstance(part, CodeAnimation) else part.statements
                said = " ".join(statement.text for statement in statements)
                lines.append(f"- [{part.kind}] {part.title}: {said}" if said else f"- [{part.kind}] {part.title}")
        return "\n".join(lines)

    # Reading the notes

    def read_notes(self, request: str, pdf_base64: str, filename: str) -> list[NoteFact]:
        """Have Claude pull the relevant facts out of the notes. The API attaches the page and the exact text each fact rests on."""
        self.progress.begin("notes", "Reading your notes")
        try:
            return self._read_notes(request, pdf_base64, filename)
        finally:
            self.progress.end("notes")

    def _read_notes(self, request: str, pdf_base64: str, filename: str) -> list[NoteFact]:
        response, claude = self._ask(
            [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "document",
                            "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_base64},
                            "title": filename,
                            "citations": {"enabled": True},
                        },
                        {
                            "type": "text",
                            "text": f"These are a student's lecture notes. They asked: {request}\n\nList what the notes say that matters for this, one fact per sentence, each on its own line. Use only what is written in the notes. If the notes say nothing relevant, reply with the single word NONE.",
                        },
                    ],
                }
            ]
        )
        facts: list[NoteFact] = []
        for block in response.content:
            cited = [c for c in (getattr(block, "citations", None) or []) if getattr(c, "type", "") == "page_location"]
            text = (getattr(block, "text", "") or "").strip()
            if block.type != "text" or not cited or not text:
                continue
            facts.append(NoteFact(number=len(facts) + 1, text=text, file=filename, page=cited[0].start_page_number, quote=cited[0].cited_text))
            if len(facts) >= MAX_NOTE_FACTS:
                break
        self._timed("notes", response, claude, 0.0, f"read {len(facts)} facts")
        return facts

    # Scope and plan

    def plan(self, brief: Brief) -> Question | ChatAnswer | None:
        """Plan a session from what the student asked, ask them something first, or simply answer them.

        Fills `brief.scope` and `brief.plan` and returns None; or returns a question
        for the student; or returns an answer, when what they said was a question
        rather than a request to be taught or tested. With a question or an answer
        the plan stays empty. Once MAX_QUESTIONS have been asked, the agent can
        no longer ask.
        """
        asked = sum(1 for turn in brief.conversation if turn.who == "tutor")
        may_ask = asked < MAX_QUESTIONS
        answering = (
            "First decide what they want. If they ask a question (\"how does blood flow in the aorta?\", \"what is this?\"), "
            "answer it with answer_student, as you would mid-session: no session is planned, and they can go on exploring the model and asking. "
            "Plan a session only when they ask to be taught, prepared, revised or quizzed on something.\n\n"
        )
        if may_ask:
            deciding = answering + (
                "If they want a session, decide whether you know what to cover. Their words, their replies and their notes decide the topic. "
                "If they name a topic, or their notes show what it is, plan for that. "
                "If they don't (for example \"help me with my exam tomorrow\" with no notes), do not guess: ask with ask_student, "
                "one short question with three answers drawn from what this model can show. "
                "The app adds \"Other\" for them to type their own, so don't offer it. "
                "Also ask if their request is something the model can't show at all, offering the nearest things it can.\n\n"
            )
        else:
            deciding = answering + (
                "You have asked enough questions; if they want a session, plan it now from what they have said. "
                "If you still had to assume something, say what in words_only.\n\n"
            )
        remembering = (
            "Where this request touches what they got wrong or found shaky in earlier sessions, aim a part at it: "
            "test the same idea from a new angle (another case, other options), don't repeat the old question. "
            "Say in that part's intent which earlier mistake it targets. Don't spend parts re-teaching what was solid unless they ask. "
            "Earlier mistakes on other topics don't change what this session covers.\n\n"
            if brief.history
            else ""
        )
        fewest, most = brief.plan_size()
        task = (
            f"{self._background(brief)}\n\n{deciding}{remembering}"
            f"Plan {fewest} to {most} parts that build on each other, chosen for this request: what someone revising this topic most needs. "
            f"{KIND_ADVICE[brief.mode]}"
            "Pick the kinds that suit the topic. A damage_slider or click_case fits where a blockage teaches something; for other topics, demonstrations and pulses may be all you need. "
            "A multiple_choice question tests what can only be explained in words, or asks the student to name a highlighted structure. "
            "Look at the structures you intend to use with `describe` and `branches_of` first, so the plan fits what the model has. "
            "If you read atlas articles or notes pages while planning, give each part the quotes it will need in its `evidence`, so its builder can skip those lookups. "
            "Hand the plan in with submit_plan."
        )

        def accept_question(raw: dict) -> Question:
            text = str(raw.get("question", "")).strip()
            options = [str(option).strip() for option in raw.get("options") or [] if str(option).strip()]
            # The app adds its own "Other", so one from the agent would be there twice.
            options = [option for option in options if not _OTHER.fullmatch(option)]
            problems = []
            if not text:
                problems.append("question: must not be empty")
            if not 2 <= len(options) <= MAX_ASK_OPTIONS:
                problems.append(f"options: give {MAX_ASK_OPTIONS} answers (two if only two fit), not counting \"Other\", which the app adds itself")
            if problems:
                raise _Rejected(problems)
            return Question(text=text, options=options)

        def accept(raw: dict) -> None:
            parts = raw.get("parts")
            if not isinstance(parts, list) or not fewest <= len(parts) <= most:
                raise _Rejected([f"parts: plan between {fewest} and {most} parts for this {brief.length} {brief.mode} session"])
            planned, problems = _read_parts(parts, lambda index, title: f"p{index + 1}-{_slug(title)}", most)
            self._with_planned_evidence(brief, planned, parts)
            try:
                scope = Scope(can_show=raw.get("can_show") or [], words_only=raw.get("words_only") or [])
            except ValidationError:
                problems.append("can_show and words_only: must be lists of non-empty sentences")
            if problems:
                raise _Rejected(problems)
            brief.scope, brief.plan = scope, planned

        def accept_answer(raw: dict) -> ChatAnswer:
            return self._accept_answer(brief, {**raw, "new_plan": None})

        also = [(ASK_STUDENT_TOOL, accept_question)] if may_ask else []
        return self._work(task, SUBMIT_PLAN_TOOL, accept, also=[*also, (ANSWER_STUDENT_TOOL, accept_answer)], stage="plan", brief=brief, doing="Planning your session")

    # Building a part

    def build(self, brief: Brief, item: PlannedPart) -> Part:
        """Build one planned part, checked. Raises AgentError if nothing acceptable came after several tries."""
        planned = (
            "Quotes the planner already checked for this part (copy one exactly into a source to use it; look up anything else you need):\n"
            + "\n".join(checked.as_evidence() for checked in item.evidence)
            + "\n\n"
            if item.evidence
            else ""
        )
        task = (
            f"{self._background(brief)}\n\n"
            f'Build this part now: [{item.kind}] "{item.title}". What it should teach: {item.intent}\n\n'
            f"{planned}"
            f"Look up what you need, making all the lookups you already know you need in the same turn, then hand it in with {SUBMIT_PART_TOOLS[item.kind]['name']}. Leave view.side out: the code chooses the view."
        )
        if item.kind == "code_animation":
            task += f"\n\n{self.animation_guide}"
            if self.critic is not None:
                self._critiques[item.part_id] = _Critique()
            try:
                if self.skills is not None:
                    return self._build_with_skills(brief, item, task, self.skills)
                return self._work(task, SUBMIT_PART_TOOLS[item.kind], lambda raw: self._accept_part(brief, item, raw), stage=f"part {item.part_id}", brief=brief, doing=f"Building “{item.title}”")
            finally:
                self._critiques.pop(item.part_id, None)
        return self._work(task, SUBMIT_PART_TOOLS[item.kind], lambda raw: self._accept_part(brief, item, raw), stage=f"part {item.part_id}", brief=brief, doing=f"Building “{item.title}”")

    def _build_with_skills(self, brief: Brief, item: PlannedPart, task: str, library: SkillLibrary) -> Part:
        """Build a code animation that may call the skills on file and hand new ones in, writing down what happens (app/skills.py)."""
        on_file = library.active()
        state = _SkillBuild(title=item.title, before=[skill.name for skill in on_file], started=time.monotonic())
        self._skill_builds[item.part_id] = state
        stage = f"part {item.part_id}"
        library.record("build_started", part=item.part_id, title=item.title, library=state.before)

        def read(args: dict) -> str:
            name = str(args.get("name", "")).strip().removeprefix("skills.")
            skill = library.get(name)
            if skill is None or skill.status != "active":
                raise ValueError(f"{name!r} is not one of your skills. They are: {', '.join(s.name for s in library.active()) or 'none yet'}.")
            library.record("skill_read", part=item.part_id, skill=skill.name)
            return json.dumps({"name": skill.name, "inputs": skill.inputs, "description": skill.description, "code": skill.code, "tried_on": skill.examples, "written_for": skill.made_for})

        def accept(raw: dict) -> Part:
            state.hand_ins += 1
            state.keep = []
            new = [str(entry.get("name", "?")) for entry in raw.get("new_skills") or [] if isinstance(entry, dict)] if isinstance(raw.get("new_skills"), list) else []
            # What was handed in, kept in the log whole: a skill that is sent back or dropped is written down nowhere else.
            handed = {"code": str(raw.get("code") or ""), "handed_in_skills": raw.get("new_skills") if isinstance(raw.get("new_skills"), list) else []}
            try:
                part = self._accept_part(brief, item, raw)
            except _Rejected as rejected:
                asked = called(str(raw.get("code") or ""))  # every skill the code names, on file or handed in with it or neither
                library.record("hand_in", part=item.part_id, number=state.hand_ins, accepted=False, called=asked, new=new, problems=[problem[:600] for problem in rejected.problems], **handed)
                state.threw_last = self._count_skill_failures(library, item, rejected.problems, state.before)
                state.threw |= state.threw_last
                raise
            state.threw_last = set()
            assert isinstance(part, CodeAnimation)
            names = [skill.name for skill in part.skills]
            library.record("hand_in", part=item.part_id, number=state.hand_ins, accepted=True, called=names, new=new, problems=[], **handed)
            # With the critic on, a skill is kept only from an animation the critic passed: one that shows the wrong thing
            # may do so because of the skill, and one nobody read is no better known.
            reading = self._critiques.get(item.part_id)
            if reading is not None and reading.outcome != "passed":
                why = "the critic could not read the animation it came with" if reading.outcome == "could not judge" else "the critic did not pass the animation it came with"
                for skill in state.keep:
                    library.record("skill_dropped", part=item.part_id, skill=skill.name, why=why)
                state.keep = []
            for skill in state.keep:
                skill.made_for, skill.made_at = item.title, time.strftime("%Y-%m-%dT%H:%M:%S")
                try:
                    library.add(skill)
                except ValueError as taken:  # another animation, built at the same time, saved one by that name first
                    library.record("skill_dropped", part=item.part_id, skill=skill.name, why=str(taken))
                    continue
                state.saved.append(skill.name)
                library.record("skill_saved", part=item.part_id, skill=skill.name, inputs=skill.inputs, description=skill.description, status=skill.status, examples=skill.examples)
            library.count(names, "uses")
            return part

        def finished(part: CodeAnimation | None, error: str | None) -> None:
            timings = [timing for timing in self.usage.snapshot()["timings"] if timing.get("stage") in (stage, f"critic {item.part_id}")]
            names = [skill.name for skill in part.skills] if part else []
            # A throw is held against a skill only on evidence that the skill was at fault. One the agent cured by
            # calling it differently, so that the accepted animation still calls it, was a wrong input and is let go.
            if part is not None:
                for name in sorted(state.threw - set(names)):
                    library.strike(name, "it threw in a trial, and the animation was finished without it", part=item.part_id)
            else:
                for name in sorted(state.threw_last):
                    library.strike(name, "it threw in a trial, and the animation was given up on with it still throwing", part=item.part_id)
            library.record(
                "build_finished", part=item.part_id, title=item.title, ok=part is not None, error=error, hand_ins=state.hand_ins,
                seconds=round(time.monotonic() - state.started), requests=len(timings),
                output_tokens=sum(timing["output_tokens"] for timing in timings), input_tokens=sum(timing["input_tokens"] for timing in timings), cost=rough_cost(timings),
                code_chars=len(part.code) if part else 0, skill_chars=sum(len(skill.code) for skill in part.skills) if part else 0,
                reused=[name for name in names if name in state.before], saved=state.saved,
                library_before=state.before, library_after=[skill.name for skill in library.active()],
            )  # fmt: skip

        try:
            part = self._work(
                f"{task}\n\n{listing(on_file)}",
                SUBMIT_ANIMATION_WITH_SKILLS_TOOL,
                accept,
                stage=stage,
                brief=brief,
                doing=f"Building “{item.title}”",
                lookups={READ_SKILL_TOOL["name"]: (READ_SKILL_TOOL, read)},
            )
        except (AgentError, LLMError) as error:
            finished(None, str(error)[:600])
            raise
        finally:
            self._skill_builds.pop(item.part_id, None)
        finished(part, None)
        return part

    def _count_skill_failures(self, library: SkillLibrary, item: PlannedPart, problems: list[str], on_file: list[str]) -> set[str]:
        """Write down each skill that a trial's report names as having thrown, and count it against those on file. Returns those."""
        failed: dict[str, str] = {}
        for problem in problems:
            names = _SKILL_ERROR.findall(problem)
            if names:  # a skill called by another is named last, and is the one that threw
                failed.setdefault(names[-1], problem)
        for name, problem in failed.items():
            where = "on one of its examples" if ".examples[" in problem else "in the animation"
            library.record("skill_failed", part=item.part_id, skill=name, where=where, error=problem[:600], on_file=name in on_file)
        kept = {name for name in failed if name in on_file}
        library.count(kept, "failures")
        return kept

    def _browser_failure(self, library: SkillLibrary, part: CodeAnimation, error: str) -> Skill | None:
        """Write down that an animation stopped in a student's browser, and hold it against the saved skill it stopped in, if any.

        A skill is blamed only on evidence: the error names it (frontend/src/session/skills.ts puts the name on
        whatever a skill throws) and the part carries that skill with the code that is on file. The animation and
        its inputs had passed the trial, so a throw inside the skill is the skill's. Any other error is written
        down against the animation alone. Returns the skill if this retired it.
        """
        names = _SKILL_ERROR.findall(error)
        carried = {skill.name: skill.code for skill in part.skills}
        named = names[-1] if names and names[-1] in carried else None  # a skill called by another is named last, and is the one that threw
        kept = library.get(named) if named else None
        saved = kept is not None and kept.status == "active" and kept.code == carried[named]
        library.record("browser_error", part=part.id, title=part.title, error=error.strip()[:600], blamed=named if saved else None, called=list(carried))
        if named is None:
            return None
        library.record("skill_failed", part=part.id, skill=named, where="in a student's browser", error=error.strip()[:600], on_file=saved)
        if not saved:  # the animation's own: one that was never kept, or the one on file by that name is another
            return None
        library.count([named], "failures")
        struck = library.strike(named, "it threw in a student's browser, after passing its trial", part=part.id)
        return struck if struck is not None and struck.status == "retired" else None

    def _attach_skills(self, draft: dict[str, Any], new: Any, problems: list[str]) -> list[Skill]:
        """Read the new skills handed in with an animation, and give the part the code of every skill its code needs.

        Returns the new skills that passed the checks that can be made by reading them. Problems are added to `problems`.
        """
        assert self.skills is not None
        on_file = self.skills.all()
        entries = new if isinstance(new, list) else []
        if new is not None and not isinstance(new, list):
            problems.append("part.new_skills: must be a list of skills, or left out")
        if len(entries) > MAX_NEW_SKILLS:
            problems.append(f"part.new_skills: there are {len(entries)}; hand in at most {MAX_NEW_SKILLS} at once, the ones a later animation is most likely to call")
        proposed: list[Skill] = []
        for index, entry in enumerate(entries[:MAX_NEW_SKILLS]):
            skill, wrong = check_new_skill(entry, f"part.new_skills[{index}]", self.region, [*(kept.name for kept in on_file), *(other.name for other in proposed)])
            problems += wrong
            if skill is not None:
                proposed.append(skill)
        sources = {kept.name: kept.code for kept in on_file if kept.status == "active"} | {skill.name: skill.code for skill in proposed}
        found, unknown = needed(draft["code"] if isinstance(draft.get("code"), str) else "", sources)
        # A skill that failed its checks above is reported there; saying it is unknown too would only confuse.
        handed_in = {str(entry.get("name")) for entry in entries if isinstance(entry, dict)}
        unknown = [name for name in unknown if name not in handed_in]
        if unknown:
            problems.append(
                f"part.code: calls {', '.join('skills.' + name for name in unknown)}, and there is no such skill. "
                f"Your skills are: {', '.join(name for name in sources) or 'none yet'}. Hand a new one in under new_skills, or write it out with lumen."
            )
        problems += [
            f"part.new_skills[{index}]: the animation's code never calls skills.{skill.name}. A skill is kept from an animation that uses it: call it, or leave it out."
            for index, skill in enumerate(proposed)
            if skill.name not in found
        ]
        draft["skills"] = [{"name": name, "code": sources[name]} for name in found]
        return proposed

    def _try_examples(self, item: PlannedPart, proposed: list[Skill]) -> list[str]:
        """Run each new skill on the other inputs the agent gave for it. Returns what to send back.

        A skill that fails is sent back once. If one fails again, it is left out of the
        library and the animation, which ran with it, is let through.
        """
        assert self.skills is not None
        state = self._skill_builds.get(item.part_id)
        sources = {kept.name: kept.code for kept in self.skills.active()} | {skill.name: skill.code for skill in proposed}
        failed: dict[str, list[str]] = {}
        for index, skill in enumerate(proposed):
            for number, example in enumerate(skill.examples):
                code = example_code(skill, example)
                names, _ = needed(code, sources)
                found = self.trial(code, [EXAMPLE_SECONDS], self.region, skills=[{"name": name, "code": sources[name]} for name in names])
                # None: it could not be tried here (no Node), and is kept untried, as an animation is.
                failed.setdefault(skill.name, []).extend(f"part.new_skills[{index}].examples[{number}], skills.{skill.name}({example}): {problem}" for problem in found or [])
        failed = {name: problems for name, problems in failed.items() if problems}
        if state is None:  # a repair: nothing is saved from one
            return []
        if failed and not state.sent_back_for_examples:
            state.sent_back_for_examples = True
            return [problem for problems in failed.values() for problem in problems] + [
                "The animation itself ran. Fix the skills above so they work on these inputs too, or leave out of new_skills any that only this animation can use, and hand it all in again."
            ]
        for name, problems in failed.items():
            self.skills.record("skill_failed", part=item.part_id, skill=name, where="on one of its examples", error=problems[0][:600], on_file=False)
            self.skills.record("skill_dropped", part=item.part_id, skill=name, why="it failed on its examples a second time; the animation that uses it ran, so that was let through")
        state.keep = [skill for skill in proposed if skill.name not in failed]
        return []

    def repair(self, brief: Brief, part: CodeAnimation, error: str) -> CodeAnimation:
        """Rewrite an animation whose code stopped in the student's browser. Raises AgentError if no fix passed the checks.

        The trial run should have caught the mistake, so this is for what it can't see:
        a trial that was skipped, or something only the real viewer does.
        """
        item = PlannedPart(part.id, part.title, "code_animation", "")
        steps = "\n".join(f"{index}. {step.title} ({step.seconds:g} s)" for index, step in enumerate(part.steps))
        # With skills on, the mistake may be inside one the code calls: their code is shown too, and the skills it may call instead.
        # Nothing is saved from a repair, so a skill at fault is worked around here, not rewritten. The library is told
        # of the failure first, so that a skill this retires is already gone from the list the agent is shown.
        retired = self._browser_failure(self.skills, part, error) if self.skills is not None else None
        carried = "".join(f"\n\n`skills.{skill.name}`, which it calls:\n\n```js\n{skill.code}\n```" for skill in part.skills)
        on_file = (
            f"\n\n{listing(self.skills.active())}\n\nThis is a repair: no skill is saved or changed by it, so leave new_skills out. "
            "If the mistake is inside a skill, stop calling that skill and write what it did with `lumen`."
            + (f" `skills.{retired.name}` has failed too often and can no longer be called: write what it did with `lumen`." if retired else "")
            if self.skills is not None
            else ""
        )
        task = (
            f"{self._background(brief)}\n\n"
            f'The animation you built for the part "{part.title}" stopped when the student\'s browser ran it. The browser said:\n\n{error.strip()[:1000]}\n\n'
            f"Its steps, counted from 0 as the code counts them:\n{steps}\n\nIts code:\n\n```js\n{part.code}\n```{carried}\n\n"
            "Find the mistake, fix it, and hand the whole part in again with submit_code_animation: the code, and its steps and statements, "
            "which may stay as they were (give each statement its source again). Leave view.side out.\n\n"
            f"{self.animation_guide}{on_file}"
        )
        if self.critic is not None:  # a fix is read like any other animation
            self._critiques[part.id] = _Critique()
        try:
            fixed = self._work(task, SUBMIT_PART_TOOLS["code_animation"], lambda raw: self._accept_part(brief, item, raw), stage=f"repair {part.id}", brief=brief, doing=f"Fixing the animation in “{part.title}”")
        finally:
            self._critiques.pop(part.id, None)
        assert isinstance(fixed, CodeAnimation)
        return fixed

    def _critique(self, item: PlannedPart, part: CodeAnimation, reading: _Critique) -> list[str]:
        """Have the critic read an animation that passed every other check. Returns what to send back, or nothing to accept it.

        Wrong, it goes back to be fixed while it may: CRITIC_SEND_BACKS times, and never on the last hand-in a part
        has, which would lose the part. After that it is shown as it is, which is how every animation was shown
        before there was a critic, and the reading is written down. New skills are kept only from one that passed
        (`_build_with_skills`). A critic that could not judge lets the part through.
        """
        assert self.critic is not None
        for stage in (f"part {part.id}", f"repair {part.id}"):
            self.progress.step(stage, "Having a second reader check what the animation shows")
        building = self._skill_builds.get(item.part_id)
        new = list(building.keep) if building is not None else []
        on_file = self.skills.active() if self.skills is not None and new else []
        started = time.monotonic()
        review = self.critic.judge(part, self.region, item.intent, new, on_file, usage=self.usage)
        took = time.monotonic() - started
        again = review is not None and not review.passed and reading.sent_back < settings.critic_send_backs and reading.hand_ins < MAX_HAND_INS
        outcome = "could not judge" if review is None else "passed" if review.passed else "sent back" if again else "shown anyway"
        written = {"part": part.id, "title": part.title, "hand_in": reading.hand_ins, "outcome": outcome, **(review.as_json() if review is not None else {})}
        self.critiques.append(written)
        if self.skills is not None:
            self.skills.record("critic", **written)
        self.usage.record({
            "at": round(time.time(), 2), "stage": f"critic {part.id}", "claude_seconds": round(review.seconds if review else 0.0, 2), "here_seconds": round(took - (review.seconds if review else 0.0), 2),
            "did": f"critic: {outcome}" + ("".join(f"; {problem.said()[:160]}" for problem in review.problems[:3]) if review else ""),
            "output_tokens": review.output_tokens if review else 0, "input_tokens": review.input_tokens if review else 0, "cached_share": 0.0,
        })  # fmt: skip
        log.info("critic | %s | %s in %.1fs%s", part.id, outcome, took, "".join(f"\n      - {problem.said()}" for problem in review.problems) if review else "")
        if again:
            assert review is not None
            reading.sent_back += 1
            return [
                "A second reader was given this animation's notes and a written record of what its code did in a trial run, and not the code. It found that the animation does not show what its notes say:",
                *(f"critic, {problem.said()}" for problem in review.problems),
                "Fix these in the code (or, where the notes are what is wrong, in the notes) and hand the whole part in again. "
                "The record puts each dot in a structure by measuring, which can be off where two structures lie against each other: if a point above rests only on that, leave it.",
            ]
        reading.outcome = outcome
        if review is not None and building is not None and self.skills is not None:
            for name, same in review.duplicates.items():
                if any(skill.name == name for skill in building.keep):
                    building.keep = [skill for skill in building.keep if skill.name != name]
                    self.skills.record("skill_dropped", part=part.id, skill=name, why=f"the critic found it does the same job as {same}, which is already kept")
        return []

    def _source(self, brief: Brief, evidence: Any, path: str, problems: list[str], found: list[Checked] | None = None, said: str = "") -> dict | None:
        """Turn the agent's evidence for a statement into a session source, or record why it is not good enough.

        A quote that passes is added to `found`, if given, for the notebook.
        """
        kind = evidence.get("type") if isinstance(evidence, dict) else None
        if kind == "model":
            return {"type": "model"}
        if kind == "notes":
            if evidence.get("page") is not None:
                page, quote = evidence.get("page"), str(evidence.get("quote", ""))
                if not brief.pages:
                    problems.append(f"{path}.page: the notes' pages can't be quoted in this session; cite a fact by its number")
                elif not isinstance(page, int) or not 1 <= page <= len(brief.pages):
                    problems.append(f"{path}.page: the notes have pages 1 to {len(brief.pages)}")
                elif len(quote.strip()) < MIN_QUOTE_CHARS:
                    problems.append(f"{path}.quote: give a full sentence copied from that page of the notes")
                elif not notes.quoted_on(brief.pages, page, quote):
                    problems.append(f"{path}.quote: this is not on page {page} of the notes word for word; read the page with read_notes_page and copy the sentence exactly")
                else:
                    if found is not None:
                        found.append(Checked("notes", quote.strip(), page=page, said=said))
                    return {"type": "notes", "file": brief.notes_file or "notes.pdf", "page": page}
                return None
            fact = next((f for f in brief.facts if f.number == evidence.get("fact")), None)
            if fact is None:
                problems.append(f"{path}.fact: there is no notes fact with that number")
                return None
            return {"type": "notes", "file": fact.file, "page": fact.page}
        if kind == "atlas":
            article = self.articles.get(str(evidence.get("article", "")))
            quote = str(evidence.get("quote", ""))
            if article is None:
                problems.append(f'{path}.article: "{evidence.get("article")}" is not an article; find its key with search_articles')
            elif len(quote.strip()) < MIN_QUOTE_CHARS:
                problems.append(f"{path}.quote: give a full sentence copied from the article")
            elif _squash(quote) not in _squash(article.text):
                problems.append(f'{path}.quote: this is not in "{article.key}" word for word; read the article and copy the sentence exactly')
            else:
                if found is not None:
                    found.append(Checked("atlas", quote.strip(), article=evidence["article"], said=said))
                return {"type": "atlas", "article": evidence["article"], "url": article.url}
            return None
        if kind == "tutor":
            return {"type": "tutor"}
        problems.append(f"{path}.type: must be atlas, notes, model or tutor")
        return None

    def _with_sources(self, brief: Brief, value: Any, path: str, problems: list[str], found: list[Checked] | None = None) -> Any:
        """A copy of what was handed in, with every statement's evidence replaced by a checked source. Quotes that pass go in `found`."""
        if isinstance(value, list):
            return [self._with_sources(brief, item, f"{path}[{index}]", problems, found) for index, item in enumerate(value)]
        if not isinstance(value, dict):
            return value
        if "text" in value and "source" in value:
            source = self._source(brief, value["source"], f"{path}.source", problems, found, said=str(value["text"]))
            # Nothing checks what the tutor says from its own knowledge, so a number it remembers must not get in that way.
            if source == {"type": "tutor"} and _LENGTH.search(str(value["text"])):
                problems.append(f"{path}.text: gives a length, which can't come from your own knowledge; measure it with the tools and use source type model, or leave the number out")
            return {"text": value["text"], "source": source or {"type": "model"}}
        return {key: self._with_sources(brief, item, f"{path}.{key}", problems, found) for key, item in value.items()}

    def _note(self, brief: Brief, found: list[Checked]) -> None:
        """Add quotes from accepted work to the session's notebook, once each, keeping the newest MAX_NOTEBOOK."""
        with self._noting:
            for checked in found:
                if not any(checked.same_as(kept) for kept in brief.notebook):
                    brief.notebook.append(checked)
            del brief.notebook[:-MAX_NOTEBOOK]

    def _planned_evidence(self, brief: Brief, raw: Any) -> list[Checked]:
        """The quotes a planner gave for one part, keeping only those really in their source.

        A wrong one is dropped rather than sent back: the plan is fine without it,
        and its builder would look the fact up anyway.
        """
        items = raw.get("evidence") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return []
        kept: list[Checked] = []
        for item in items[:6]:
            if not isinstance(item, dict):
                continue
            found: list[Checked] = []
            self._source(brief, {k: v for k, v in item.items() if k != "for"}, "evidence", [], found, said=str(item.get("for", "")).strip())
            kept += [checked for checked in found if not any(checked.same_as(k) for k in kept)]
        if len(kept) < len(items):
            log.info("planner gave %d quotes for a part; %d were in their source", len(items), len(kept))
        return kept

    def _with_planned_evidence(self, brief: Brief, planned: list["PlannedPart"], raw_parts: Any) -> None:
        """Attach to each planned part the checked quotes the planner gave for it. Call only when every part was read."""
        if isinstance(raw_parts, list) and len(raw_parts) == len(planned):
            for item, raw in zip(planned, raw_parts):
                item.evidence = self._planned_evidence(brief, raw)

    def _accept_part(self, brief: Brief, item: PlannedPart, raw: dict) -> Part:
        reading = self._critiques.get(item.part_id) if item.kind == "code_animation" else None
        if reading is not None:
            reading.hand_ins += 1
        problems: list[str] = []
        found: list[Checked] = []
        draft = self._with_sources(brief, raw, "part", problems, found)
        # The title is the one the student already saw in the plan, whatever the agent calls the part now.
        draft.update(id=item.part_id, kind=item.kind, title=item.title)
        new_skills = draft.pop("new_skills", None)  # not part of the part: checked and saved apart
        proposed: list[Skill] = []
        if item.kind == "code_animation" and self.skills is not None:
            proposed = self._attach_skills(draft, new_skills, problems)
        draft.setdefault("statements", [])  # a case tells its story in its own fields
        if isinstance(draft.get("view"), dict):
            draft["view"].setdefault("side", None)  # left out: the code chooses it below
            draft["view"]["look_at"] = self._ungroup(draft["view"].get("look_at"))
        if "highlight" in draft:
            draft["highlight"] = self._ungroup(draft["highlight"])
        if item.kind == "click_case" and isinstance(draft.get("answer"), dict):
            draft["answer"]["tolerance"] = CLICK_TOLERANCE
        if item.kind == "multiple_choice":
            draft.setdefault("highlight", [])
            draft.setdefault("story", None)
        try:
            part = PART_ADAPTER.validate_python(draft)
        except ValidationError as error:
            # The first step of each location is the kind of part, which the agent already knows.
            shape = [f"{'.'.join(['part', *(str(step) for step in e['loc'][1:])])}: {e['msg']}" for e in error.errors()]
            raise _Rejected([*problems, *shape]) from None
        problems += check_part(part, self.region, self.articles)
        if isinstance(part, ClickCase):
            # A whole vessel in the answer makes a click anywhere on it right, so the stretch means nothing.
            vessels = {self.region.vessel_of(r.piece) for r in part.answer.regions if r.piece in self.region.pieces}  # an unknown piece is reported above
            problems += [
                f"part.answer.structures: {structure_id} is the vessel the answer's regions lie on, so listing it makes a click anywhere on it right. Leave it out and let the regions say where."
                for structure_id in part.answer.structures
                if structure_id in vessels
            ]
        if isinstance(part, MultipleChoice):
            problems += _gives_away(part) + _overlapping_options(part)
        if isinstance(part, CodeAnimation) and not problems:
            # Only code that passed everything else is run: a trial takes a second or so.
            problems += self._try_code(part)
            if proposed and not problems:
                problems += self._try_examples(item, proposed)
        if isinstance(part, (Demonstration, Pulse, DamageSlider)) and not MIN_TEACHING_STATEMENTS <= len(part.statements) <= MAX_TEACHING_STATEMENTS:
            problems.append(
                f"part.statements: there are {len(part.statements)}; give {MIN_TEACHING_STATEMENTS} to {MAX_TEACHING_STATEMENTS}. "
                "These are the student's notes on what is on screen: where it runs, what it supplies or does, and what goes wrong. Each needs its source; what no text says, say from your own knowledge with source type tutor."
            )
        if not problems:
            part, seeing = self._settle_view(part)
            problems += seeing
        if problems:
            raise _Rejected(problems)
        if isinstance(part, CodeAnimation) and reading is not None:
            # Last, and only for what passed everything else: it is a request to Claude, where the other checks cost nothing.
            wrong = self._critique(item, part, reading)
            if wrong:
                raise _Rejected(wrong)
        if isinstance(part, MultipleChoice):
            part = _shuffled(part)
        self._note(brief, found)
        return part

    def _try_code(self, part: CodeAnimation) -> list[str]:
        """What is wrong with an animation's code, found by reading it for names it may not use and then by running it."""
        if len(part.code) > MAX_AGENT_CODE_CHARS:
            return [f"part.code: is {len(part.code):,} characters long; keep it under {MAX_AGENT_CODE_CHARS:,}. Shorten it: fewer special cases, one table of steps, shared helpers."]
        named = forbidden_names(part.code)
        if named:
            return [
                f"part.code: uses {', '.join(named)}, which an animation may not. Only {'`kit`, ' if self.animation_kit else '`skills`, ' if self.skills is not None else ''}`lumen`, `THREE` and plain JavaScript are there; keep time with `t`, `dt` and `lumen.stepTime`. "
                "If it is a name of your own, call it something else."
            ]
        for stage in (f"part {part.id}", f"repair {part.id}"):
            self.progress.step(stage, "Trying the animation out, step by step")
        # The notes go along for the log only: a step whose notes name structures it doesn't show is logged, not sent back.
        # The skills go along only when there are some, so a stand-in for the trial that knows nothing of them still works.
        skills = {"skills": [skill.model_dump() for skill in part.skills]} if part.skills else {}
        found = self.trial(part.code, [step.seconds for step in part.steps], self.region, notes=[[statement.text for statement in step.statements] for step in part.steps], **skills)
        # None: it could not be tried here (no Node). The browser will report a mistake, and `repair` gets one go at it.
        return [f"part.code: {problem}" for problem in found or []]

    def _ungroup(self, ids: Any) -> Any:
        """A list of ids with each group replaced by the structures in it, which is what framing or tinting a group means.

        Anything else, including an id that is neither, is left for the checks to report.
        """
        if not isinstance(ids, list):
            return ids
        found: list[Any] = []
        for entry in ids:
            for item in self.region.structures_under(entry) if isinstance(entry, str) and entry in self.region.groups else [entry]:
                if item not in found:
                    found.append(item)
        return found

    def _settle_view(self, part: Part) -> tuple[Part, list[str]]:
        """Make sure the student can see what this part is about when it opens.

        A side the agent gave is kept if enough shows from it with its hide list.
        Otherwise, or when it gave none, the code chooses the side and adds to the
        hide list (measure.choose_view), preferring the agent's side. Returns the
        part, with its view settled, and the problems if no side shows enough.
        """
        stretches: list[measure.Stretch] = []
        structures: list[str] = []
        if isinstance(part, ClickCase):
            stretches = [measure.Stretch(piece=r.piece, start=r.start, to=r.to) for r in part.answer.regions]
            structures = list(part.answer.structures)
            what = "the answer"
        elif isinstance(part, DamageSlider):
            stretches = [measure.Stretch(piece=part.track.piece, start=part.track.start, to=part.track.to)]
            what = "the slider's track"
        elif isinstance(part, Pulse):
            if part.to is not None:
                stretches = measure.route(self.region, part.start.piece, part.start.at, part.to.piece, part.to.at).segments
            else:
                stretches = measure.beyond(self.region, part.start.piece, part.start.at).stretches
            stretches = [s for s in stretches if s.to > s.start]
            what = "the pulse's route"
        elif isinstance(part, (Demonstration, MultipleChoice)):
            structures = list(part.highlight)  # a question with nothing highlighted needs no particular view
            what = "the highlighted structures"
        if not stretches and not structures:
            return part, []
        need = MUST_SEE[part.kind]
        given = part.view.side
        if given is not None:
            seen = measure.what_hides(self.region, stretches=stretches, structures=structures, look_at=part.view.look_at, hidden=part.hide, sides=[given])
            if seen.sides[0].visible >= need:
                return part, []
        choice = measure.choose_view(self.region, need, stretches=stretches, structures=structures, look_at=part.view.look_at, hidden=part.hide, prefer=given)
        if choice.side is None:
            best = choice.sides[0]
            stuck = ", ".join(best.still_in_front) or "nothing that may be hidden"
            return part, [
                f"part.view: {what} can't be seen well enough from any side ({need:.0%} must show). "
                f"The best is the {best.side}, showing {best.visible:.0%} even after hiding {', '.join(best.added) or 'nothing'}. "
                f"Still in front: {stuck}, which is part of what the part is about and so is never hidden. Make the subject smaller: fewer structures, or a stretch of a vessel instead of the whole of it."
            ]
        log.info("%s: view chosen by the code: %s%s, hiding %s (%.0f%% shows)", part.id, choice.side, f" (asked for {given})" if given and given != choice.side else "", choice.added or "nothing more", 100 * choice.visible)
        settled = part.model_copy(update={"view": part.view.model_copy(update={"side": choice.side}), "hide": choice.hide})
        return settled, []

    # Talking with the student mid-session

    def chat(self, brief: Brief, text: str, selected: list[str], on_screen: str | None, on_step: StepAsked | None = None) -> ChatAnswer:
        """Answer what the student said during the session, and change the rest of the plan if that is called for.

        `selected` is what they have selected on the model; `on_screen` the title of the part they are on;
        `on_step` the step of its animation they asked from, when they sent it with the question.
        Does not record the exchange in the brief; the caller does, once it has been accepted.
        """
        context = []
        if on_screen:
            context.append(f'They are on the part "{on_screen}".')
        if on_step:
            notes = " ".join(on_step.notes)
            context.append(
                f'They are asking from step {on_step.number} of {on_step.of} of its animation, "{on_step.title}". '
                f"Beside that step they read: {notes} "
                "If their question is about what the animation is showing (\"why does it go that way\", \"what just happened\"), answer it for this step."
            )
        if selected:
            context.append("They have selected on the model: " + ", ".join(f"{self.region.name_of(i)} ({i})" for i in selected) + ".")
        task = (
            f"{self._background(brief)}\n\n"
            + (" ".join(context) + "\n" if context else "")
            + f"The student says: {text}\n\n"
            "Answer them with answer_student, briefly and in plain words. Look things up first; every statement says where it comes from, as in a part, and what no text says you may answer from your own knowledge. "
            "If they point at something (\"this\", \"here\"), they mean what they have selected. "
            "Select structures with point_to when it helps them see what you mean. "
            "If they ask to go another way (another topic, more practice, skip ahead, something easier), or their question shows the plan no longer fits, "
            "give new_plan: it replaces every part they have not been given yet. Otherwise leave the plan alone. "
            "If there is no plan yet, they are exploring the model: give new_plan only when they ask to be taught, prepared or quizzed."
        )
        return self._work(task, ANSWER_STUDENT_TOOL, lambda raw: self._accept_answer(brief, raw), stage="chat", brief=brief, doing="Answering you")

    def _accept_answer(self, brief: Brief, raw: dict) -> ChatAnswer:
        """Check an answer to the student: its statements' sources, what it points to, and any new plan."""
        changes = sum(1 for turn in brief.conversation if turn.who == "student")
        problems: list[str] = []
        drafts = raw.get("statements")
        if not isinstance(drafts, list) or not 1 <= len(drafts) <= 4:
            raise _Rejected(["statements: give one to four"])
        found: list[Checked] = []
        checked = self._with_sources(brief, drafts, "statements", problems, found)
        statements: list[Statement] = []
        for index, draft in enumerate(checked):
            try:
                statements.append(Statement.model_validate(draft))
            except ValidationError:
                problems.append(f"statements[{index}]: needs non-empty text and a source")
        point_to = [str(i) for i in raw.get("point_to") or []]
        problems += [f'point_to: "{i}" is not a structure on this model' for i in point_to if i not in self.region.structures]
        new_plan = None
        if raw.get("new_plan"):
            taken = {item.part_id for item in brief.plan}
            new_plan, plan_problems = _read_parts(raw["new_plan"], lambda index, title: f"c{changes + 1}-{index + 1}-{_slug(title)}", brief.plan_size()[1])
            self._with_planned_evidence(brief, new_plan, raw["new_plan"])
            problems += plan_problems
            problems += [f"new_plan: part id {item.part_id} is already used" for item in new_plan if item.part_id in taken]
        if problems:
            raise _Rejected(problems)
        self._note(brief, found)
        return ChatAnswer(statements=statements, point_to=point_to, new_plan=new_plan)

    # Replanning

    def decide(self, brief: Brief, case: ClickCase | MultipleChoice, answers: Sequence[StudentAnswer]) -> PlannedPart | None:
        """After a case or question the student got wrong at least once: carry on, or put one extra part first. Returns the extra part, if any."""
        tries = []
        for answer in answers:
            outcome = "correct" if answer.correct else "wrong"
            if isinstance(answer, ChoiceAnswer):
                picked = case.options[answer.choice].text if isinstance(case, MultipleChoice) and answer.choice < len(case.options) else f"option {answer.choice}"
                tries.append(f"- try {answer.attempt}: picked \"{picked}\"; {outcome}")
            else:
                where = f"{answer.piece} at {answer.at:.4f} m" if answer.piece is not None and answer.at is not None else "not on a vessel"
                tries.append(f"- try {answer.attempt}: {self.region.name_of(answer.structure_id)} ({where}); {outcome}")
        if isinstance(case, MultipleChoice):
            right = next(option.text for option in case.options if option.correct)
            what = f'the question "{case.title}"'
            asked = (f"Story: {case.story}\n" if case.story else "") + f"Question: {case.question}\n" + f"Answers offered: {'; '.join(option.text for option in case.options)}. Right answer: {right}.\n"
            how = "Their picks"
        else:
            regions = ", ".join(f"{r.piece} from {r.start} to {r.to}" for r in case.answer.regions) or "none"
            what = f'the case "{case.title}"'
            asked = f"Story: {case.story}\nQuestion: {case.question}\nRight answer: regions {regions}; structures {', '.join(case.answer.structures) or 'none'}.\n"
            how = "Their clicks"
        remaining = [item for item in brief.plan if item.part_id not in {part.id for part in brief.built}]
        task = (
            f"{self._background(brief)}\n\n"
            f"The student has just finished {what}.\n"
            f"{asked}"
            f"{how}:\n" + "\n".join(tries) + "\n\n"
            "Still to come: " + (", ".join(f"[{item.kind}] {item.title}" for item in remaining) or "nothing; the summary is next") + "\n\n"
            "Decide what the wrong answers say about what they have not understood. If one extra part before the rest would fix it, such as a demonstration of the point they missed or an easier question, ask for it. "
            "If what is still to come already covers it, or the slip was small, carry on. Answer with decide_next."
        )

        def accept(raw: dict) -> PlannedPart | None:
            if raw.get("action") == "continue":
                return None
            extra = raw.get("part") if isinstance(raw.get("part"), dict) else {}
            if raw.get("action") != "insert" or extra.get("kind") not in SUBMIT_PART_TOOLS or not str(extra.get("title", "")).strip():
                raise _Rejected(['action must be "continue", or "insert" with a part that has a title, a kind and an intent'])
            # The student is waiting mid-session, and an animation takes minutes to build; a plan also holds one at most.
            if extra["kind"] == "code_animation":
                raise _Rejected(["part.kind: an extra part can't be a code_animation, which takes too long to build while the student waits; show the point with a demonstration or a pulse, or ask an easier question"])
            title = str(extra["title"]).strip()
            taken = {item.part_id for item in brief.plan}
            part_id = next(c for c in (f"{EXTRA_PREFIX}{n}-{_slug(title)}" for n in range(1, 99)) if c not in taken)
            intent = f"{str(extra.get('intent', '')).strip()} (Added because: {str(raw.get('reason', '')).strip()})"
            return PlannedPart(part_id, title, extra["kind"], intent, self._planned_evidence(brief, extra))

        return self._work(task, DECIDE_TOOL, accept, stage=f"decide after {case.id}", brief=brief, doing="Deciding what to do about your answers")

    # Closing

    def summarise(self, brief: Brief, answers: Sequence[StudentAnswer]) -> tuple[list[str], list[str]]:
        """What was solid and what was shaky, judged from the parts given and the student's clicks."""
        results = []
        for part in brief.built:
            tries = [a for a in answers if a.part_id == part.id]
            if isinstance(part, (ClickCase, MultipleChoice)):
                outcome = "not answered" if not tries else f"correct on try {tries[-1].attempt}" if tries[-1].correct else f"not solved in {len(tries)} tries"
                results.append(f"- [{part.kind}] {part.title}: {outcome}")
            else:
                results.append(f"- [{part.kind}] {part.title}")
        task = (
            f"{self._background(brief)}\n\nThe session is over. How it went:\n" + "\n".join(results) + "\n\n"
            "Write the closing summary with submit_summary: what was solid and what is worth another look. Short phrases, two or three of each at most. "
            "Base 'worth another look' on what they got wrong; if they got nothing wrong, leave it empty. "
            "Each phrase names a topic and nothing else, with no note on how many tries it took: the student can start a new session on these phrases. "
            "A topic goes in one list, never both."
        )

        def accept(raw: dict) -> tuple[list[str], list[str]]:
            solid = [str(line).strip() for line in raw.get("solid") or [] if str(line).strip()]
            shaky = [str(line).strip() for line in raw.get("shaky") or [] if str(line).strip()]
            if not solid and not shaky:
                raise _Rejected(["give at least one phrase in solid or shaky"])
            both = {_squash(line) for line in solid} & {_squash(line) for line in shaky}
            if both:
                raise _Rejected([f'"{line}" is in both solid and shaky: put each topic in one list' for line in shaky if _squash(line) in both])
            return solid, shaky

        return self._work(task, SUBMIT_SUMMARY_TOOL, accept, stage="summary", brief=brief, doing="Writing your summary")


# Options that only make sense after the others, kept last when the options are shuffled.
_STAYS_LAST = re.compile(r"^(all|none|both|neither) of (the )?(above|these|them)\b", re.IGNORECASE)


def _shuffled(question: MultipleChoice) -> MultipleChoice:
    """The question with its options in a random order. The agent tends to write the right answer first,
    so without this it would nearly always be A. "All of the above" and the like stay at the end."""
    options = list(question.options)
    last = [option for option in options if _STAYS_LAST.match(option.text.strip())]
    rest = [option for option in options if option not in last]
    random.shuffle(rest)
    return question.model_copy(update={"options": rest + last})


def _gives_away(question: MultipleChoice) -> list[str]:
    """Problems if the question or its story contains the words of the right answer, so it answers itself."""
    right = next(option.text for option in question.options if option.correct)
    asked = _squash(f"{question.story or ''} {question.question}")
    if re.search(rf"\b{re.escape(_squash(right))}\b", asked):  # whole words: "LAD" is not in "bladder"
        return [f'part.question: the question or story says "{right}", the right answer, so it gives itself away. Describe it by findings or by where it is instead.']
    return []


def _overlapping_options(question: MultipleChoice) -> list[str]:
    """Problems if one option's words are all inside another's ("Right dominant" and "Right dominant, as it still feeds..."),
    which makes two answers out of one idea and lets a student spend both wrong picks on it."""
    texts = [(option.text, _squash(re.sub(r"[^\w\s]", " ", option.text))) for option in question.options]
    return [
        f'part.options: "{inner}" is inside "{outer}", so they are one answer twice. Make each option a different answer.'
        for inner, inner_words in texts
        for outer, outer_words in texts
        if inner != outer and re.search(rf"\b{re.escape(inner_words)}\b", outer_words)
    ]


def sources_used(parts: list[Part]) -> list[Source]:
    """Every distinct source cited in these parts, in the order first used. Collected by code, not by the agent.

    Atlas sources count as one per page linked: several atlas entries hold the same
    Wikipedia page, and the student sees them named by that page.
    """
    found: dict[str, Source] = {}

    def visit(value: Any) -> None:
        if hasattr(value, "source") and hasattr(value, "text"):
            source = value.source
            key = f"atlas page {source.url}" if source.type == "atlas" and source.url else source.model_dump_json()
            found.setdefault(key, source)
        elif isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, BaseModel):
            for name in type(value).model_fields:
                visit(getattr(value, name))

    visit(parts)
    return list(found.values())
