import "../session/session.css";
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState, type ChangeEvent, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type ReactNode, type RefObject } from "react";
import sampleSession from "../../../assets/fixtures/sessions/coronary_arteries.json";
import { animationStatus, useAnimationStatus } from "../session/animation.ts";
import { canRecord, startRecording, transcribe, type Recording } from "../voice/recorder.ts";
import { activeEngine, availableVoices, canSpeak, loadKokoroVoices, MAX_RATE, MIN_RATE, speak, stopSpeaking, useVoice, voiceStore } from "../voice/speak.ts";
import { readCurrent, useReadAloud } from "../voice/useReadAloud.ts";
import { getLearnerMemory, getTutorSource, type Working } from "../api.ts";
import { displayName } from "../registry.ts";
import { selectionStore } from "../selection/store.ts";
import { useSelection } from "../selection/useSelection.ts";
import { askOptions, atlasTitle, parseSession, type ClickCase, type CodeAnimation, type DamageSlider, type MultipleChoice, type Part, type Scene, type Source, type Statement } from "../session/format.ts";
import { inTarget } from "../session/grade.ts";
import { lastTime, type LastTime } from "../session/lastTime.ts";
import { liveSessions } from "../session/live.ts";
import { LENGTHS, loadOptions, MODES, saveOptions, stepsLabel, type SessionOptions } from "../session/options.ts";
import { currentBeat, currentPart, currentStep, playerStore, questionIsOpen, quizIsOpen, usePlayer, followUpRequest, quizResults, type Asking, type AskedStep, type CaseOutcome, type PlayerState, type QuizResult, type SessionMessage } from "../session/player.ts";

const KIND_NAMES: Record<Part["kind"], string> = {
  demonstration: "Demonstration",
  pulse: "Follow the flow",
  damage_slider: "Try it",
  click_case: "Case",
  multiple_choice: "Question",
  scene: "Animation",
  code_animation: "Generated animation",
};

/** Parts the student answers, whose result shows in the thread and the summary. */
const isQuiz = (part: Part): part is ClickCase | MultipleChoice => part.kind === "click_case" || part.kind === "multiple_choice";

const mm = (metres: number) => `${Math.round(metres * 1000)} mm`;

/** What the suggestion on the start screen asks for. */
const SUGGESTION = "Prepare me on the blood supply of the heart";

/** Select what the tutor's answer points to, unless the student already has something selected. */
function selectIfNothing(pointTo: string[]): void {
  if (pointTo.length > 0 && selectionStore.getState().selected.length === 0) selectionStore.set(pointTo);
}

/** Ask the backend for a session on what the student typed, with their notes if they attached any, run the way they picked last. Empty: just explore. */
function startSession(request: string, notes: File | null): void {
  // What is selected goes to the tutor with the request, so "this" can be understood; then the session has the model to itself.
  const { selected } = selectionStore.getState();
  selectionStore.clear();
  void liveSessions.start(request, notes, loadOptions(), selected).then(selectIfNothing);
}

/** A small picture for each mode on its card. */
const MODE_ICONS: Record<SessionOptions["mode"], ReactNode> = {
  teach: <path d="M2 5.5C4.5 4 7.5 4 12 6c4.5-2 7.5-2 10-.5V19c-2.5-1.5-5.5-1.5-10 .5-4.5-2-7.5-2-10-.5zM12 6v13.5" />,
  quiz: (
    <>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M9.3 9.2a2.8 2.8 0 0 1 5.4 1c0 1.9-2.7 2.4-2.7 4M12 17.4v.1" />
    </>
  ),
  exam: (
    <>
      <rect x="5" y="4" width="14" height="17" rx="2" />
      <path d="M9 4V3h6v1M8.5 11l2 2 4-4M8.5 17h7" />
    </>
  ),
};

/** How the session will be run: teach, quiz or exam, and how long. Kept for next time. */
function SessionPicker({ disabled }: { disabled: boolean }) {
  const [options, setOptions] = useState<SessionOptions>(loadOptions);
  const pick = (changed: Partial<SessionOptions>) => {
    const next = { ...options, ...changed };
    setOptions(next);
    saveOptions(next);
  };
  return (
    <div className="thread-picker">
      <span className="thread-picker-label" id="picker-mode">
        Mode
      </span>
      <div className="thread-modes" role="group" aria-labelledby="picker-mode">
        {MODES.map((mode) => (
          <button
            key={mode.value}
            type="button"
            className="thread-mode"
            aria-pressed={options.mode === mode.value}
            disabled={disabled}
            onClick={() => pick({ mode: mode.value })}
          >
            <svg viewBox="0 0 24 24" width="36" height="36" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              {MODE_ICONS[mode.value]}
            </svg>
            <span className="thread-mode-label">{mode.label}</span>
            <span className="thread-mode-hint">{mode.hint}</span>
          </button>
        ))}
      </div>
      <span className="thread-picker-label" id="picker-length">
        Length
      </span>
      <div className="thread-lengths" role="group" aria-labelledby="picker-length">
        {LENGTHS.map((length) => (
          <button
            key={length.value}
            type="button"
            aria-pressed={options.length === length.value}
            disabled={disabled}
            onClick={() => pick({ length: length.value })}
          >
            <span>{length.label}</span>
            <small>{stepsLabel(options.mode, length.value)}</small>
          </button>
        ))}
      </div>
    </div>
  );
}

/** Play the sample held in the app itself, with no backend. The way out when the backend can't be reached. */
function startBuiltInSample(): void {
  selectionStore.clear();
  playerStore.start(parseSession(sampleSession));
}

/**
 * Where a fact came from, as a pill at the end of it. What the tutor said from its own
 * knowledge gets a warning pill; `spelledOut` says why in full, for the list of sources.
 */
function SourceTag({ source, spelledOut = false }: { source: Source; spelledOut?: boolean }) {
  switch (source.type) {
    case "notes":
      return (
        <span className="source">
          Your notes: {source.file}, page {source.page}
        </span>
      );
    case "atlas":
      return source.url ? (
        <a className="source" href={source.url} target="_blank" rel="noreferrer" title={`Atlas entry: ${source.article}`}>
          Atlas: {atlasTitle(source)}
        </a>
      ) : (
        <span className="source">Atlas: {atlasTitle(source)}</span>
      );
    case "web":
      return (
        <a className="source" href={source.url} target="_blank" rel="noreferrer">
          Web: {source.title}
        </a>
      );
    case "model":
      return <span className="source">Measured on the model</span>;
    case "tutor":
      return (
        <span className="source source-unchecked" title="The tutor wrote this from what it knows of anatomy. It was not checked against your notes or the atlas.">
          <span className="source-bang" aria-hidden="true">
            !
          </span>
          {spelledOut ? <>Tutor&rsquo;s own knowledge, not checked against a source</> : "Unverified"}
        </span>
      );
  }
}

