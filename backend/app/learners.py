"""What the tutor remembers about a student from one session to the next.

A browser makes up a learner id once and sends it when it starts a session (see
frontend/src/learner.ts). Under that id the store keeps:

  - misses: each case or question the student got wrong at least once, with what
    they picked and what the answer was, newest first;
  - topics: what each summary called solid or worth another look, the latest
    verdict winning;
  - how many sessions they have started.

It is filled by plain code from the answers the browser sends and the summaries
the agent writes, never by the agent itself, and is read by the agent as part of
a new session's background (Brief.history), so a new plan can aim at old mistakes.
The text is taken once, when a session starts, so it stays the same for every
request of that session and the cached prompt stays valid.

Nothing here names the student: the id is random and lives in one browser.
"""

import re
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from fastapi import APIRouter, HTTPException

from app.region import Region
from app.session_schemas import LEARNER_ID, ChoiceAnswer, ClickAnswer, ClickCase, MultipleChoice, StudentAnswer
from app.store import get_store

TABLE = "learners"
MAX_MISSES = 30  # kept per learner, newest first
MAX_TOPICS = 24
MAX_QUESTION_CHARS = 240
SHOWN_MISSES = 8  # given to the agent; more is noise in every prompt of the session

# Answers from two sessions of one learner may arrive at once; each change is load, change, save.
_changing = threading.Lock()

router = APIRouter(prefix="/api/learners", tags=["learners"])


@dataclass
class Miss:
    """A case or question the student got wrong at least once."""

    when: float
    session_id: str
    part_id: str
    request: str  # what the session was for
    title: str
    question: str
    picked: list[str]  # each wrong pick or click, in order
    right: str  # the answer, in words
    solved: bool = False  # whether they got there in the end
    kind: str = "multiple_choice"  # click_case or multiple_choice; misses kept before this was recorded were all questions or cases, and say nothing


@dataclass
class Topic:
    name: str
    status: Literal["solid", "shaky"]
    when: float


@dataclass
class LearnerMemory:
    sessions: int = 0
    misses: list[Miss] = field(default_factory=list)
    topics: list[Topic] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "LearnerMemory":
        return cls(
            sessions=data.get("sessions", 0),
            misses=[Miss(**miss) for miss in data.get("misses", [])],
            topics=[Topic(**topic) for topic in data.get("topics", [])],
        )

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def is_empty(self) -> bool:
        return not self.misses and not self.topics

    # Filling it

    def answered(self, session_id: str, request: str, part: ClickCase | MultipleChoice, answer: StudentAnswer, region: Region, now: float | None = None) -> None:
        """Note one answer. A wrong one starts or adds to the part's miss; a right one after wrong ones marks it solved."""
        now = time.time() if now is None else now
        miss = next((m for m in self.misses if m.session_id == session_id and m.part_id == part.id), None)
        if answer.correct:
            if miss is not None:
                miss.solved, miss.when = True, now
            return
        picked = _picked(part, answer, region)
        if miss is None:
            question = f"{part.story} {part.question}" if part.story else part.question
            if len(question) > MAX_QUESTION_CHARS:  # a long patient story; the agent needs the gist, not all of it
                question = question[: MAX_QUESTION_CHARS - 3].rstrip() + "..."
            miss = Miss(when=now, session_id=session_id, part_id=part.id, request=request, title=part.title, question=question, picked=[], right=_right(part, region), kind=part.kind)
            self.misses.insert(0, miss)
            del self.misses[MAX_MISSES:]
        miss.picked.append(picked)
        miss.when = now

    def summarised(self, solid: list[str], shaky: list[str], now: float | None = None) -> None:
        """Note a session's verdicts. A topic named again takes its latest verdict."""
        now = time.time() if now is None else now
        for status, names in (("shaky", shaky), ("solid", solid)):
            for name in names:
                self.topics = [topic for topic in self.topics if _same(topic.name) != _same(name)]
                self.topics.insert(0, Topic(name=name, status=status, when=now))
        del self.topics[MAX_TOPICS:]

    # Reading it

    def describe(self, now: float | None = None) -> str:
        """What the agent should know, as text for a task. Empty when there is nothing."""
        if self.is_empty():
            return ""
        now = time.time() if now is None else now
        lines = [f"This student has used Lumen before ({self.sessions} earlier session{'s' if self.sessions != 1 else ''})."]
        shaky = [topic.name for topic in self.topics if topic.status == "shaky"]
        solid = [topic.name for topic in self.topics if topic.status == "solid"]
        if shaky:
            lines.append("Worth another look, from earlier summaries: " + "; ".join(shaky) + ".")
        if solid:
            lines.append("Solid, from earlier summaries: " + "; ".join(solid) + ".")
        if self.misses:
            lines.append("Their most recent mistakes, newest first:")
            for miss in self.misses[:SHOWN_MISSES]:
                outcome = "got it in the end" if miss.solved else "never got it"
                picks = "; ".join(f'"{p}"' for p in miss.picked)
                lines.append(f'- {_ago(now - miss.when)}, "{miss.title}" ({miss.question}): picked {picks}. The answer: {miss.right}. They {outcome}.')
        return "\n".join(lines)


