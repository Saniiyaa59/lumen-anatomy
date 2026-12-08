"""A second reader for code animations: does each step show what its notes say?

The trial (app/trial.py) finds code that stops. It cannot find code that runs and shows
the wrong thing: blood drawn going the wrong way, the oxygen-poor colour on the left side,
dots inside a chamber that was left solid, a step that shows none of what its notes are
about. The agent that wrote the code is a poor judge of that, since it reads its own
intent into it. So a part that passed every other check is read once more here, by a
request to Claude that starts from nothing: it is given the animation's notes and the
trial's record of what the code did, written out as text (app/trace.py), and neither the
code nor the conversation that produced it. It answers with a verdict.

The verdict is held to the record. Each thing the critic finds wrong must quote the
line of the record that shows it, and one whose quote is not in the record is dropped
here, by comparing text: the critic gets no say on what it cannot point to. A verdict
of "wrong" with nothing left standing is a pass.

What the agent does with a verdict is in app/agent.py (`Agent._critique`): a wrong
animation goes back to be fixed, a limited number of times, and new skills are kept only
from one that passed. Nobody is asked anything: every gate is automatic.

A critic that cannot judge (no Node for the trial, Claude unreachable, no verdict in its
reply) says so by returning None, and the part is let through as it was before there was
a critic. Off unless ANIMATION_CRITIC is set (see docs/dev_setup.md).

What it cannot do: see. It reads measurements, so it cannot tell whether an animation
is clear or good to look at, and where structures lie against one another the record may
put a dot in the wrong one. evaluation/critic.py measures how often it is right.
"""

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from app.llm import LLM, LLMError, Usage
from app.region import Region
from app.session_schemas import CodeAnimation
from app.skills import Skill
from app.trace import write_trace
from app.trial import TrialResult, run_trial

log = logging.getLogger("uvicorn.error")

MAX_PROBLEMS = 5  # more than this is a list nobody fixes in one go
MIN_QUOTE_CHARS = 12  # a shorter quote is in every record, and shows nothing