function StatementView({ statement, className = "statement" }: { statement: Statement; className?: string }) {
  return (
    <div className={className}>
      <p>
        {statement.text} <SourceTag source={statement.source} />
      </p>
    </div>
  );
}

function SliderControls({ part, at }: { part: DamageSlider; at: number }) {
  const zone = part.zones.find((candidate) => inTarget({ regions: candidate.regions, structures: [] }, { structureId: "", piece: part.track.piece, at }));
  return (
    <div className="thread-task">
      <label className="thread-slider">
        <span>
          Blockage <strong>{mm(at)}</strong> from the start of the artery
        </span>
        <input
          type="range"
          min={part.track.from}
          max={part.track.to}
          step={0.0005}
          value={at}
          onChange={(event) => playerStore.setDamage(Number(event.target.value))}
        />
      </label>
      <p className="thread-hint">Drag the slider, or click the artery, to move the blockage. Grey shows what it cuts off.</p>
      {zone && <StatementView statement={zone.statement} className="statement statement-live" />}
    </div>
  );
}

/**
 * Back, Pause or Play, Next and a dot for each step, for a scene or a code animation.
 * The part plays on its own, each step for its own number of seconds, until the last
 * step or until the student pauses it. Stepping by hand pauses it.
 */
function StepControls({ seconds, at, paused }: { seconds: number[]; at: number; paused: boolean }) {
  const last = seconds.length - 1;
  const wait = seconds[at];
  useEffect(() => {
    if (paused || at >= last) return;
    const timer = window.setTimeout(() => playerStore.setBeat(at + 1), wait * 1000);
    return () => window.clearTimeout(timer);
  }, [at, paused, last, wait]);
  const step = (to: number) => {
    playerStore.setPaused(true);
    playerStore.setBeat(to);
  };
  return (
    <div className="scene-controls">
      <button type="button" onClick={() => step(at - 1)} disabled={at === 0} aria-label="Previous step">
        ‹
      </button>
      {at === last ? (
        <button type="button" onClick={() => playerStore.replay()}>
          Replay
        </button>
      ) : (
        <button type="button" onClick={() => playerStore.setPaused(!paused)}>
          {paused ? "Play" : "Pause"}
        </button>
      )}
      <button type="button" onClick={() => step(at + 1)} disabled={at === last} aria-label="Next step">
        ›
      </button>
      <span className="scene-dots" aria-label={`Step ${at + 1} of ${seconds.length}`}>
        {seconds.map((_, index) => (
          <button
            type="button"
            key={index}
            className="scene-dot"
            data-state={index === at ? "current" : index < at ? "seen" : "ahead"}
            aria-label={`Go to step ${index + 1}`}
            onClick={() => step(index)}
          />
        ))}
      </span>
    </div>
  );
}

function stepHint(at: number, count: number, paused: boolean): string {
  const where = `Step ${at + 1} of ${count}.`;
  if (at === count - 1) return `${where} That's the end of the animation.`;
  return `${where} ${paused ? "Paused." : "Playing on its own; step through by hand to pause."}`;
}

/**
 * A code animation: its steps, with the title and reading of the one showing. Pausing
 * holds it on a step; what moves on the model keeps moving. If the code failed, the
 * reason is shown, with every step's reading under it so the notes are not lost with
 * the animation, and either word that the tutor is rewriting it or a way to run it again.
 */
function AnimationControls({ part, state }: { part: CodeAnimation; state: PlayerState }) {
  const { error, fixing } = useAnimationStatus();
  const current = currentStep(state);
  const at = current?.step ?? 0;
  const paused = current?.paused ?? true;
  if (error !== null) {
    return (
      <div className="thread-task">
        <p className="animation-error" role="alert">
          <strong>The animation stopped.</strong> {error}
        </p>
        {fixing ? (
          <p className="thread-hint">The tutor is rewriting it. This takes a minute or so; the steps below can still be read.</p>
        ) : (
          <div className="scene-controls">
            <button type="button" onClick={() => animationStatus.replay()}>
              Try again
            </button>
          </div>
        )}
        {part.steps.map((step, i) => (
          <Fragment key={i}>
            <h4 className="step-title">
              <span className="step-number">{i + 1}</span> {step.title}
            </h4>
            {step.statements.map((statement, j) => (
              <StatementView statement={statement} key={j} />
            ))}
          </Fragment>
        ))}
      </div>
    );
  }
  const shown = part.steps[at];
  return (
    <div className="thread-task">
      <StepControls seconds={part.steps.map((step) => step.seconds)} at={at} paused={paused} />
      <h4 className="step-title">
        <span className="step-number">{at + 1}</span> {shown.title}
      </h4>
      {shown.statements.map((statement, i) => (
        <StatementView statement={statement} key={`${at}-${i}`} className="statement statement-live" />
      ))}
      <p className="thread-hint">{stepHint(at, part.steps.length, paused)} This animation was written as code for this session.</p>
    </div>
  );
}

/** A scene's beats: where it is, and the reading so far. */
function SceneControls({ part, state }: { part: Scene; state: PlayerState }) {
  const current = currentBeat(state);
  const beat = current?.beat ?? 0;
  const paused = current?.paused ?? true;
  // What the beats so far have said, so a beat that moves on doesn't take the reading with it.
  const said = part.beats.slice(0, beat + 1).flatMap((shown, index) => shown.statements.map((statement) => ({ statement, index })));
  return (
    <div className="thread-task">
      <StepControls seconds={part.beats.map((shown) => shown.seconds)} at={beat} paused={paused} />
      {said.map(({ statement, index }, i) => (
        <StatementView statement={statement} key={i} className={index === beat ? "statement statement-live" : "statement"} />
      ))}
      <p className="thread-hint">{stepHint(beat, part.beats.length, paused)}</p>
    </div>
  );
}

function caseResult(outcome: CaseOutcome | undefined): string {
  if (outcome?.correct) return `Correct on try ${outcome.attempts}`;
  if (outcome?.revealed) return `Answer shown after ${outcome.attempts} ${outcome.attempts === 1 ? "try" : "tries"}`;
  return "Not answered";
}

