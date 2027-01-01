"""The study-session format, as sent to and received from the browser.

Described field by field in docs/session_format.md. The frontend holds the same
shape as TypeScript types and its own check (frontend/src/session/format.ts);
change all three together. The sample session in assets/fixtures/sessions/ is
tested against both sides, so they cannot drift apart unnoticed.

These models check shape only. Whether an id or a distance exists on the 3D
model is checked in the browser, which has the model loaded.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

SESSION_FORMAT = "lumen.session/0.1"

Text = Annotated[str, Field(min_length=1)]
Link = Annotated[str, Field(pattern=r"^https?://")]
PartKind = Literal["demonstration", "pulse", "damage_slider", "click_case", "multiple_choice", "scene", "code_animation"]


# How a session is run, chosen by the student before it starts. "teach" explains and checks;
# "quiz" is mostly quick questions; "exam" is harder, exam-style questions with little teaching.
SessionMode = Literal["teach", "quiz", "exam"]
# How many parts the plan has, within the range each mode allows (PLAN_SIZES in app/agent.py).
SessionLength = Literal["short", "standard", "long"]

# What a learner id may look like: the browser makes one with crypto.randomUUID.
LEARNER_ID = r"^[A-Za-z0-9_-]{8,64}$"

class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Where a fact came from. Every piece of text the student reads has one.


class NotesSource(_Model):
    type: Literal["notes"]
    file: Text
    page: int = Field(ge=1)


class AtlasSource(_Model):
    type: Literal["atlas"]
    article: Text  # a key in assets/text/z_anatomy_articles.jsonl
    url: Link | None


class WebSource(_Model):
    type: Literal["web"]
    title: Text
    url: Link


class ModelSource(_Model):
    """Measured on the 3D model itself, e.g. a length."""

    type: Literal["model"]


class TutorSource(_Model):
    """Written by the tutor from what it knows of anatomy. Not checked against any text, and shown to the student as such."""

    type: Literal["tutor"]


Source = Annotated[NotesSource | AtlasSource | WebSource | ModelSource | TutorSource, Field(discriminator="type")]


class Statement(_Model):
    text: Text
    source: Source


class Place(_Model):
    """A point on a vessel: a centre-line piece and a distance along it, in metres."""

    piece: Text
    at: float = Field(ge=0)


class Region(_Model):
    """A stretch of one centre-line piece. The JSON field names are `from` and `to`."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    piece: Text
    start: float = Field(ge=0, alias="from")
    to: float

    @model_validator(mode="after")
    def runs_forwards(self) -> "Region":
        if self.start >= self.to:
            raise ValueError(f"from {self.start} to {self.to} is not a stretch: `from` must be less than `to`")
        return self


class View(_Model):
    """What the camera should show. The viewer works out the camera position."""

    look_at: list[Text] = Field(min_length=1)
    side: Literal["anterior", "posterior", "left", "right", "superior", "inferior"] | None


class Target(_Model):
    """Where a click counts: stretches of vessel and/or whole structures."""

    regions: list[Region]
    structures: list[Text]

    @model_validator(mode="after")
    def names_something(self) -> "Target":
        if not self.regions and not self.structures:
            raise ValueError("must name at least one stretch of vessel or one structure")
        return self


# Parts. Each has a view, what to hide and what to read; each kind adds its own fields.


class _Part(_Model):
    id: Text
    title: Text
    view: View
    hide: list[Text]  # structure ids, or group ids to hide everything in a group
    statements: list[Statement]


class Demonstration(_Part):
    kind: Literal["demonstration"]
    highlight: list[Text]
    statements: list[Statement] = Field(min_length=1)


