"""Study sessions: start one, get its parts one at a time, send answers, finish.

A session's parts come from one of two places, chosen by SESSION_SOURCE in .env:

  sample  The hand-written sample in assets/fixtures/sessions/, handed out part
          by part. Costs nothing and needs no key. This is the default.
  agent   Built for this student by the session agent (app/agent.py), which
          calls Claude. Each session costs money.

The requests and replies are the same either way, so the browser cannot tell
the difference except by what the session says.

Every session is saved to the store (app/store.py) after each request that
changes it, and loaded from there when it isn't in memory, so a session survives
a restart and can be picked up the next day. Parts that were being built ahead
of the student are not saved; they are built again when needed.

A session left alone is let go of from memory (see _let_go_of_idle), so a
backend that runs for weeks holds only the sessions in use. The text of the
notes' pages is saved once, in its own row, not with every save of the session.
"""

import base64
import binascii
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from typing import Any, Protocol
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import TypeAdapter

from app import access, learners
from app.agent import EXTRA_PREFIX, PART_ADAPTER, Agent, AgentError, Brief, ChatAnswer, Checked, NoteFact, PlannedPart, Question, StepAsked, Turn, sources_used
from app.articles import get_articles
from app.config import REPO_ROOT, settings
from app.llm import ClaudeLLM, LLMError, Usage
from app.notes import read_pages
from app.progress import Progress
from app.region import get_region
from app.store import get_store
from app.session_schemas import (
    SESSION_FORMAT,
    AnswerReply,
    ChatReply,
    ChatRequest,
    ChoiceAnswer,
    ClickCase,
    CodeAnimation,
    MultipleChoice,
    NextReply,
    NextRequest,
    PendingReply,
    OpeningAnswer,
    Part,
    PlanItem,
    ProgressReply,
    Question as QuestionReply,
    RecordedSession,
    RepairReply,
    RepairRequest,
    ReplyRequest,
    Scope,
    SessionStart,
    SessionState,
    StartRequest,
    StudentAnswer,
    Summary,
    TutorQuestion,
)

ANSWER_ADAPTER: TypeAdapter[StudentAnswer] = TypeAdapter(StudentAnswer)

SAMPLE_PATH = REPO_ROOT / "assets" / "fixtures" / "sessions" / "coronary_arteries.json"

MAX_NOTES_BYTES = 20 * 1024 * 1024

router = APIRouter(prefix="/api/sessions", tags=["sessions"])

# Shown in the terminal the backend runs in, next to uvicorn's own lines.
log = logging.getLogger("uvicorn.error")

# Parts are built ahead of the student on these threads.
_builders = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lumen-build")
# Wait for parts on behalf of browsers that poll. They mostly sleep, so there can be many.
_waiters = ThreadPoolExecutor(max_workers=32, thread_name_prefix="lumen-wait")
POLL_SECONDS = 20  # how long a polling browser's request is kept open
# Parts built ahead of the student, side by side. Two keeps the next one ready even when
# the student moves on quickly. Parts built at the same time can't see each other's wording,
# and a plan changed in chat wastes what was built for it, so it is not more.
BUILD_AHEAD = 2
# Quiz questions are answered quickly, so a quiz session builds one more part ahead.
BUILD_AHEAD_BY_MODE = {"quiz": 3}
# Parts the agent may add after wrong answers, in one session. With no limit, a student
# who guesses through the options gets a part added after nearly every question.
MAX_EXTRAS = 2
# Wrong picks on a multiple-choice question before the browser shows its answer, or fewer
# if a wrong pick leaves only one option. Kept in step with MAX_WRONG_PICKS in frontend/src/session/player.ts.
MAX_WRONG_PICKS = 2


def _finished(part: ClickCase | MultipleChoice, tries: list[StudentAnswer]) -> bool:
    """Whether the student is done with a case or question: answered right, or the browser has shown a question's answer."""
    if not tries:
        return False
    if tries[-1].correct:
        return True
    wrong = sum(1 for answer in tries if not answer.correct)
    return isinstance(part, MultipleChoice) and (wrong >= MAX_WRONG_PICKS or len(part.options) - wrong <= 1)


class Tutor(Protocol):
    """Where a session's parts come from."""

    name: str

    def plan(self) -> list[PlanItem]: ...
    def answered(self, answers: list[StudentAnswer]) -> None: ...
    def next_part(self, answers: list[StudentAnswer]) -> Part | None: ...
    def summary(self, answers: list[StudentAnswer]) -> Summary: ...