def _same(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _ago(seconds: float) -> str:
    days = int(seconds // 86400)
    if days < 1:
        return "earlier today"
    return "yesterday" if days == 1 else f"{days} days ago"


def _mm(metres: float) -> int:
    return round(metres * 1000)


def _picked(part: ClickCase | MultipleChoice, answer: StudentAnswer, region: Region) -> str:
    if isinstance(answer, ChoiceAnswer) and isinstance(part, MultipleChoice):
        return part.options[answer.choice].text if answer.choice < len(part.options) else f"option {answer.choice + 1}"
    if isinstance(answer, ClickAnswer):
        where = region.name_of(answer.structure_id)
        if answer.piece is not None and answer.at is not None and answer.piece in region.pieces:
            vessel = region.vessel_of(answer.piece)
            where += f", about {_mm(answer.at)} mm along {'it' if vessel == answer.structure_id else region.name_of(vessel)}"
        return where
    return "an answer of the wrong kind"


def _right(part: ClickCase | MultipleChoice, region: Region) -> str:
    if isinstance(part, MultipleChoice):
        return next(option.text for option in part.options if option.correct)
    places = [f"{region.name_of(region.vessel_of(r.piece)) if r.piece in region.pieces else r.piece}, {_mm(r.start)} to {_mm(r.to)} mm along it" for r in part.answer.regions]
    places += [region.name_of(structure_id) for structure_id in part.answer.structures]
    return " or ".join(places) or "a place on the model"


# Keeping it


def load(learner_id: str) -> LearnerMemory:
    data = get_store().load(learner_id, table=TABLE)
    return LearnerMemory.from_json(data) if data else LearnerMemory()


def change(learner_id: str, how: Any) -> LearnerMemory:
    """Load a learner's memory, apply `how` to it, and save it, with no other change in between."""
    with _changing:
        memory = load(learner_id)
        how(memory)
        get_store().save(learner_id, memory.to_json(), table=TABLE)
        return memory


def _checked(learner_id: str) -> str:
    if not re.match(LEARNER_ID, learner_id):
        raise HTTPException(status_code=422, detail="not a learner id")
    return learner_id


@router.get("/{learner_id}")
def what_is_remembered(learner_id: str) -> dict[str, Any]:
    """Everything kept about this learner, and the text the agent is given at the start of a session."""
    memory = load(_checked(learner_id))
    return {**memory.to_json(), "told_to_tutor": memory.describe()}


@router.delete("/{learner_id}", status_code=204)
def forget(learner_id: str) -> None:
    """Forget everything kept about this learner. Their past sessions stay, but the tutor no longer reads them."""
    get_store().delete(_checked(learner_id), table=TABLE)