SYSTEM = """\
You check animations for a 3D anatomy tutor before a student is shown them. Each animation plays on a 3D model of the heart and its vessels, in steps. Beside every step the student reads a few notes, and the animation is supposed to show what those notes say.

You cannot see the animation. You are given a written record of a trial run instead: for each step, the notes the student reads, then what the code did, as measured. Nobody wrote the record by hand and it holds no opinions: every line is a measurement. You do not see the code.

Your one question, for every step: does what the code did show what the notes of that step say?

How to read the record
- Colours. Structures are tinted, and dots are drawn, in colours. oxygenRich is for blood that carries oxygen (pulmonary veins, the left atrium and ventricle, the aorta and the arteries from it, the coronary arteries); oxygenPoor for blood that has given it up (the venae cavae, the right atrium and ventricle, the pulmonary trunk and arteries, the cardiac veins). highlight and compare point things out, damage marks what is injured and lost what no longer gets blood. A colour that is "the hue of" one of these, darker or paler, means the same as it.
- Dots stand for moving blood. "Where they are" says which structures the followed dots were in, by share. "They cross: from A into B" says dots went out of A and into B, and is the best evidence of which way the blood is shown going. "Along X: ... toward ..., away from ..." says which way dots run within one vessel. "They stand still" means the dots are drawn but do not move.
- A leaflet or a papillary muscle in "Where they are" means dots are at that valve. "where structures meet" means dots that are in a valve's opening or between two chambers: which of them they are in could not be measured, and that is no fault.
- "Dots, set 1, its blue dots" and "Dots, set 1, its red dots" are the two parts of one set whose dots are coloured differently, such as blue on the right side and red on the left. Each part is described on its own.
- "Seen from" appears only when some dots are hidden by structures that are drawn solid. Dots inside a chamber or behind a wall that was not made see-through or hidden cannot be seen by the student.
- "Changes size" is a structure made to swell and shrink, as a chamber that beats is.
- "the same dots, doing the same, as set N in step K" is a stream that runs on unchanged from an earlier step.
- At most the first eight seconds of a step are played in the trial.

What the record gets wrong
- Where a dot is, is judged from the shapes of the structures, and where two structures lie against each other (the root of the aorta and the left ventricle and atrium, the pulmonary trunk and the right ventricle, a vein where it joins an atrium, two vessels side by side) some dots are put in the neighbour. A small share of dots in a neighbouring structure, or a few crossings into one, is that roughness and no fault of the animation. Judge by the main shares and the main crossings.
- Notes are read by the student while the step plays and may say more than a picture can show. A step need not show every clause of its notes. It must show what the step is about, and must not show the opposite.

Fail an animation only for something the record states plainly:
- Blood shown going the wrong way for what the step's notes say, or the wrong way for the anatomy (out of the heart through a vein, from a ventricle back into its atrium when the notes do not describe that).
- The wrong kind of blood: oxygenRich where the blood is oxygen-poor, or the other way round, on dots or on tints.
- The wrong structure: what the notes of a step are about is neither tinted, labelled, captioned, framed nor reached by dots, while something else is. Or blood is shown flowing where the notes say it is blocked, or through a valve the notes say is shut.
- What the step is about cannot be seen: most of its dots are hidden (the record says so in capitals), or what it labels is behind something drawn solid, or its dots are very small.
- A step that shows nothing at all of what its notes describe: a line of the record starting "Check:" marks a likely one.
- No blood shown where the step is about blood moving: its notes describe blood flowing, filling, draining, being pumped or passing through something, and the record of that step says that no dots are drawn, or that its only dots stand still. Tints, labels and captions show where something is. They do not show blood moving. A step about where a structure lies, what it is called or what it supplies needs no dots, and neither does one whose notes say that the blood is held still.
- Steps whose notes describe a change (a valve opening, a vessel blocked, flow starting or stopping) while the record of that step is the same as the step before in everything that bears on it.

Do not fail an animation for its style, its pace, how much it shows, the wording or the truth of the notes (other checks cover those), or for anything the record cannot tell you. If you are in doubt whether something is wrong, it passes: an animation that is sent back costs a rebuild, and one that is failed wrongly teaches the builder to distrust you.

Answer by calling give_verdict, once. For everything wrong, give the step, what is wrong in one or two plain sentences, the line of the record that shows it (copied exactly: a whole line or a part of one, from this record, not from these instructions), and what to change, in terms of what the animation should show. You do not know the code, so do not name functions."""

SKILLS_NOTE = """\

Reusable functions
The builder may hand in, with the animation, functions it wants to keep for later animations. When some are listed after the record, with those already kept, say in duplicate_skills which new ones do the same job as one already kept, so that a later animation could have called that one instead. Same job means the same thing drawn for the same kind of input; a function that does more, or takes a different kind of input, is not a duplicate. This is apart from the verdict: a duplicate does not make the animation wrong."""

GIVE_VERDICT_TOOL: dict[str, Any] = {
    "name": "give_verdict",
    "description": "Give your verdict on the animation. Call this once, as your whole answer.",
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "description": "One sentence: what the animation shows, and whether that is what its notes say."},
            "passed": {"type": "boolean", "description": "True unless something in `problems` makes the animation wrong to show a student."},
            "problems": {
                "type": "array",
                "description": f"What is wrong, the worst first, at most {MAX_PROBLEMS}. Empty if it passed.",
                "items": {
                    "type": "object",
                    "properties": {
                        "step": {"type": "integer", "description": "The step it is in, counted from 1 as the record counts them. 0 if it is about the animation as a whole."},
                        "problem": {"type": "string", "description": "What is wrong, in one or two plain sentences."},
                        "evidence": {"type": "string", "description": "The line of the record that shows it, or a part of that line, copied exactly."},
                        "fix": {"type": "string", "description": "What the animation should show instead."},
                    },
                    "required": ["step", "problem", "evidence", "fix"],
                },
            },
            "duplicate_skills": {
                "type": "array",
                "description": "Only when new functions are listed: each new one that does the same job as one already kept. Leave out otherwise.",
                "items": {
                    "type": "object",
                    "properties": {"new": {"type": "string"}, "same_as": {"type": "string"}, "why": {"type": "string"}},
                    "required": ["new", "same_as", "why"],
                },
            },
        },
        "required": ["summary", "passed", "problems"],
    },
}