class SampleTutor:
    """Hands out the hand-written sample, whatever was asked."""

    name = "sample"

    def __init__(self, script: RecordedSession):
        self.script = script
        self.sent = 0

    def plan(self) -> list[PlanItem]:
        return self.script.plan

    def answered(self, answers: list[StudentAnswer]) -> None:
        """Nothing to do: these parts don't change with the answers."""

    def next_part(self, answers: list[StudentAnswer]) -> Part | None:
        if self.sent >= len(self.script.parts):
            return None
        self.sent += 1
        return self.script.parts[self.sent - 1]

    def summary(self, answers: list[StudentAnswer]) -> Summary:
        return self.script.summary


class ExploreOnlyTutor:
    """A session for clicking around the model with the tutor switched off: no parts, and no answers."""

    name = "sample"

    def plan(self) -> list[PlanItem]:
        return []

    def answered(self, answers: list[StudentAnswer]) -> None:
        """Nothing to do: these parts don't change with the answers."""

    def next_part(self, answers: list[StudentAnswer]) -> Part | None:
        return None

    def summary(self, answers: list[StudentAnswer]) -> Summary:
        return Summary(solid=[], shaky=[], sources=[])


class AgentTutor:
    """Parts built by the session agent, the next BUILD_AHEAD of them side by side while the student works on the one before."""

    name = "agent"

    def __init__(self, agent: Agent, brief: Brief):
        self.agent = agent
        self.brief = brief
        self.building: dict[str, Future[Part]] = {}
        self.replanned: set[str] = set()  # cases whose answers have already been looked at
        # Decisions started as soon as a case or question was solved after a wrong try, by part id.
        # Each gives the extra part the agent asked for, already built (or why it could not be), or None to carry on.
        self.deciding: dict[str, Future[tuple[PlannedPart, Part | AgentError] | None]] = {}
        self.dropped: list[str] = []  # parts given up on, with the reason
        self.repaired: set[str] = set()  # animations already rewritten once after stopping in the browser

    def plan(self) -> list[PlanItem]:
        return [PlanItem(part_id=item.part_id, title=item.title, kind=item.kind) for item in self.brief.plan]

    def prepare(self, index: int) -> None:
        """Start building the parts at this place in the plan and the BUILD_AHEAD - 1 after it, unless they are already under way."""
        ahead = BUILD_AHEAD_BY_MODE.get(self.brief.mode, BUILD_AHEAD)
        for item in self.brief.plan[index : index + ahead]:
            if item.part_id not in self.building:
                self.building[item.part_id] = _builders.submit(self.agent.build, self.brief, item)

    def _may_add_after(self, part: Part) -> bool:
        """Whether the agent may add a part after this one: never after a part it added, and at most MAX_EXTRAS in a session."""
        added = sum(1 for item in self.brief.plan if item.part_id.startswith(EXTRA_PREFIX))
        return not part.id.startswith(EXTRA_PREFIX) and added < MAX_EXTRAS

    def _decide_and_build(self, part: ClickCase | MultipleChoice, tries: list[StudentAnswer]) -> tuple[PlannedPart, Part | AgentError] | None:
        """Ask the agent whether to add a part after this one and, if it wants one, build it."""
        extra = self.agent.decide(self.brief, part, tries)
        if extra is None:
            return None
        try:
            return extra, self.agent.build(self.brief, extra)
        except AgentError as error:
            return extra, error

    def answered(self, answers: list[StudentAnswer]) -> None:
        """Called after each answer. Once the student is done with the part on screen after a wrong try, start deciding what comes next.

        Done means answered right, or a question whose answer the browser has shown
        after too many wrong picks. The decision, and building any extra part, then run
        on a builder thread while the student reads the feedback, instead of after they
        press Next. A case whose answer they asked to see, or a skipped part, is decided
        when Next is pressed: the browser doesn't report those.
        """
        last = self.brief.built[-1] if self.brief.built else None
        if not isinstance(last, (ClickCase, MultipleChoice)) or last.id in self.replanned or last.id in self.deciding or not self._may_add_after(last):
            return
        tries = [answer for answer in answers if answer.part_id == last.id]
        # After the plan's last part too: the browser asks for one more part before the summary
        # when the last was answered wrong at least once (advance in frontend/src/session/live.ts).
        if _finished(last, tries) and any(not answer.correct for answer in tries):
            self.deciding[last.id] = _builders.submit(self._decide_and_build, last, tries)

    def next_part(self, answers: list[StudentAnswer]) -> Part | None:
        given = len(self.brief.built)
        last = self.brief.built[-1] if self.brief.built else None
        # After a case or question the student got wrong, the agent may put one extra part before the rest.
        if isinstance(last, (ClickCase, MultipleChoice)) and last.id not in self.replanned:
            tries = [answer for answer in answers if answer.part_id == last.id]
            started = self.deciding.pop(last.id, None)
            # A decision that fails (the connection to Claude dropped, say) raises here and the
            # part is not marked as decided, so the student's next press of Next decides again
            # instead of skipping straight past what they got wrong.
            if started is not None:
                decided = started.result()
            elif any(not answer.correct for answer in tries) and self._may_add_after(last):
                decided = self._decide_and_build(last, tries)
            else:
                decided = None
            self.replanned.add(last.id)
            if decided is not None:
                extra, built = decided
                self.brief.plan.insert(given, extra)
                ready: Future[Part] = Future()
                if isinstance(built, AgentError):
                    ready.set_exception(built)
                else:
                    ready.set_result(built)
                self.building[extra.part_id] = ready
        while given < len(self.brief.plan):
            item = self.brief.plan[given]
            self.prepare(given)
            try:
                part = self.building.pop(item.part_id).result()
            except AgentError as error:
                # A part that never passed its checks is left out; the session goes on without it.
                self.dropped.append(f"{item.title}: {error.problems[0]}")
                self.brief.plan.pop(given)
                continue
            self.brief.built.append(part)
            self.prepare(given + 1)
            return part
        return None

    def chat(self, text: str, selected: list[str], part_id: str | None, step: int | None = None) -> tuple[ChatAnswer, bool]:
        """Answer the student, and swap in a new rest of the plan if the agent gave one. Returns the answer and whether the plan changed.

        `step` is the step of the code animation on screen that the question is about; a step the part doesn't have is ignored.
        """
        part = next((part for part in self.brief.built if part.id == part_id), None)
        on_step = None
        if isinstance(part, CodeAnimation) and step is not None and step < len(part.steps):
            shown = part.steps[step]
            on_step = StepAsked(number=step + 1, of=len(part.steps), title=shown.title, notes=[statement.text for statement in shown.statements])
        answer = self.agent.chat(self.brief, text, selected, part.title if part else None, on_step)
        said = " ".join(statement.text for statement in answer.statements)
        self.brief.conversation += [Turn("student", text), Turn("tutor", said)]
        if answer.new_plan is None:
            return answer, False
        given = len(self.brief.built)
        for item in self.brief.plan[given:]:
            # Parts being built for the old plan are no longer wanted. One already running finishes and is ignored.
            future = self.building.pop(item.part_id, None)
            if future is not None:
                future.cancel()
        self.brief.plan[given:] = answer.new_plan
        self.prepare(given)
        return answer, True

    def repair(self, part_id: str, error: str) -> Part | None:
        """Rewrite an animation that stopped in the browser. None if it is not one the student has, or it has had its one go."""
        index = next((i for i, part in enumerate(self.brief.built) if part.id == part_id), None)
        if index is None or not isinstance(self.brief.built[index], CodeAnimation) or part_id in self.repaired:
            return None
        self.repaired.add(part_id)  # before the work: a fix that fails is not tried again either
        fixed = self.agent.repair(self.brief, self.brief.built[index], error)
        self.brief.built[index] = fixed
        return fixed

    def summary(self, answers: list[StudentAnswer]) -> Summary:
        solid, shaky = self.agent.summarise(self.brief, answers)
        return Summary(solid=solid, shaky=shaky, sources=sources_used(self.brief.built))