class Pulse(_Part):
    """A pulse runs from `from` to `to`; with no end it spreads into every branch beyond the start."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["pulse"]
    start: Place = Field(alias="from")
    to: Place | None


class Zone(_Model):
    regions: list[Region] = Field(min_length=1)
    statement: Statement


class DamageSlider(_Part):
    """The student drags a damage point along `track`; everything beyond it greys out."""

    kind: Literal["damage_slider"]
    track: Region
    start_at: float
    zones: list[Zone]

    @model_validator(mode="after")
    def starts_on_track(self) -> "DamageSlider":
        if not self.track.start <= self.start_at <= self.track.to:
            raise ValueError(f"start_at {self.start_at} is outside the track ({self.track.start} to {self.track.to})")
        return self


class Answer(Target):
    tolerance: float = Field(ge=0)  # how far past the end of a region a click still counts, in metres


class NearMiss(Target):
    statement: Statement


class Feedback(_Model):
    correct: Statement
    wrong: Statement
    near_misses: list[NearMiss]


class ClickCase(_Part):
    """A short patient story; the student clicks where the problem is."""

    kind: Literal["click_case"]
    story: Text  # an invented patient, so it has no source
    question: Text
    answer: Answer
    feedback: Feedback

    @model_validator(mode="after")
    def near_misses_are_wrong(self) -> "ClickCase":
        for index, miss in enumerate(self.feedback.near_misses):
            shares_structure = set(miss.structures) & set(self.answer.structures)
            overlaps = any(
                a.piece == b.piece and a.start < b.to and b.start < a.to for a in miss.regions for b in self.answer.regions
            )
            if shares_structure or overlaps:
                raise ValueError(f"near miss {index} overlaps the correct answer")
        return self


class Option(_Model):
    """One answer to a multiple-choice question, with what the student reads after picking it."""

    text: Text  # short, e.g. "Right coronary artery"; it is an answer, not a claim, so it has no source
    correct: bool
    feedback: Statement  # why this answer is right or wrong


class MultipleChoice(_Part):
    """A question with a few answers to pick from, exactly one of them right.

    With `highlight`, the model marks some structures and the question can be
    about them ("What is the highlighted vessel?"). Without, it quizzes what the
    model can't show, such as which wall an artery feeds.
    """

    kind: Literal["multiple_choice"]
    highlight: list[Text]  # structures marked on the model; may be empty
    story: Text | None  # an invented patient, so it has no source; null for a plain question
    question: Text
    options: list[Option] = Field(min_length=2, max_length=5)

    @model_validator(mode="after")
    def one_right_answer(self) -> "MultipleChoice":
        right = sum(1 for option in self.options if option.correct)
        if right != 1:
            raise ValueError(f"exactly one option must be correct, not {right}")
        texts = [option.text.strip().lower() for option in self.options]
        if len(set(texts)) != len(texts):
            raise ValueError("two options have the same text")
        return self


# A scene: a short animation in beats. Each beat may move the camera, then does a few
# things on the model while its statements show. Tints, fades and labels last until a
# later beat changes them; a pulse or a blockage runs only during its own beat.
# The beats are built from these actions, so every one can be checked (app/scene.py).

MIN_BEATS = 2
MAX_BEATS = 8
MAX_ACTIONS = 6  # in one beat
MAX_BEAT_STATEMENTS = 3
MIN_BEAT_SECONDS = 1.0
MAX_BEAT_SECONDS = 20.0
MAX_SCENE_SECONDS = 90.0
# focus: what the beat is about; compare: something set against it;
# oxygen_poor and oxygen_rich: the blood a vessel or chamber carries, blue and red as in the atlas.
TintRole = Literal["focus", "compare", "oxygen_poor", "oxygen_rich"]
MIN_GHOST = 0.05
MAX_GHOST = 0.6
MAX_NOTE_CHARS = 32  # a note names a place or a direction ("from upper body"); facts go in sourced statements


class Tint(_Model):
    do: Literal["tint"]
    structures: list[Text] = Field(min_length=1)
    role: TintRole


class Untint(_Model):
    do: Literal["untint"]
    structures: list[Text] = Field(min_length=1)


class Fade(_Model):
    """Make structures see-through: 0 hides them, 1 shows them fully again. Group ids stand for everything in the group."""

    do: Literal["fade"]
    structures: list[Text] = Field(min_length=1)
    opacity: float = Field(ge=0, le=1)


class Label(_Model):
    do: Literal["label"]
    structures: list[Text] = Field(min_length=1)


class Unlabel(_Model):
    do: Literal["unlabel"]
    structures: list[Text] = Field(min_length=1)


class Ghost(_Model):
    """Make everything the beats are not acting on see-through, at this opacity, until `unghost`.

    Kept solid in each beat: what is tinted, labelled or noted, and the vessels it pulses
    or blocks. A structure given its own opacity with `fade` keeps that opacity.
    """

    do: Literal["ghost"]
    opacity: float = Field(ge=MIN_GHOST, le=MAX_GHOST)


class Unghost(_Model):
    do: Literal["unghost"]


class Note(_Model):
    """A short caption on the model during this beat, at a place on a vessel or on a structure."""

    do: Literal["note"]
    text: Annotated[str, Field(min_length=1, max_length=MAX_NOTE_CHARS)]
    at: Place | None = None
    structure: Text | None = None

    @model_validator(mode="after")
    def pinned_once(self) -> "Note":
        if (self.at is None) == (self.structure is None):
            raise ValueError("a note is pinned to `at` (a place on a vessel) or to `structure`, exactly one of them")
        return self


class PulseAction(_Model):
    """A pulse along a vessel during this beat: from `from` to `to`, or into every branch beyond `from` when `to` is null.

    With `reverse` it runs the other way, back toward `from`: gathering in from every
    branch when `to` is null. Centre lines run from a vessel's trunk to its branches,
    so in a vein, where blood flows toward the trunk, the flow is a reversed pulse.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    do: Literal["pulse"]
    start: Place = Field(alias="from")
    to: Place | None
    reverse: bool = False