@dataclass
class Problem:
    step: int  # counted from 1; 0 for the animation as a whole
    problem: str
    evidence: str
    fix: str

    def said(self) -> str:
        """As the agent that built the animation is told it."""
        where = f"step {self.step}" if self.step else "the animation as a whole"
        return f'{where}: {self.problem} The record of the trial run says: "{self.evidence}". What it should show: {self.fix}'


@dataclass
class Review:
    """One reading of one animation."""

    passed: bool
    summary: str
    problems: list[Problem]  # those that quote the record
    unfounded: list[str] = field(default_factory=list)  # what the critic said without a line of the record to show for it, dropped
    duplicates: dict[str, str] = field(default_factory=dict)  # new skill to the one on file it repeats
    said_passed: bool = True  # the critic's own word, before the unfounded were dropped
    trace: str = ""
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0

    def as_json(self) -> dict[str, Any]:
        return {
            "passed": self.passed, "said_passed": self.said_passed, "summary": self.summary, "problems": [vars(problem) for problem in self.problems],
            "unfounded": self.unfounded, "duplicates": self.duplicates, "seconds": round(self.seconds, 1), "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
        }  # fmt: skip


def _plain(text: str) -> str:
    """Text as it is compared: one case, one kind of space and quote, nothing round the edges."""
    text = re.sub(r"[“”„]", '"', text).replace("’", "'").replace("…", "...")
    return re.sub(r"\s+", " ", text).strip(" .\"'-").lower()


def quoted_in(evidence: str, trace: str) -> bool:
    """Whether what the critic quotes is in the record. Where it left words out with "...", every piece must be, in order."""
    pieces = [_plain(piece) for piece in evidence.split("...")]
    pieces = [piece for piece in pieces if piece]
    if sum(len(piece) for piece in pieces) < MIN_QUOTE_CHARS:
        return False
    record, start = _plain(trace), 0
    for piece in pieces:
        start = record.find(piece, start)
        if start < 0:
            return False
        start += len(piece)
    return True


def read_verdict(raw: Any, trace: str, steps: int, new: Sequence[str] = (), on_file: Sequence[str] = ()) -> Review | None:
    """The critic's answer as a review, with what it cannot show from the record dropped. None if it is no verdict at all."""
    if not isinstance(raw, dict) or not isinstance(raw.get("passed"), bool):
        return None
    problems: list[Problem] = []
    unfounded: list[str] = []
    for entry in raw.get("problems") if isinstance(raw.get("problems"), list) else []:
        if not isinstance(entry, dict) or not str(entry.get("problem") or "").strip():
            continue
        said, evidence = str(entry["problem"]).strip(), str(entry.get("evidence") or "").strip()
        step = entry.get("step") if isinstance(entry.get("step"), int) and not isinstance(entry.get("step"), bool) else 0
        if not quoted_in(evidence, trace):
            unfounded.append(f"{said} (it quoted: {evidence[:200] or 'nothing'})")
        elif len(problems) < MAX_PROBLEMS:
            problems.append(Problem(step if 0 <= step <= steps else 0, said, evidence, str(entry.get("fix") or "").strip()))
    duplicates = {
        str(entry.get("new")): str(entry.get("same_as"))
        for entry in (raw.get("duplicate_skills") if isinstance(raw.get("duplicate_skills"), list) else [])
        if isinstance(entry, dict) and entry.get("new") in new and entry.get("same_as") in on_file
    }
    # Wrong only with something to show for it. "Passed" with problems listed is the critic's own call, and stands.
    passed = raw["passed"] or not problems
    return Review(passed, str(raw.get("summary") or "").strip(), [] if raw["passed"] else problems, unfounded, duplicates, said_passed=raw["passed"], trace=trace)