@dataclass
class Session:
    """Everything the backend remembers about one student's run."""

    request: str
    tutor: Tutor
    usage: Usage
    notes_name: str | None = None
    notes_bytes: int = 0  # the PDF itself is not kept: the facts read from it and each page's text are in the brief
    sent: list[Part] = field(default_factory=list)
    finished: bool = False
    # Set while the tutor waits for the student to answer a question; there is no plan until then.
    question: Question | None = None
    answers: list[StudentAnswer] = field(default_factory=list)
    summary: Summary | None = None
    learner_id: str | None = None  # whose memory this session's answers and summary go into (app/learners.py)
    touched: float = field(default_factory=time.monotonic)  # when a request last found it, for letting go of idle sessions
    # One request at a time per session: building and replanning change its state.
    lock: threading.Lock = field(default_factory=threading.Lock)
    # The next part being waited for on behalf of a browser that polls, by how many parts it has (next_part).
    fetching: dict[int, "Future[NextReply]"] = field(default_factory=dict)


# Sessions in use, so each request needn't read the store. Every one is also saved there.
# Least recently used first.
_sessions: OrderedDict[str, Session] = OrderedDict()
_loading = threading.Lock()  # so two requests can't load the same session twice, and none is let go of while it is found

# A session nobody has asked about for this long is let go of from memory; the next request loads it from the store.
IDLE_SECONDS = 30 * 60
# Unless it holds parts built ahead that the student hasn't had yet: those would cost money to build again.
IDLE_WITH_PARTS_SECONDS = 6 * 60 * 60
# Past this many in memory, the least recently used are let go of whatever their age, unless something is running for them.
MAX_IN_MEMORY = 100