class Block(_Model):
    """A blockage at a place during this beat: everything beyond it greys out."""

    do: Literal["block"]
    at: Place


Action = Annotated[Tint | Untint | Fade | Label | Unlabel | Ghost | Unghost | Note | PulseAction | Block, Field(discriminator="do")]


class Beat(_Model):
    view: View | None  # where the camera moves at the start of the beat; null keeps it where it is
    actions: list[Action] = Field(max_length=MAX_ACTIONS)
    statements: list[Statement] = Field(max_length=MAX_BEAT_STATEMENTS)
    seconds: float = Field(ge=MIN_BEAT_SECONDS, le=MAX_BEAT_SECONDS)  # how long it plays before the next, when playing on its own

    @model_validator(mode="after")
    def does_something(self) -> "Beat":
        if self.view is None and not self.actions and not self.statements:
            raise ValueError("a beat must move the camera, do something or say something")
        blocks = sum(1 for action in self.actions if isinstance(action, Block))
        if blocks > 1:
            raise ValueError(f"a beat may have one blockage, not {blocks}")
        return self


class Scene(_Part):
    """A short animation in beats. `view` and `hide` are how it opens; `statements` are read before the first beat."""

    kind: Literal["scene"]
    beats: list[Beat] = Field(min_length=MIN_BEATS, max_length=MAX_BEATS)

    @model_validator(mode="after")
    def short_enough(self) -> "Scene":
        total = sum(beat.seconds for beat in self.beats)
        if total > MAX_SCENE_SECONDS:
            raise ValueError(f"the beats last {total:g} s; a scene may last at most {MAX_SCENE_SECONDS:g} s")
        return self


MAX_CODE_CHARS = 40_000
MIN_STEPS = 2
MAX_STEPS = 12
MAX_STEP_TITLE_CHARS = 60
MAX_STEP_STATEMENTS = 4
MIN_STEP_SECONDS = 2.0
MAX_STEP_SECONDS = 30.0


class AnimationStep(_Model):
    """One step of a code animation: what the student reads while the code shows that step."""

    title: str = Field(min_length=1, max_length=MAX_STEP_TITLE_CHARS)
    statements: list[Statement] = Field(min_length=1, max_length=MAX_STEP_STATEMENTS)
    seconds: float = Field(ge=MIN_STEP_SECONDS, le=MAX_STEP_SECONDS)  # how long it plays before the next, when playing on its own


class SkillCode(_Model):
    """A skill an animation's code calls as `skills.<name>` (app/skills.py): one JavaScript function expression.

    It travels with the part, so the part plays the same wherever it is opened and whatever has
    happened to the library since.
    """

    name: Text
    code: str = Field(min_length=1, max_length=MAX_CODE_CHARS)


class CodeAnimation(_Part):
    """An animation written as JavaScript, which the browser runs (frontend/src/session/animation.ts).

    `code` is the body of a function that is given `lumen`, `kit` and `THREE` and returns what
    to call on every frame and on every change of step; docs/session_format.md lists what
    `lumen` offers. Unlike a scene it can't be checked by reading it: only its size is
    checked here, and whether it runs is found out by running it. `view` and `hide` are
    how the part opens. The student walks through `steps`, each with its own statements,
    which are checked like any others; the part's own `statements` are an introduction
    and may be empty. `skills` holds the saved skills the code calls, and those they call.
    """

    kind: Literal["code_animation"]
    code: str = Field(min_length=1, max_length=MAX_CODE_CHARS)
    steps: list[AnimationStep] = Field(min_length=MIN_STEPS, max_length=MAX_STEPS)
    skills: list[SkillCode] = []

    @model_serializer(mode="wrap")
    def _without_empty_skills(self, write):
        """A part that calls no skill is written without the field, as every part was before there were skills."""
        written = write(self)
        if not written.get("skills"):
            written.pop("skills", None)
        return written