function CaseControls({ part, outcome }: { part: ClickCase; outcome: CaseOutcome | undefined }) {
  const done = outcome?.correct || outcome?.revealed;
  const verdict = outcome?.correct ? "correct" : outcome?.revealed ? "revealed" : outcome?.statement ? "wrong" : null;
  // Feedback can land below the fold; bring it into view each time it changes.
  const feedback = useRef<HTMLDivElement>(null);
  useEffect(() => {
    feedback.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [outcome?.attempts, verdict]);
  return (
    <div className="thread-task">
      <p className="thread-story">{part.story}</p>
      <p className="thread-question">{part.question}</p>
      {!done && <p className="thread-hint">Click the place on the model. Names are hidden for this case.</p>}
      {verdict && outcome?.statement && (
        <div className="thread-feedback" data-verdict={verdict} role="status" ref={feedback} data-speak={`feedback-${part.id}-${outcome.attempts}-${verdict}`}>
          <strong>{verdict === "correct" ? "Correct" : verdict === "revealed" ? "The answer" : "Not quite"}</strong>
          <StatementView statement={outcome.statement} />
          {done && <p className="thread-hint">The correct place is shown in green.</p>}
        </div>
      )}
      {!done && (outcome?.attempts ?? 0) > 0 && (
        <button type="button" className="thread-link" onClick={() => playerStore.reveal()}>
          Show me the answer
        </button>
      )}
    </div>
  );
}

/** How one option looks: not picked yet, picked and wrong, or the right one once it is known. */
function optionState(index: number, part: MultipleChoice, outcome: CaseOutcome | undefined): "open" | "wrong" | "correct" {
  const done = outcome?.correct || outcome?.revealed;
  if (done && part.options[index].correct) return "correct";
  return outcome?.picks?.includes(index) ? "wrong" : "open";
}

function ChoiceControls({ part, outcome }: { part: MultipleChoice; outcome: CaseOutcome | undefined }) {
  const done = outcome?.correct || outcome?.revealed;
  const right = part.options.find((option) => option.correct)!;
  const lastPick = outcome?.picks?.at(-1);
  // The feedback on the latest wrong pick, which still matters once the answer is shown.
  const missed = lastPick !== undefined && !part.options[lastPick].correct ? part.options[lastPick] : null;
  const feedback = useRef<HTMLDivElement>(null);
  useEffect(() => {
    feedback.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [outcome?.attempts, outcome?.revealed]);
  return (
    <div className="thread-task">
      {part.story && <p className="thread-story">{part.story}</p>}
      <p className="thread-question">{part.question}</p>
      <div className="thread-options" role="group" aria-label="Answers">
        {part.options.map((option, index) => {
          const look = optionState(index, part, outcome);
          return (
            <button
              type="button"
              key={index}
              className="thread-option"
              data-state={look}
              disabled={done || look !== "open"}
              aria-keyshortcuts={String(index + 1)}
              onClick={() => playerStore.pick(index)}
            >
              <span className="thread-option-key" aria-hidden="true">
                {index + 1}
              </span>
              {option.text}
            </button>
          );
        })}
      </div>
      {!done && (
        <p className="thread-hint">
          Press 1 to {part.options.length}, or click an answer.{part.highlight.length > 0 && " Names are hidden on the model until you answer."}
        </p>
      )}
      <div ref={feedback}>
        {missed && !outcome?.correct && (
          <div className="thread-feedback" data-verdict="wrong" role="status" data-speak={`feedback-${part.id}-miss-${outcome?.attempts}`}>
            <strong>Not quite</strong>
            <StatementView statement={missed.feedback} />
          </div>
        )}
        {done && (
          <div className="thread-feedback" data-verdict={outcome?.correct ? "correct" : "revealed"} role="status" data-speak={`feedback-${part.id}-done`}>
            <strong>{outcome?.correct ? "Correct" : `The answer: ${right.text}`}</strong>
            <StatementView statement={right.feedback} />
          </div>
        )}
      </div>
      {!done && (outcome?.attempts ?? 0) > 0 && (
        <button type="button" className="thread-link" onClick={() => playerStore.reveal()}>
          Show me the answer
        </button>
      )}
    </div>
  );
}

/** One part of the session, as a card in the thread. Only the part on screen is open. */
function PartCard({ part, step, state }: { part: Part; step: number; state: PlayerState }) {
  const active = step === state.index;
  const card = useRef<HTMLElement>(null);
  useEffect(() => {
    if (active) card.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [active]);

  if (!active) {
    return (
      <button type="button" className="thread-card thread-card-closed" onClick={() => playerStore.goTo(step)}>
        <span className="thread-step">{step + 1}</span>
        <span className="thread-card-title">{part.title}</span>
        {isQuiz(part) && <span className="thread-card-note">{caseResult(state.outcomes[part.id])}</span>}
      </button>
    );
  }
  return (
    <article className="thread-card thread-card-open" ref={card} aria-current="step" data-speak={`part-${part.id}`}>
      <p className="thread-kind">
        {step + 1}. {KIND_NAMES[part.kind]}
      </p>
      <h3>{part.title}</h3>
      {/* The slider comes before the reading, so it is in reach without scrolling. */}
      {part.kind === "damage_slider" && <SliderControls part={part} at={state.damage[part.id] ?? part.start_at} />}
      {part.statements.map((statement, i) => (
        <StatementView statement={statement} key={i} />
      ))}
      {part.kind === "scene" && <SceneControls part={part} state={state} />}
      {part.kind === "code_animation" && <AnimationControls part={part} state={state} />}
      {part.kind === "click_case" && <CaseControls part={part} outcome={state.outcomes[part.id]} />}
      {part.kind === "multiple_choice" && <ChoiceControls part={part} outcome={state.outcomes[part.id]} />}
    </article>
  );
}

const RESULT_WORDS: Record<QuizResult["result"], string> = {
  first: "Right first time",
  later: "Right after a wrong try",
  shown: "Answer shown",
  skipped: "Skipped",
};

/** A right answer's feedback is written to be read just after a right answer, so it may open with "Right."; here it follows "Answer:". */
const withoutVerdict = (text: string) => text.replace(/^(right|correct)[.!,:]\s*/i, "");

/** What the right answer was, for a question or case the student did not get first time. */
function rightAnswer(part: ClickCase | MultipleChoice): Statement {
  if (part.kind === "multiple_choice") {
    const right = part.options.find((option) => option.correct)!;
    return { ...right.feedback, text: `${right.text}. ${withoutVerdict(right.feedback.text)}` };
  }
  return { ...part.feedback.correct, text: withoutVerdict(part.feedback.correct.text) };
}

function SummaryCard({ state }: { state: PlayerState }) {
  const session = state.session!;
  const summary = session.summary!;
  const quizzes = quizResults(session, state.outcomes);
  const firstTime = quizzes.filter((quiz) => quiz.result === "first").length;
  const followUp = followUpRequest(session, state.outcomes);
  const card = useRef<HTMLElement>(null);
  useEffect(() => {
    card.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, []);
  return (
    <article className="thread-card thread-card-open" ref={card} data-speak="summary">
      <p className="thread-kind">Summary</p>
      {quizzes.length > 0 && (
        <>
          <div className="thread-score">
            <p className="thread-score-line">
              <strong>
                {firstTime} of {quizzes.length}
              </strong>{" "}
              right first time
            </p>
            <ol className="thread-score-dots" aria-hidden="true">
              {quizzes.map((quiz) => (
                <li key={quiz.part.id} data-result={quiz.result} title={`${quiz.part.title}: ${RESULT_WORDS[quiz.result].toLowerCase()}`} />
              ))}
            </ol>
          </div>
          <ul className="thread-results">
            {quizzes.map((quiz) => (
              <li key={quiz.part.id} data-result={quiz.result}>
                <div className="thread-result-head">
                  <span className="thread-result-title">{quiz.part.title}</span>
                  <span className="thread-result-word">{RESULT_WORDS[quiz.result]}</span>
                </div>
                {quiz.result !== "first" && (
                  <>
                    <p className="thread-result-answer">
                      <span className="thread-result-label">Answer: </span>
                      {rightAnswer(quiz.part).text} <SourceTag source={rightAnswer(quiz.part).source} />
                    </p>
                    <button type="button" className="thread-link" onClick={() => playerStore.goTo(quiz.index)}>
                      Go back to it
                    </button>
                  </>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      <h4>Solid</h4>
      <ul className="thread-list">
        {summary.solid.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      <h4>Worth another look</h4>
      {summary.shaky.length > 0 ? (
        <ul className="thread-list">
          {summary.shaky.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : (
        <p>Nothing this time.</p>
      )}
      {followUp && (
        <button type="button" className="thread-follow-up" disabled={state.pending} onClick={() => startSession(followUp, null)}>
          Start a session on these
        </button>
      )}
      <h4>Sources used</h4>
      <ul className="thread-list thread-sources">
        {summary.sources.map((source, index) => (
          <li key={index}>
            <SourceTag source={source} spelledOut />
          </li>
        ))}
      </ul>
    </article>
  );
}

/** The names of these structures, in order, as one line. */
const namesOf = (structureIds: readonly string[]) => structureIds.map(displayName).join(", ");

/** The names of these structures, in order, each in a light pill. */
function AboutPills({ structureIds }: { structureIds: readonly string[] }) {
  return structureIds.map((id) => (
    <span className="about-pill" key={id}>
      {displayName(id)}
    </span>
  ));
}

/**
 * Send what the student typed mid-session, with what they have selected. What the answer
 * points to is selected only if they had nothing selected; otherwise their selection stays
 * and the answer offers "Show on model".
 */
function sendChat(text: string, step: number | null = null): void {
  void liveSessions.chat(text, selectionStore.getState().selected, step).then(selectIfNothing);
}

/** The microphone button's recording: idle, recording, then transcribing with the backend's Whisper until the text comes back. */
function useVoiceInput(onText: (text: string) => void) {
  const [state, setState] = useState<"idle" | "recording" | "transcribing">("idle");
  const [error, setError] = useState<string | null>(null);
  const recording = useRef<Recording | null>(null);
  const handler = useRef(onText);
  handler.current = onText;
  // Let go of the microphone if the box goes away mid-recording.
  useEffect(() => () => recording.current?.cancel(), []);
  const toggle = async () => {
    setError(null);
    if (state === "idle") {
      stopSpeaking(); // so the tutor's voice isn't recorded
      try {
        recording.current = await startRecording();
        setState("recording");
      } catch {
        setError("The microphone isn't available. Allow it for this page in the browser's address bar.");
      }
      return;
    }
    if (state !== "recording" || !recording.current) return;
    setState("transcribing");
    try {
      const clip = await recording.current.stop();
      recording.current = null;
      const said = await transcribe(clip);
      if (said) handler.current(said);
      else setError("Nothing was heard. Try again a little closer to the microphone.");
    } catch (failed) {
      setError(`Couldn't transcribe that: ${failed instanceof Error ? failed.message : String(failed)}`);
    } finally {
      setState("idle");
    }
  };
  return { state, error, toggle: () => void toggle() };
}

/** The voices on offer, again whenever the browser finishes loading its list (it loads after the page in Chrome). */
function useVoices(): SpeechSynthesisVoice[] {
  const [voices, setVoices] = useState(availableVoices);
  useEffect(() => {
    if (!canSpeak()) return;
    const update = () => setVoices(availableVoices());
    window.speechSynthesis.addEventListener("voiceschanged", update);
    return () => window.speechSynthesis.removeEventListener("voiceschanged", update);
  }, []);
  return voices;
}

const SAMPLE_LINE = "The right coronary artery starts above the right cusp of the aortic valve. It runs down the groove on the right side of the heart.";

/** Which voice reads the tutor and how fast, with a line to try them on. Closes on Escape or a click outside. */
function VoiceSettings({ onClose }: { onClose: () => void }) {
  const current = useVoice();
  const { voice, kokoroVoice, kokoro, kokoroFailed, rate } = current;
  const voices = useVoices();
  const engine = activeEngine(current);
  const panel = useRef<HTMLDivElement>(null);
  // Ask again on opening, in case the backend started after the page did.
  useEffect(() => void loadKokoroVoices(), []);
  useEffect(() => {
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Element | null;
      if (target && (panel.current?.contains(target) || target.closest(".thread-voice-more"))) return;
      onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);
  const best = voices[0]?.name;
  return (
    <div className="voice-panel" ref={panel} role="dialog" aria-label="Tutor voice">
      <label className="voice-field">
        <span>Voice</span>
        <select
          value={
            engine === "kokoro"
              ? `kokoro:${kokoroVoice && kokoroVoice !== kokoro?.[0]?.id && kokoro?.some((v) => v.id === kokoroVoice) ? kokoroVoice : ""}`
              : `browser:${voice && voices.some((v) => v.name === voice) ? voice : ""}`
          }
          onChange={(event) => {
            const [kind, ...rest] = event.target.value.split(":");
            const name = rest.join(":") || null;
            if (kind === "kokoro") voiceStore.setKokoroVoice(name);
            else voiceStore.setVoice(name);
            speak(SAMPLE_LINE);
          }}
        >
          {kokoro && kokoro.length > 0 && (
            <optgroup label="Natural voices (Kokoro)">
              {kokoro.map((v, i) => (
                <option key={v.id} value={i === 0 ? "kokoro:" : `kokoro:${v.id}`}>
                  {v.label}
                  {i === 0 ? " · recommended" : ""}
                </option>
              ))}
            </optgroup>
          )}
          {canSpeak() && (
            <optgroup label="This computer's voices">
              <option value="browser:">Best available{best ? ` (${best})` : ""}</option>
              {voices.map((v) => (
                <option key={v.name} value={`browser:${v.name}`}>
                  {v.name} · {v.lang}
                </option>
              ))}
            </optgroup>
          )}
        </select>
      </label>
      {kokoro === null && <p className="voice-note">Checking for the natural voices…</p>}
      {kokoroFailed && engine === "kokoro" && (
        <p className="voice-note voice-note-warn">The natural voice didn't answer, so this computer's voice read instead. Is the backend running?</p>
      )}
      <label className="voice-field">
        <span>
          Speed <output>{rate.toFixed(2).replace(/0$/, "")}×</output>
        </span>
        <input
          type="range"
          min={MIN_RATE}
          max={MAX_RATE}
          step={0.05}
          value={rate}
          onChange={(event) => voiceStore.setRate(Number(event.target.value))}
          onPointerUp={() => speak(SAMPLE_LINE)}
          onKeyUp={() => speak(SAMPLE_LINE)}
        />
        <span className="voice-scale" aria-hidden="true">
          <span>Slower</span>
          <span>Faster</span>
        </span>
      </label>
      <button type="button" className="voice-try" onClick={() => speak(SAMPLE_LINE)}>
        Play a sample
      </button>
      {engine === "browser" && (
        <p className="voice-tip">
          For a more natural voice on a Mac, download a Premium voice (such as Ava or Zoe) in System Settings › Accessibility › Spoken Content › System
          voice › Manage Voices, then reload this page.{kokoro && kokoro.length > 0 && " Or pick one of the natural voices above."}
        </p>
      )}
    </div>
  );
}

/** The speaker button in the thread's header: read the tutor aloud or not, and the voice's settings beside it. Switching it on reads what is open now. */
function VoiceToggle({ container }: { container: RefObject<HTMLElement | null> }) {
  const { on, speaking, kokoro } = useVoice();
  const [settings, setSettings] = useState(false);
  const closeSettings = useCallback(() => setSettings(false), []);
  useEffect(() => void loadKokoroVoices(), []);
  if (!canSpeak() && !kokoro?.length) return null;
  const toggle = () => {
    voiceStore.setOn(!on);
    if (!on) readCurrent(container.current);
  };
  const label = on ? "Stop reading the tutor aloud" : "Read the tutor aloud";
  return (
    <div className="thread-voice-group">
      <button type="button" className="thread-voice" aria-pressed={on} data-speaking={on && speaking} title={label} aria-label={label} onClick={toggle}>
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M11 5 6 9H3v6h3l5 4z" fill="currentColor" fillOpacity={on ? 0.15 : 0} />
          {on ? (
            <>
              <path className="thread-voice-wave" d="M15.5 8.5a5 5 0 0 1 0 7" />
              <path className="thread-voice-wave thread-voice-wave-2" d="M18.5 5.5a9 9 0 0 1 0 13" />
            </>
          ) : (
            <path d="m16 9 5 6M21 9l-5 6" />
          )}
        </svg>
      </button>
      <button
        type="button"
        className="thread-voice-more"
        aria-label="Voice and speed"
        title="Voice and speed"
        aria-expanded={settings}
        onClick={() => setSettings(!settings)}
      >
        <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      {settings && <VoiceSettings onClose={closeSettings} />}
    </div>
  );
}

/**
 * The box at the bottom of the thread: say what you need, and attach your notes as a PDF.
 * With `onReply` it sends what is typed there instead (an answer to the tutor, or a
 * message mid-session), and takes no file. `inSession` without `onReply` means a
 * session that can't be talked to, such as the built-in sample.
 */
function Composer({
  inSession,
  busy,
  onReply,
  sendsSelection = false,
  asksFromStep = false,
}: {
  inSession: boolean;
  busy: boolean;
  /** `step` is the step of the code animation on screen that goes with the message, counted from 0, or null. */
  onReply?: (text: string, step: number | null) => void;
  /** Whether what is selected on the model goes to the tutor with the message; then the box says what that is. */
  sendsSelection?: boolean;
  /**
   * Whether, while a code animation is on screen, the step it is on goes to the tutor with the message.
   * The box says which, and the student can take it off for that message. The animation pauses while they type.
   */
  asksFromStep?: boolean;
}) {
  const [text, setText] = useState("");
  const { selected } = useSelection();
  const about = sendsSelection ? selected : [];
  const shown = currentStep(usePlayer());
  const step = asksFromStep ? shown : null;
  // The step the student took off the message, as "part id:step"; another step goes with it again.
  const [leftOut, setLeftOut] = useState<string | null>(null);
  const withStep = step !== null && leftOut !== `${step.animation.id}:${step.step}`;
  // The animation this box paused when the student began to type, to play again if they leave it without sending anything.
  const pausedFor = useRef<string | null>(null);
  const pauseToType = () => {
    if (!step || step.paused) return;
    playerStore.setPaused(true);
    pausedFor.current = step.animation.id;
  };
  // The step's buttons leave the cursor in the box, so the animation doesn't play on from under the question.
  const keepTyping = (event: ReactMouseEvent) => event.preventDefault();
  const playOnIfNothingTyped = () => {
    const paused = pausedFor.current;
    pausedFor.current = null;
    if (paused === null || text.trim() !== "") return;
    if (currentStep(playerStore.getState())?.animation.id === paused) playerStore.setPaused(false);
  };
  const [notes, setNotes] = useState<File | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const blocked = (inSession && !onReply) || busy;
  const { microphone } = useVoice();
  useEffect(() => void loadKokoroVoices(), []); // it also says whether there is a microphone to offer
  const voice = useVoiceInput((said) => {
    setText((typed) => (typed.trim() === "" ? said : `${typed.trimEnd()} ${said}`));
    box.current?.focus();
  });
  // The box is as tall as what is typed in it, up to the three lines its styles allow; past that it scrolls.
  useLayoutEffect(() => {
    const area = box.current;
    if (!area) return;
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight}px`;
  }, [text]);
  const label = inSession
    ? onReply
      ? "Ask the tutor, or ask to go another way"
      : "The built-in sample can't answer questions"
    : onReply
      ? "Answer the tutor"
      : "What do you need to be ready for?";

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const request = text.trim();
    if (blocked || request === "") return;
    if (onReply) {
      onReply(request, withStep ? step.step : null);
      setText("");
      // The animation stays paused on the step asked about, for the answer to be read against; the next message has the step again.
      pausedFor.current = null;
      setLeftOut(null);
      return;
    }
    startSession(request, notes);
    setText("");
    setNotes(null);
  };
  // Enter sends, as it did when the box was one line; Shift+Enter starts a new line.
  const sendOnEnter = (event: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  };
  const pick = (event: ChangeEvent<HTMLInputElement>) => {
    setNotes(event.target.files?.[0] ?? null);
    // Clear the picker so choosing the same file again still counts as a change.
    event.target.value = "";
  };

  return (
    <form className="composer" onSubmit={submit}>
      {notes && (
        <p className="composer-file">
          <span>{notes.name}</span>
          <button type="button" aria-label={`Remove ${notes.name}`} title="Remove" onClick={() => setNotes(null)}>
            ×
          </button>
        </p>
      )}
      {about.length > 0 && (
        <p className="composer-about" title={`The tutor is told what you have selected: ${namesOf(about)}`}>
          <span className="about-label">Asking about:</span>
          <AboutPills structureIds={about} />
        </p>
      )}
      {step && withStep && (
        <p className="composer-about" title="The tutor is told which step of the animation you are asking from, and what it says">
          <span className="about-label">Asking from:</span>
          <span className="about-pill">
            Step {step.step + 1} of {step.animation.steps.length}: {step.animation.steps[step.step].title}
          </span>
          <button type="button" className="composer-step-off" onMouseDown={keepTyping} aria-label="Ask without this step" title="Ask without this step" onClick={() => setLeftOut(`${step.animation.id}:${step.step}`)}>
            ×
          </button>
        </p>
      )}
      {step && !withStep && (
        <p className="composer-about">
          <button type="button" className="composer-step-on" onMouseDown={keepTyping} title="The tutor is told which step of the animation you are asking from, and what it says" onClick={() => setLeftOut(null)}>
            + Ask from step {step.step + 1}
          </button>
        </p>
      )}
      {voice.state === "recording" && (
        <p className="composer-voice" role="status">
          <span className="composer-rec-dot" aria-hidden="true" />
          Listening… click the square when you're done.
        </p>
      )}
      {voice.error && (
        <p className="composer-voice composer-voice-error" role="alert">
          {voice.error}
        </p>
      )}
      <div className="composer-row">
        <input type="file" accept="application/pdf,.pdf" hidden ref={picker} onChange={pick} />
        <button
          type="button"
          className="composer-icon"
          disabled={blocked || onReply !== undefined}
          title="Attach your notes as a PDF"
          aria-label="Attach your notes as a PDF"
          onClick={() => picker.current?.click()}
        >
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
            <path d="M21 11.5l-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.9-8.9a3.7 3.7 0 0 1 5.2 5.2l-8.8 8.8a1.8 1.8 0 0 1-2.6-2.6l8.1-8.1" />
          </svg>
        </button>
        <textarea
          ref={box}
          rows={1}
          value={text}
          disabled={blocked}
          onChange={(event) => setText(event.target.value)}
          onFocus={pauseToType}
          onBlur={playOnIfNothingTyped}
          onKeyDown={sendOnEnter}
          placeholder={label}
          aria-label={label}
        />
        {microphone && canRecord() && (
          <button
            type="button"
            className="composer-icon composer-mic"
            data-state={voice.state}
            disabled={(blocked && voice.state === "idle") || voice.state === "transcribing"}
            title={voice.state === "recording" ? "Stop and transcribe" : voice.state === "transcribing" ? "Transcribing…" : "Speak instead of typing"}
            aria-label={voice.state === "recording" ? "Stop recording" : "Speak instead of typing"}
            aria-pressed={voice.state === "recording"}
            onClick={voice.toggle}
          >
            {voice.state === "transcribing" ? (
              <span className="composer-spinner" aria-hidden="true" />
            ) : voice.state === "recording" ? (
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                <rect x="5" y="5" width="14" height="14" rx="3" fill="currentColor" />
              </svg>
            ) : (
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <rect x="9" y="3" width="6" height="11" rx="3" />
                <path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" />
              </svg>
            )}
          </button>
        )}
        <button type="submit" className="composer-send" disabled={blocked || text.trim() === ""} aria-label={onReply ? "Send" : "Start the session"}>
          <svg
            viewBox="0 0 24 24"
            width="18"
            height="18"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M12 19V5M5 12l7-7 7 7" />
          </svg>
        </button>
      </div>
    </form>
  );
}

/** A reminder of what the student got wrong last time, with a way to go over it. */
function LastTimeNote({ remembered }: { remembered: LastTime }) {
  return (
    <div className="thread-last-time" role="note">
      <p>
        {remembered.line}
        {remembered.more > 0 && ` And ${remembered.more} more ${remembered.more === 1 ? "mistake" : "mistakes"} that day.`}
      </p>
      <button type="button" className="thread-suggestion" onClick={() => startSession(remembered.request, null)}>
        Go over {remembered.more > 0 ? "them" : "it"} again
      </button>
    </div>
  );
}

/** Shown before any session: what the tutor does and how to begin. */
function StartScreen({ state }: { state: PlayerState }) {
  // Whether the backend builds sessions with Claude or hands out its sample; unknown until it answers.
  const [source, setSource] = useState<"sample" | "agent" | null>(null);
  // The student's latest mistakes, if the backend remembers any (backend/app/learners.py).
  const [remembered, setRemembered] = useState<LastTime | null>(null);
  useEffect(() => {
    let cancelled = false;
    getTutorSource().then(
      (found) => !cancelled && setSource(found),
      () => undefined,
    );
    // Read again each time the start screen opens, so it includes the session just finished.
    void getLearnerMemory().then((memory) => !cancelled && setRemembered(lastTime(memory)));
    return () => {
      cancelled = true;
    };
  }, []);
  return (
    <div className="thread-start">
      <h2>What do you need to be ready for?</h2>
      <p>Tell the tutor a topic. It builds a study session on the model: it shows, asks you to click where, and explains from your notes and the atlas.</p>
      <SessionPicker disabled={state.pending} />
      {remembered && !state.pending && <LastTimeNote remembered={remembered} />}
      <div className="thread-try">
        <span className="thread-picker-label">Try</span>
        <div className="thread-try-row">
          <button type="button" className="thread-suggestion" disabled={state.pending} onClick={() => startSession(SUGGESTION, null)}>
            Blood supply of the heart
          </button>
          <button type="button" className="thread-suggestion thread-suggestion-quiet" disabled={state.pending} onClick={() => startSession("", null)}>
            Just explore the model
          </button>
        </div>
      </div>
      {state.pending && (
        <p className="thread-status" role="status">
          {source === "agent" ? "The tutor is reading and planning. This can take a minute…" : "Starting your session…"}
        </p>
      )}
      {state.pending && <WorkingNow state={state} />}
      {state.error && (
        <div className="thread-error" role="alert">
          <p>The session couldn't start. {state.error}</p>
          <button type="button" className="thread-link" onClick={startBuiltInSample}>
            Play the built-in sample instead
          </button>
        </div>
      )}
      {source === "agent" ? (
        <p className="thread-hint">Sessions are built by Claude for what you ask. Starting one takes about a minute and uses API credit.</p>
      ) : (
        <p className="thread-hint">
          The tutor is switched off. Whatever you ask, the backend replies with one hand-written sample session on the coronary arteries, and it doesn't read
          your notes.
        </p>
      )}
    </div>
  );
}

/** The student's words as a bubble, with what they had selected, and the step of the animation they asked from, under it when that went to the tutor too. */
function Said({ text, about, step }: { text: string; about?: readonly string[]; step?: AskedStep }) {
  const hasAbout = about !== undefined && about.length > 0;
  if (!hasAbout && !step) return <p className="thread-bubble">{text}</p>;
  return (
    <div className="thread-said">
      <p className="thread-bubble">{text}</p>
      {hasAbout && (
        <p className="thread-about">
          <span className="about-label">Asked about:</span>
          <AboutPills structureIds={about} />
        </p>
      )}
      {step && (
        <p className="thread-about">
          <span className="about-label">Asked from:</span>
          <span className="about-pill">
            Step {step.number} of {step.of}: {step.title}
          </span>
        </p>
      )}
    </div>
  );
}

/** Something said mid-session: the student's words as a bubble, the tutor's answer as a card with its sources. */
function MessageView({ message, speakId }: { message: SessionMessage; speakId?: string }) {
  if (message.from === "student") return <Said text={message.text} about={message.about} step={message.step} />;
  return (
    <article className="thread-card thread-card-open" data-speak={speakId}>
      <p className="thread-kind">Tutor</p>
      {message.text && <p>{message.text}</p>}
      {message.statements.map((statement, i) => (
        <StatementView statement={statement} key={i} />
      ))}
      {message.pointTo && message.pointTo.length > 0 && (
        <button type="button" className="thread-link" onClick={() => selectionStore.set(message.pointTo!)}>
          Show on model
        </button>
      )}
    </article>
  );
}

/**
 * The answers to the tutor's open question as buttons, then "Other", which opens a box
 * for an answer of the student's own. Escape closes the box again.
 */
function QuestionChoices({ options, onReply }: { options: readonly string[]; onReply: (text: string) => void }) {
  const [other, setOther] = useState(false);
  const [text, setText] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const answer = text.trim();
    if (answer !== "") onReply(answer);
  };
  return (
    <div className="thread-choices" role="group" aria-label="Answers">
      {options.map((option) => (
        <button type="button" className="thread-suggestion" key={option} onClick={() => onReply(option)}>
          {option}
        </button>
      ))}
      <button type="button" className="thread-suggestion thread-suggestion-other" aria-expanded={other} onClick={() => setOther(!other)}>
        Other
      </button>
      {other && (
        <form className="thread-other" onSubmit={submit}>
          <input
            type="text"
            autoFocus
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") setOther(false);
            }}
            placeholder="Type your own answer"
            aria-label="Your own answer"
          />
          <button type="submit" disabled={text.trim() === ""}>
            Send
          </button>
        </form>
      )}
    </div>
  );
}

/** Before the plan: the tutor's questions and the student's answers, with the open question's answers as buttons. */
function Conversation({ asking, state }: { asking: Asking; state: PlayerState }) {
  const reply = (text: string) => void liveSessions.reply(text).then(selectIfNothing);
  const scroll = useRef<HTMLDivElement>(null);
  useReadAloud(scroll);
  return (
    <aside className="thread" aria-label="Study session">
      <header className="thread-header">
        <h2>{asking.request}</h2>
        <p>Before planning</p>
        <VoiceToggle container={scroll} />
      </header>
      <div className="thread-scroll" ref={scroll}>
        <Said text={asking.request} about={asking.about} />
        {asking.chat.map((line, index) =>
          line.from === "student" ? (
            <p className="thread-bubble" key={index}>
              {line.text}
            </p>
          ) : (
            <article className="thread-card thread-card-open" key={index} data-speak={`asking-${index}`}>
              <p className="thread-kind">Tutor</p>
              <p>{line.text}</p>
            </article>
          ),
        )}
        {/* Keyed by the question, so a second question starts with "Other" closed and its box empty. */}
        {!state.pending && <QuestionChoices key={asking.chat.length} options={askOptions(asking.question)} onReply={reply} />}
        {state.pending && (
          <p className="thread-status" role="status">
            The tutor is thinking about your answer. This can take a minute…
          </p>
        )}
        {state.pending && <WorkingNow state={state} />}
        {state.error && (
          <div className="thread-error" role="alert">
            <p>{state.error}</p>
          </div>
        )}
      </div>
      <Composer inSession={false} busy={state.pending} onReply={reply} />
    </aside>
  );
}

/**
 * The session as a conversation beside the 3D view: the student's request, the
 * tutor's plan, then each part as a card, with the way forward and an input
 * box at the bottom.
 */
/**
 * The piece of work the student is waiting on, of those the tutor has under way:
 * a decision about their answers or the next part when they asked for it, otherwise
 * whatever began first. Parts further ahead are being built at the same time.
 */
function waitedOn(state: PlayerState): Working | null {
  const { working, session, index } = state;
  if (working.length === 0) return null;
  const current = session?.parts[index]?.id;
  // The part being fetched is the first one not yet received.
  const next = session?.plan[session.parts.length]?.part_id;
  return (
    working.find((item) => item.stage === `decide after ${current}`) ??
    working.find((item) => item.stage === `part ${next}`) ??
    working.find((item) => !item.stage.startsWith("part ")) ??
    working[0]
  );
}

/** What the tutor is doing, under the line that says it is busy. */
function WorkingNow({ state }: { state: PlayerState }) {
  const item = waitedOn(state);
  if (!item) return null;
  return (
    <p className="thread-working" aria-live="polite">
      <span className="thread-working-doing">{item.doing}</span>
      {item.detail && <span className="thread-working-detail">{item.detail}</span>}
      <span className="thread-working-time">{Math.round(item.seconds)} s</span>
    </p>
  );
}

/** Whether a key press is meant for a text box, a slider or another control rather than for the session. */
function typing(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));
}

/**
 * Keys for the session: 1 to 5 pick an answer to the question on screen, and
 * Enter moves on once nothing is waiting for an answer. Ignored while typing.
 */
function useSessionKeys(state: PlayerState): void {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || typing(event.target)) return;
      const part = currentPart(state);
      if (part?.kind === "multiple_choice" && questionIsOpen(state) && /^[1-9]$/.test(event.key)) {
        if (playerStore.pick(Number(event.key) - 1)) event.preventDefault();
        return;
      }
      // Enter on a focused button already presses it; otherwise it means Next.
      if (event.key === "Enter" && !(event.target instanceof HTMLButtonElement) && state.session && !state.pending && !quizIsOpen(state)) {
        event.preventDefault();
        void liveSessions.advance();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [state]);
}

export default function SessionThread() {
  const state = usePlayer();
  const { session, index } = state;
  const waiting = quizIsOpen(state);
  useSessionKeys(state);
  const scroll = useRef<HTMLDivElement>(null);
  useReadAloud(scroll);
  // Stop reading when the session is closed.
  useEffect(() => {
    if (!session) stopSpeaking();
  }, [session]);

  if (!session && state.asking) return <Conversation asking={state.asking} state={state} />;
  if (!session) {
    return (
      <aside className="thread" aria-label="Study session">
        <div className="thread-scroll">
          <StartScreen state={state} />
        </div>
        <Composer inSession={false} busy={state.pending} sendsSelection />
      </aside>
    );
  }

  const total = session.plan.length;
  const atSummary = index >= total;
  const reachedSummary = state.reached >= total && session.summary !== null;
  const shown = session.parts.slice(0, Math.min(state.reached, session.parts.length - 1) + 1);
  const next = () => void liveSessions.advance();
  // No plan: the student is exploring, asking about what they select. A plan may arrive later.
  const exploring = total === 0;
  const early = state.messages.filter((message) => message.after === -1);

  return (
    <aside className="thread" aria-label="Study session">
      <header className="thread-header">
        <h2>{session.request}</h2>
        <p>
          {exploring
            ? "Exploring · select structures and ask about them"
            : `${atSummary ? "Summary" : `Part ${Math.min(index + 1, total)} of ${total}`} · ${state.live ? "from the backend" : "built-in sample"}`}
        </p>
        {!exploring && total > 0 && (
          <div className="thread-progress" aria-hidden="true">
            <span style={{ width: `${(atSummary ? 1 : Math.min(index + 1, total) / total) * 100}%` }} />
          </div>
        )}
        <VoiceToggle container={scroll} />
      </header>

      <div className="thread-scroll" ref={scroll}>
        {/* What was said before any part: the request itself is among it, so it isn't shown twice. */}
        {early.length === 0 && !exploring && <p className="thread-bubble">{session.request}</p>}
        {exploring && early.length === 0 && (
          <article className="thread-card thread-card-open">
            <p className="thread-kind">Explore</p>
            <p>
              Click a structure on the model, Shift- or ⌘-click to add more, and ask about them below. Ask to be quizzed or taken through a topic whenever you
              like.
            </p>
          </article>
        )}
        {early.map((message, i) => (
          <MessageView message={message} key={i} speakId={`message-${state.messages.indexOf(message)}`} />
        ))}

        {!exploring && (
          <article className="thread-card thread-card-open">
            <p className="thread-kind">Plan</p>
            <ol className="thread-plan">
              {session.plan.map((item, step) => (
                <li key={item.part_id} data-done={step < index} aria-current={step === index ? "step" : undefined}>
                  {item.title}
                </li>
              ))}
            </ol>
            <details className="thread-scope">
              <summary>What the model can and can't show</summary>
              <h4>On the model</h4>
              <ul className="thread-list">
                {session.scope.can_show.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
              <h4>In words only</h4>
              <ul className="thread-list">
                {session.scope.words_only.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </details>
          </article>
        )}

        {shown.map((part, step) => (
          <Fragment key={part.id}>
            <PartCard part={part} step={step} state={state} />
            {state.messages
              .filter((message) => message.after >= 0 && Math.min(message.after, shown.length - 1) === step)
              .map((message, i) => (
                <MessageView message={message} key={i} speakId={`message-${state.messages.indexOf(message)}`} />
              ))}
          </Fragment>
        ))}
        {reachedSummary &&
          (atSummary ? (
            <SummaryCard state={state} />
          ) : (
            <button type="button" className="thread-card thread-card-closed" onClick={() => playerStore.goTo(total)}>
              <span className="thread-card-title">Summary</span>
            </button>
          ))}
        {state.pending && (
          <p className="thread-status" role="status">
            {state.messages.at(-1)?.from === "student"
              ? "The tutor is answering…"
              : session.parts.length === 0
                ? "Preparing the first part…"
                : "Preparing what comes next…"}
          </p>
        )}
        {state.pending && <WorkingNow state={state} />}
        {state.error && (
          <div className="thread-error" role="alert">
            <p>{state.error}</p>
          </div>
        )}
      </div>

      {exploring ? (
        <nav className="thread-nav" aria-label="Leave">
          <button type="button" onClick={() => playerStore.close()}>
            Finish
          </button>
        </nav>
      ) : (
        <nav className="thread-nav" aria-label="Move through the session">
          <button type="button" disabled={index === 0 || state.pending} onClick={() => playerStore.back()}>
            Back
          </button>
          {atSummary ? (
            <button type="button" className="thread-primary" onClick={() => playerStore.close()}>
              Finish
            </button>
          ) : (
            <button type="button" className={waiting ? undefined : "thread-primary"} disabled={state.pending} onClick={next}>
              {state.pending ? "Loading…" : state.error ? "Try again" : waiting ? "Skip" : index === total - 1 ? "See the summary" : "Next"}
            </button>
          )}
        </nav>
      )}
      <Composer inSession busy={state.pending} onReply={state.live ? sendChat : undefined} sendsSelection={state.live} asksFromStep={state.live} />
    </aside>
  );
}