@lru_cache
def load_sample() -> RecordedSession:
    """Load and check the sample session, so it can't drift from the models."""
    return RecordedSession.model_validate_json(SAMPLE_PATH.read_text(encoding="utf-8"))


# What each session's agent is doing, by session id, and by the key a browser sent with
# POST /api/sessions while that request is running (the session has no id the browser knows yet).
_progress: dict[str, Progress] = {}


def make_agent(usage: Usage) -> Agent:
    """The agent for a new session. Tests replace this to supply scripted replies."""
    return Agent(ClaudeLLM(), get_region(), get_articles(), usage)


def _running(session: Session) -> bool:
    """Whether a request or a builder thread is working on this session now."""
    if session.lock.locked():
        return True
    tutor = session.tutor
    return isinstance(tutor, AgentTutor) and any(not future.done() for future in [*tutor.building.values(), *tutor.deciding.values()])


def _holds_parts(session: Session) -> bool:
    """Whether it holds work done ahead of the student (parts built, a decision made) that isn't saved."""
    tutor = session.tutor
    return not session.finished and isinstance(tutor, AgentTutor) and bool(tutor.building or tutor.deciding)


def _let_go_of_idle(now: float, keep: str | None = None) -> list[str]:
    """Drop sessions left alone from memory, with what the tutor was doing for them. Call with _loading held.

    Every session is in the store already, so nothing is lost but work done ahead
    of the student, which is why a session holding some is kept longer. One that
    something is running for is never dropped, nor `keep`: the one a request has just
    found, whose lock it hasn't taken yet. Returns the ids let go of.
    """
    dropped = []
    for session_id, session in list(_sessions.items()):  # least recently used first
        idle = now - session.touched
        too_many = len(_sessions) > MAX_IN_MEMORY
        limit = IDLE_WITH_PARTS_SECONDS if _holds_parts(session) else IDLE_SECONDS
        if session_id != keep and (too_many or idle > limit) and not _running(session):
            del _sessions[session_id]
            _progress.pop(session_id, None)
            dropped.append(session_id)
    if dropped:
        log.info("Let go of %d idle session(s) from memory; %d still held", len(dropped), len(_sessions))
    return dropped


def _hold(session_id: str, session: Session) -> Session:
    """Keep a session in memory as the most recently used. Call with _loading held."""
    session.touched = time.monotonic()
    _sessions[session_id] = session
    _sessions.move_to_end(session_id)
    _let_go_of_idle(session.touched, keep=session_id)
    return session


def _find(session_id: str) -> Session:
    """The session with this id: from memory, or else from the store."""
    with _loading:
        if session_id in _sessions:
            return _hold(session_id, _sessions[session_id])
        data = get_store().load(session_id)
        if data is not None:
            try:
                session = _restore(session_id, data)
                tutor = session.tutor
                if isinstance(tutor, AgentTutor):
                    _progress[session_id] = tutor.agent.progress
                return _hold(session_id, session)
            except Exception:
                log.exception("Session %s was saved but could not be loaded", session_id)
                raise HTTPException(status_code=410, detail="This session was saved by an older version of Lumen and can't be reopened. Start a new one.") from None
    raise HTTPException(
        status_code=404, detail=f"No such session. Sessions are kept for {settings.session_days:g} days after they were last used."
    )


# Saving and loading. The format is plain JSON; bump SAVE_VERSION when it changes in a way old rows can't be read.

SAVE_VERSION = 1


def _dump_brief(brief: Brief) -> dict[str, Any]:
    return {
        "request": brief.request,
        "facts": [asdict(fact) for fact in brief.facts],
        "notes_file": brief.notes_file,
        # The pages' text is saved once, in the store's notes table (_keep_pages), not here with every save.
        "conversation": [asdict(turn) for turn in brief.conversation],
        "scope": brief.scope.model_dump() if brief.scope else None,
        "plan": [asdict(item) for item in brief.plan],
        "built": [part.model_dump(mode="json", by_alias=True) for part in brief.built],
        "history": brief.history,
        "notebook": [asdict(checked) for checked in brief.notebook],
        "mode": brief.mode,
        "length": brief.length,
        "selected": brief.selected,
    }