Part = Annotated[Demonstration | Pulse | DamageSlider | ClickCase | MultipleChoice | Scene | CodeAnimation, Field(discriminator="kind")]


class PlanItem(_Model):
    part_id: Text
    title: Text
    kind: PartKind


class Scope(_Model):
    """What the agent can show on the model and what it can only explain in words."""

    can_show: list[Text]
    words_only: list[Text]


class Summary(_Model):
    solid: list[Text]
    shaky: list[Text]
    sources: list[Source]


class OpeningAnswer(_Model):
    """The tutor's answer when the student's first message was a question rather than a request for a session."""

    statements: list[Statement] = Field(min_length=1)
    point_to: list[str]


class _Opening(_Model):
    """What a session opens with: shared by the backend's first reply and a recorded session."""

    format: Literal["lumen.session/0.1"]
    session_id: Text
    region: Text
    request: Text
    scope: Scope
    plan: list[PlanItem]


class SessionStart(_Opening):
    """The backend's first reply: what it understood and what it plans.

    An empty plan means the student is exploring: they ask about what they select
    with /chat, and the tutor adds a plan only if they ask for one. `answer` is
    the tutor's answer when their first message was a question; it is left out otherwise.
    """

    answer: OpeningAnswer | None = None


class Question(_Model):
    """A question the tutor asks the student before it plans, when it can't tell what to cover."""

    text: Text
    # Answers the student can pick with one click. The browser adds "Other" after them, with a box to type in.
    options: list[Text] = Field(default_factory=list, max_length=3)


class TutorQuestion(_Model):
    """The backend's first reply when the tutor needs to ask something before planning.

    The student answers with POST /api/sessions/{id}/reply. The reply to that is
    either another TutorQuestion or a SessionStart with the plan.
    """

    format: Literal["lumen.session/0.1"]
    session_id: Text
    region: Text
    request: Text
    question: Question


class ReplyRequest(_Model):
    text: Text  # what the student typed or picked


class ChatRequest(_Model):
    """Something the student says during a session."""

    text: Text
    selected: list[str] = Field(default_factory=list)  # structure ids selected on the model, so "this" can be understood
    part_id: str | None = None  # the part on screen, if any
    # The step of the code animation on screen, counted from 0, when the student asks about it. Left out to ask without it.
    step: int | None = Field(default=None, ge=0)


class ChatReply(_Model):
    statements: list[Statement] = Field(min_length=1)  # the tutor's answer, each with its source
    point_to: list[str]  # structure ids the browser should select so the student sees what is meant
    plan: list[PlanItem]  # the current plan, which the tutor may have changed
    plan_changed: bool


class RecordedSession(_Opening):
    """A whole session in one file: the start, every part and the summary."""

    parts: list[Part]
    summary: Summary

    @model_validator(mode="after")
    def plan_matches_parts(self) -> "RecordedSession":
        if not self.plan:
            raise ValueError("a recorded session needs a plan with at least one item")
        kinds: dict[str, str] = {}
        for part in self.parts:
            if part.id in kinds:
                raise ValueError(f"part id {part.id!r} is used by more than one part")
            kinds[part.id] = part.kind
        for item in self.plan:
            if item.part_id not in kinds:
                raise ValueError(f"plan item {item.part_id!r} is not the id of a part")
            if item.kind != kinds[item.part_id]:
                raise ValueError(f"plan item {item.part_id!r} says {item.kind!r} but the part is a {kinds[item.part_id]!r}")
        return self


# What the browser sends.


class NotesUpload(_Model):
    filename: Text
    data: Text  # the PDF, base64-encoded