def _about_skills(new: Sequence[Skill], on_file: Sequence[Skill]) -> str:
    def lines(skills: Sequence[Skill]) -> str:
        return "\n".join(f"  - {skill.signature()}: {skill.description}" for skill in skills)

    return f"\n\nNew functions handed in with this animation:\n{lines(new)}\n\nFunctions already kept:\n{lines(on_file)}"


class Critic:
    """Reads animations for the agent. `llm` is its own line to Claude: the same model as the agent's unless CRITIC_MODEL names another."""

    def __init__(self, llm: LLM, trial: Callable[..., TrialResult | None] = run_trial):
        self.llm = llm
        self.trial = trial  # runs the animation and writes down what it did; tests pass a stand-in

    def judge(
        self, part: CodeAnimation, region: Region, intent: str = "", new_skills: Sequence[Skill] = (), on_file: Sequence[Skill] = (), usage: Usage | None = None
    ) -> Review | None:
        """Try the animation, write down what it did, and ask whether that is what its notes say. None if that could not be done.

        `usage` is where the request is counted: the session's, when the agent asks.
        """
        result = self.trial(part.code, [step.seconds for step in part.steps], region, [skill.model_dump() for skill in part.skills], trace=True)
        if result is None or result.trace is None:
            return None
        return self.read(write_trace(part, result, region, intent), len(part.steps), new_skills, on_file, usage)

    def read(self, trace: str, steps: int, new_skills: Sequence[Skill] = (), on_file: Sequence[Skill] = (), usage: Usage | None = None) -> Review | None:
        """Ask for a verdict on a record that is already written. None if Claude could not be asked or gave none."""
        usage = usage or Usage()
        compare = bool(new_skills and on_file)
        system = SYSTEM + (SKILLS_NOTE if compare else "")
        messages: list[dict] = [{"role": "user", "content": f"The record of the trial run:\n\n{trace}{_about_skills(new_skills, on_file) if compare else ''}"}]
        started = time.monotonic()
        spent_in = spent_out = 0
        for _ in range(2):  # asked once more if it answers in prose
            asked = time.monotonic()
            try:
                response = self.llm.ask(system=system, messages=messages, tools=[GIVE_VERDICT_TOOL])
            except LLMError as error:
                if error.usage is not None:
                    usage.add(error.usage, time.monotonic() - asked)
                log.warning("The critic could not be asked, so the animation was not read by it: %s", error)
                return None
            used = getattr(response, "usage", None)
            usage.add(used, time.monotonic() - asked)
            spent_in += sum(getattr(used, name, 0) or 0 for name in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            spent_out += getattr(used, "output_tokens", 0) or 0
            call = next((block for block in response.content if block.type == "tool_use" and block.name == GIVE_VERDICT_TOOL["name"]), None)
            review = read_verdict(call.input, trace, steps, [skill.name for skill in new_skills], [skill.name for skill in on_file]) if call is not None else None
            if review is not None:
                review.seconds, review.input_tokens, review.output_tokens = time.monotonic() - started, spent_in, spent_out
                return review
            messages += [{"role": "assistant", "content": response.content}]
            if call is not None:
                messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": call.id, "content": "That is not a verdict: `passed` must be true or false. Call give_verdict again.", "is_error": True}]})
            else:
                messages.append({"role": "user", "content": "Answer by calling give_verdict."})
        log.warning("The critic gave no verdict in two replies, so the animation was not read by it.")
        return None