def _restore_brief(session_id: str, data: dict[str, Any]) -> Brief:
    if "pages" in data:
        pages = data["pages"]  # saved with the session, before pages had a row of their own
    else:
        kept = get_store().load(session_id, table="notes")
        pages = kept["pages"] if kept else []
    return Brief(
        request=data["request"],
        facts=[NoteFact(**fact) for fact in data["facts"]],
        notes_file=data.get("notes_file"),  # sessions saved before notes were kept page by page have neither
        pages=pages,
        conversation=[Turn(**turn) for turn in data["conversation"]],
        scope=Scope.model_validate(data["scope"]) if data["scope"] else None,
        plan=[PlannedPart.from_json(item) for item in data["plan"]],
        built=[PART_ADAPTER.validate_python(part) for part in data["built"]],
        history=data.get("history", ""),  # sessions saved before the tutor remembered students have none
        notebook=[Checked.from_json(checked) for checked in data.get("notebook", [])],
        mode=data.get("mode", "teach"),  # sessions saved before modes were teach sessions
        length=data.get("length", "standard"),
        selected=data.get("selected", []),  # sessions saved before the selection went with the request have none
    )


def _dump(session: Session) -> dict[str, Any]:
    """Everything needed to carry on with a session later, as plain JSON."""
    tutor = session.tutor
    data: dict[str, Any] = {
        "version": SAVE_VERSION,
        "request": session.request,
        "notes_name": session.notes_name,
        "notes_bytes": session.notes_bytes,
        "sent": [part.model_dump(mode="json", by_alias=True) for part in session.sent],
        "finished": session.finished,
        "question": asdict(session.question) if session.question else None,
        "answers": [answer.model_dump(mode="json") for answer in session.answers],
        "usage": session.usage.snapshot(),
        "summary": session.summary.model_dump(mode="json") if session.summary else None,
        "learner_id": session.learner_id,
    }
    if isinstance(tutor, AgentTutor):
        data["tutor"] = {
            "kind": "agent",
            "brief": _dump_brief(tutor.brief),
            "replanned": sorted(tutor.replanned),
            "dropped": tutor.dropped,
            "repaired": sorted(tutor.repaired),
        }
    elif isinstance(tutor, SampleTutor):
        data["tutor"] = {"kind": "sample", "sent": tutor.sent}
    else:
        data["tutor"] = {"kind": "explore"}
    return data


def _restore(session_id: str, data: dict[str, Any]) -> Session:
    """A session saved with _dump, ready to carry on."""
    if data.get("version") != SAVE_VERSION:
        raise ValueError(f"saved with format version {data.get('version')}, this backend reads {SAVE_VERSION}")
    usage = Usage(**data["usage"])
    saved = data["tutor"]
    tutor: Tutor
    if saved["kind"] == "agent":
        agent_tutor = AgentTutor(make_agent(usage), _restore_brief(session_id, saved["brief"]))
        agent_tutor.replanned = set(saved["replanned"])
        agent_tutor.dropped = list(saved["dropped"])
        agent_tutor.repaired = set(saved.get("repaired", []))  # sessions saved before animations could be repaired have none
        tutor = agent_tutor
    elif saved["kind"] == "sample":
        sample_tutor = SampleTutor(load_sample())
        sample_tutor.sent = saved["sent"]
        tutor = sample_tutor
    else:
        tutor = ExploreOnlyTutor()
    return Session(
        request=data["request"],
        tutor=tutor,
        usage=usage,
        notes_name=data["notes_name"],
        notes_bytes=data["notes_bytes"],
        sent=[PART_ADAPTER.validate_python(part) for part in data["sent"]],
        finished=data["finished"],
        question=Question(**data["question"]) if data["question"] else None,
        answers=[ANSWER_ADAPTER.validate_python(answer) for answer in data["answers"]],
        summary=Summary.model_validate(data["summary"]) if data["summary"] else None,
        learner_id=data.get("learner_id"),
    )


def _save(session_id: str, session: Session) -> None:
    get_store().save(session_id, _dump(session))


def _keep_pages(session_id: str, pages: list[str]) -> None:
    """Save the text of the notes' pages once, apart from the session, which is saved again after every request."""
    if pages:
        get_store().save(session_id, {"pages": pages}, table="notes")


def _remember(session: Session, how: Any) -> None:
    """Change what the tutor remembers about this session's student, if it knows who they are.

    Memory is a help, not part of the session: if it can't be saved, the session goes on.
    """
    if session.learner_id is None:
        return
    try:
        learners.change(session.learner_id, how)
    except Exception:
        log.exception("Could not update what is remembered about learner %s", session.learner_id)