class StartRequest(_Model):
    request: str = ""  # what the student asked; empty to just explore the model
    notes: NotesUpload | None = None
    # Any string the browser makes up, to ask GET /api/sessions/progress/{key} what the tutor
    # is doing before the session (and its id) exists. Optional.
    progress_key: str | None = Field(default=None, max_length=100)
    # A random id the browser made up once and keeps (frontend/src/learner.ts), so the tutor can
    # remember this student's mistakes from one session to the next (app/learners.py). Optional.
    learner_id: str | None = Field(default=None, pattern=LEARNER_ID)
    mode: SessionMode = "teach"
    length: SessionLength = "standard"
    # Structure ids selected on the model when they asked, so "this" in the request can be understood, as in ChatRequest.
    selected: list[str] = Field(default_factory=list)


class ClickAnswer(_Model):
    """One click on a case, already graded by the browser."""

    part_id: Text
    attempt: int = Field(ge=1)
    structure_id: Text
    point: tuple[float, float, float]  # the exact point, in the model's frame
    piece: Text | None  # for a vessel, where on it; both null otherwise
    at: float | None
    correct: bool
    seconds: float = Field(ge=0)  # from the case appearing to the click

    @model_validator(mode="after")
    def place_is_whole(self) -> "ClickAnswer":
        if (self.piece is None) != (self.at is None):
            raise ValueError("piece and at must both be given or both be null")
        return self


class ChoiceAnswer(_Model):
    """One pick on a multiple-choice question, already graded by the browser."""

    part_id: Text
    attempt: int = Field(ge=1)
    choice: int = Field(ge=0)  # which option, counted from 0 in the order the part lists them
    correct: bool
    seconds: float = Field(ge=0)  # from the question appearing to the pick


StudentAnswer = ClickAnswer | ChoiceAnswer  # told apart by their fields: a click has `structure_id`, a pick has `choice`


# Replies that are not part of a recorded session.


class NextRequest(_Model):
    """What the browser already holds, so a part that never reached it is sent again rather than skipped."""

    have: int = Field(ge=0)  # how many of the session's parts the browser has
    poll: bool = False  # answer `pending` after a while instead of keeping the request open until the part is built


class NextReply(_Model):
    part: Part | None  # null once every part has been sent
    plan: list[PlanItem]
    done: bool


class PendingReply(_Model):
    """To a browser that polls: the part is still being built, so ask again."""

    pending: Literal[True] = True


class RepairRequest(_Model):
    """A code animation stopped in the student's browser."""

    error: str = Field(min_length=1, max_length=2000)  # what the browser's runner said


class RepairReply(_Model):
    part: Part  # the same part, its code rewritten


class AnswerReply(_Model):
    plan: list[PlanItem]  # the current plan; the agent may have changed it


class Timing(_Model):
    """One request to Claude: how long it took and what came of it."""

    at: float  # unix time the reply came, so builders running side by side can be lined up
    stage: str  # the task: "plan", "part <id>", "chat", "decide after <id>", "summary" or "notes"
    claude_seconds: float  # waiting for Claude
    here_seconds: float  # the backend's own work on the reply: lookups, checking a hand-in
    did: str  # what the reply was: lookups and which, a hand-in accepted or rejected, or text
    output_tokens: int  # thinking included
    input_tokens: int
    cached_share: float  # of the input, the share read from the cache


class Working(_Model):
    """One piece of work the tutor has under way."""

    stage: str  # as in Timing.stage
    doing: str  # for the student, e.g. "Building “Name the artery”"
    detail: str | None  # the latest step, e.g. "Reading the atlas page on Ventricle (heart)"
    seconds: float  # since it began


class ProgressReply(_Model):
    working: list[Working]  # empty when nothing is under way, or the key is not known (yet)


class SessionState(_Model):
    """What the backend holds for one session. For checking and debugging, not for the student."""

    session_id: str
    request: str
    conversation: list[str]  # what the tutor asked and the student replied before the plan, in order
    source: Literal["sample", "agent"]  # where its parts come from
    notes: str | None  # the uploaded file's name
    notes_bytes: int
    parts_sent: int
    finished: bool
    answers: list[StudentAnswer]
    dropped: list[str]  # parts the agent gave up on, with the reason
    # What the session has cost so far, when the agent built it.
    claude_calls: int
    input_tokens: int
    output_tokens: int
    # Of input_tokens, those read from the prompt cache and those written to it; the rest were sent fresh. They are priced differently.
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    claude_seconds: float  # waiting for Claude, summed; builders run side by side, so more than the time that passed
    timings: list[Timing]  # the latest requests, oldest first