def _read_pdf(data: str) -> bytes:
    """Decode an uploaded PDF, rejecting anything that isn't one."""
    try:
        content = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="notes.data is not valid base64") from None
    if len(content) > MAX_NOTES_BYTES:
        raise HTTPException(status_code=413, detail=f"notes are larger than {MAX_NOTES_BYTES // (1024 * 1024)} MB")
    if not content.startswith(b"%PDF"):
        raise HTTPException(status_code=422, detail="notes must be a PDF file")
    return content


def _agent_failed(error: Exception) -> HTTPException:
    """Turn any failure of the agent or of Claude into a reply the browser can show.

    Failures nobody foresaw are caught too. Left alone they become a bare 500,
    which the browser cannot read from another origin, so the student would be
    told the backend can't be reached when it is running fine.
    """
    if isinstance(error, AgentError):
        reason = error.problems[0]
    elif isinstance(error, LLMError):
        reason = str(error)
    else:
        log.exception("The session agent failed in a way that was not foreseen")
        reason = f"an unexpected error ({type(error).__name__}: {error})"
    return HTTPException(status_code=502, detail=f"The tutor could not do that: {reason}")


def _opening(session_id: str, session: Session, answer: ChatAnswer | None = None) -> SessionStart | TutorQuestion:
    """The reply that opens a session: the tutor's question if it has one, otherwise the plan (empty when exploring) and any answer."""
    region = get_region().id
    if session.question is not None:
        question = QuestionReply(text=session.question.text, options=session.question.options)
        return TutorQuestion(format=SESSION_FORMAT, session_id=session_id, region=region, request=session.request, question=question)
    tutor = session.tutor
    if isinstance(tutor, AgentTutor):
        scope = tutor.brief.scope or Scope(can_show=[], words_only=[])
        tutor.prepare(0)  # start on the first part while the browser shows the plan
    elif isinstance(tutor, SampleTutor):
        scope = load_sample().scope
    else:
        scope = Scope(can_show=[], words_only=[])
    opening = OpeningAnswer(statements=answer.statements, point_to=answer.point_to) if answer else None
    return SessionStart(
        format=SESSION_FORMAT, session_id=session_id, region=region, request=session.request, scope=scope, plan=tutor.plan(), answer=opening
    )


def _answered(brief: Brief, said: str, answer: ChatAnswer) -> None:
    """Record what the student said and the tutor's answer, so later work knows about them."""
    brief.conversation += [Turn("student", said), Turn("tutor", " ".join(statement.text for statement in answer.statements))]


@router.post("", response_model_exclude_none=True)
def start_session(body: StartRequest) -> SessionStart | TutorQuestion:
    """Start a session from what the student asked for and, optionally, their notes.

    With the agent, the reply may be a question for the student instead of a plan
    (they answer it with POST /api/sessions/{id}/reply), or an answer and no plan
    when they asked a question. An empty request opens the model to explore,
    with no call to Claude until they ask something.
    """
    if settings.session_source == "agent" and (body.request.strip() or body.notes) and not access.may_start():
        raise HTTPException(status_code=429, detail=access.SPENT_UP)
    notes = _read_pdf(body.notes.data) if body.notes else b""  # checked here, then only its size is kept
    notes_name = body.notes.filename if body.notes else None
    session_id = uuid4().hex
    request = body.request.strip()
    usage = Usage()
    question: Question | None = None
    answer: ChatAnswer | None = None
    # What earlier sessions showed about this student, read before this one counts as one of them.
    history = learners.load(body.learner_id).describe() if body.learner_id else ""

    if settings.session_source == "agent":
        try:
            agent = make_agent(usage)
            _progress[session_id] = agent.progress
            if body.progress_key:
                _progress[body.progress_key] = agent.progress
            # What they had selected goes with what they asked; ids the model doesn't have are dropped, and with nothing asked it means nothing.
            selected = [i for i in body.selected if i in get_region().structures] if request else []
            brief = Brief(request=request, history=history, mode=body.mode, length=body.length, selected=selected)
            if body.notes:
                brief.notes_file = body.notes.filename
                brief.pages = read_pages(notes)
                _keep_pages(session_id, brief.pages)
                brief.facts = agent.read_notes(request or "Anything in these notes", body.notes.data, body.notes.filename)
            if request:
                opened = agent.plan(brief)
                question = opened if isinstance(opened, Question) else None
                answer = opened if isinstance(opened, ChatAnswer) else None
                if answer:
                    _answered(brief, request, answer)
        except Exception as error:
            _progress.pop(session_id, None)
            raise _agent_failed(error) from None
        finally:
            if body.progress_key:
                _progress.pop(body.progress_key, None)
        tutor: Tutor = AgentTutor(agent, brief)
    else:
        tutor = SampleTutor(load_sample()) if request else ExploreOnlyTutor()

    shown = request or f"Explore the {get_region().name.lower()}"
    session = Session(request=shown, tutor=tutor, usage=usage, notes_name=notes_name, notes_bytes=len(notes), question=question, learner_id=body.learner_id)
    with _loading:
        _hold(session_id, session)
    if body.learner_id and request:
        _remember(session, lambda memory: setattr(memory, "sessions", memory.sessions + 1))
    reply = _opening(session_id, session, answer)
    _save(session_id, session)
    return reply


@router.get("/progress/{key}")
def progress(key: str) -> ProgressReply:
    """What the tutor is doing right now, for the browser to show while it waits.

    `key` is a session id, or the progress_key sent with POST /api/sessions while
    that request is running. An unknown key, or a sample session, has nothing under way.
    """
    found = _progress.get(key)
    return ProgressReply(working=[working.model_dump() for working in found.working()] if found else [])


@router.post("/{session_id}/reply", response_model_exclude_none=True)
def reply_to_tutor(session_id: str, body: ReplyRequest) -> SessionStart | TutorQuestion:
    """The student's answer to the tutor's question. The tutor plans, or asks one more thing."""
    session = _find(session_id)
    with session.lock:
        tutor = session.tutor
        if session.question is None or not isinstance(tutor, AgentTutor):
            raise HTTPException(status_code=409, detail="The tutor isn't waiting for an answer in this session.")
        said = [Turn("tutor", session.question.text), Turn("student", body.text.strip())]
        tutor.brief.conversation += said
        try:
            opened = tutor.agent.plan(tutor.brief)
        except Exception as error:
            # Forget the answer, so trying again doesn't give it twice.
            del tutor.brief.conversation[-len(said) :]
            raise _agent_failed(error) from None
        session.question = opened if isinstance(opened, Question) else None
        answer = opened if isinstance(opened, ChatAnswer) else None
        if answer:
            tutor.brief.conversation.append(Turn("tutor", " ".join(statement.text for statement in answer.statements)))
        reply = _opening(session_id, session, answer)
        _save(session_id, session)
        return reply


@router.post("/{session_id}/chat")
def chat(session_id: str, body: ChatRequest) -> ChatReply:
    """Something the student says mid-session: a question, or a wish to go another way. The tutor answers and may change the plan."""
    session = _find(session_id)
    with session.lock:
        tutor = session.tutor
        if session.question is not None:
            raise HTTPException(status_code=409, detail="The tutor is waiting for an answer to its question; send it with /reply.")
        if not isinstance(tutor, AgentTutor):
            raise HTTPException(status_code=409, detail="The tutor is switched off (SESSION_SOURCE is sample), so it can't answer questions.")
        try:
            answer, changed = tutor.chat(body.text.strip(), body.selected, body.part_id, body.step)
        except Exception as error:
            raise _agent_failed(error) from None
        finally:
            _save(session_id, session)  # what it cost, even when it failed
        return ChatReply(statements=answer.statements, point_to=answer.point_to, plan=tutor.plan(), plan_changed=changed)


@router.post("/{session_id}/next")
def next_part(session_id: str, body: NextRequest | None = None) -> NextReply | PendingReply:
    """The next part of the session, or `done` once there are no more.

    With `have`, a part already sent that the browser never got (it opened another
    session while the reply was on its way, or the connection dropped) is sent again,
    instead of the tutor moving on past it.

    With `poll`, a part that takes longer than POLL_SECONDS is answered with `pending`,
    and the browser asks again. An animation takes minutes to build, and hosts close a
    request that stays silent that long.
    """
    session = _find(session_id)
    if body is None or not body.poll:
        return _next_part(session_id, session, body)
    with _loading:
        job = session.fetching.get(body.have)
        if job is None:
            job = session.fetching[body.have] = _waiters.submit(_next_part, session_id, session, body)
    if not wait([job], timeout=POLL_SECONDS).done:
        return PendingReply()
    with _loading:
        if session.fetching.get(body.have) is job:
            del session.fetching[body.have]  # if this reply is lost, `have` gets the part sent again
    return job.result()


def _next_part(session_id: str, session: Session, body: NextRequest | None) -> NextReply:
    with session.lock:
        if session.question is not None:
            raise HTTPException(status_code=409, detail="The tutor is waiting for an answer to its question before it plans.")
        if body is not None and body.have < len(session.sent):
            return NextReply(part=session.sent[body.have], plan=session.tutor.plan(), done=False)
        try:
            part = session.tutor.next_part(session.answers)
            if part is not None:
                session.sent.append(part)
        except Exception as error:
            raise _agent_failed(error) from None
        finally:
            _save(session_id, session)  # parts given up on and replanning count even when this request failed
        return NextReply(part=part, plan=session.tutor.plan(), done=part is None)


@router.post("/{session_id}/parts/{part_id}/repair")
def repair_part(session_id: str, part_id: str, body: RepairRequest) -> RepairReply:
    """An animation's code stopped in the student's browser: have the agent rewrite it, once.

    The browser calls this by itself and swaps the part in. Refused with 409 when there
    is nothing to be done: the part is not an animation this session has sent, it has
    already been rewritten once, or the session's parts are not written by the agent.
    """
    session = _find(session_id)
    with session.lock:
        tutor = session.tutor
        if not isinstance(tutor, AgentTutor):
            raise HTTPException(status_code=409, detail="This session's parts are written by hand, so there is no tutor to rewrite the animation.")
        try:
            fixed = tutor.repair(part_id, body.error)
        except Exception as error:
            raise _agent_failed(error) from None
        finally:
            _save(session_id, session)  # the one go is used up even when the fix failed
        if fixed is None:
            raise HTTPException(status_code=409, detail="The tutor has already rewritten this animation once, or it is not an animation in this session.")
        session.sent = [fixed if part.id == part_id else part for part in session.sent]
        _save(session_id, session)
        return RepairReply(part=fixed)


@router.post("/{session_id}/answers")
def record_answer(session_id: str, answer: StudentAnswer) -> AnswerReply:
    """Record one click on a case, or one pick on a multiple-choice question. The agent reads these to decide what comes next."""
    session = _find(session_id)
    with session.lock:
        sent = {part.id: part for part in session.sent}
        part = sent.get(answer.part_id)
        if isinstance(answer, ChoiceAnswer):
            if not isinstance(part, MultipleChoice):
                raise HTTPException(status_code=422, detail=f"{answer.part_id!r} is not a multiple-choice question this session has been sent")
            if answer.choice >= len(part.options):
                raise HTTPException(status_code=422, detail=f"choice {answer.choice} is not one of the question's {len(part.options)} options (counted from 0)")
        elif not isinstance(part, ClickCase):
            raise HTTPException(status_code=422, detail=f"{answer.part_id!r} is not a case this session has been sent")
        session.answers.append(answer)
        session.tutor.answered(session.answers)
        _remember(session, lambda memory: memory.answered(session_id, session.request, part, answer, get_region()))
        _save(session_id, session)
        return AnswerReply(plan=session.tutor.plan())


@router.post("/{session_id}/finish")
def finish_session(session_id: str) -> Summary:
    """End the session and get its summary."""
    session = _find(session_id)
    with session.lock:
        if session.summary is not None:
            return session.summary  # already written; asking again costs nothing
        try:
            session.summary = session.tutor.summary(session.answers)
        except Exception as error:
            raise _agent_failed(error) from None
        finally:
            _save(session_id, session)
        session.finished = True
        _save(session_id, session)
        summary = session.summary
        _remember(session, lambda memory: memory.summarised(summary.solid, summary.shaky))
        return session.summary


@router.get("/{session_id}")
def session_state(session_id: str) -> SessionState:
    """What the backend holds for a session: for checking that answers arrived, and what a session cost."""
    session = _find(session_id)
    tutor = session.tutor
    return SessionState(
        session_id=session_id,
        request=session.request,
        conversation=[f"{turn.who}: {turn.text}" for turn in tutor.brief.conversation] if isinstance(tutor, AgentTutor) else [],
        source=tutor.name,
        notes=session.notes_name,
        notes_bytes=session.notes_bytes,
        parts_sent=len(session.sent),
        finished=session.finished,
        answers=session.answers,
        dropped=tutor.dropped if isinstance(tutor, AgentTutor) else [],
        claude_calls=session.usage.calls,
        input_tokens=session.usage.input_tokens + session.usage.cache_read_tokens + session.usage.cache_write_tokens,
        output_tokens=session.usage.output_tokens,
        cache_read_tokens=session.usage.cache_read_tokens,
        cache_write_tokens=session.usage.cache_write_tokens,
        claude_seconds=round(session.usage.claude_seconds, 1),
        timings=session.usage.snapshot()["timings"],
    )
