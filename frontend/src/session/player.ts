import { useSyncExternalStore } from "react";
import type { Working } from "../api.ts";
import type { ClickPlace } from "../selection/store.ts";
import type { Answer, ChoiceAnswer, ClickAnswer, ClickCase, CodeAnimation, MultipleChoice, Part, PlanItem, Question, Scene, SessionInPlay, Statement, Summary } from "./format.ts";
import { grade, type Clicked } from "./grade.ts";

/** How a click case or a multiple-choice question stands for the student. */
export interface CaseOutcome {
  /** How many times they have clicked or picked. */
  attempts: number;
  correct: boolean;
  /** True once they asked to be shown the answer. */
  revealed: boolean;
  /** Feedback for the latest click, or null before the first. */
  statement: Statement | null;
  /** The latest click, so a wrong one can be marked on the model. Always null for a question. */
  lastClick: Clicked | null;
  /** For a question, the options picked so far, in order, counted from 0. */
  picks?: number[];
}

/** One line of what the tutor and the student said before the plan. */
export interface ChatLine {
  from: "tutor" | "student";
  text: string;
}

/** A session whose tutor is waiting for the student to answer a question before it plans. */
export interface Asking {
  session_id: string;
  request: string;
  /** What has been said so far, oldest first; the last line is the tutor's open question. */
  chat: ChatLine[];
  question: Question;
  /** Structures the student had selected when they made the request, which went to the tutor with it. Left out when nothing was. */
  about?: string[];
}

/** Something said during a session, shown in the thread after the part it was said on. */
export interface SessionMessage {
  from: "student" | "tutor";
  /** The student's words, or a tutor's line that has no source (a question it asked). Empty for a sourced answer. */
  text: string;
  statements: Statement[];
  /** Index of the part on screen when it was said, or -1 if said before any part (while exploring). */
  after: number;
  /** Structures the tutor's answer points to; empty for the student. */
  pointTo?: string[];
  /**
   * Structures the student had selected when they said it, which went to the tutor with
   * their words; shown under the message. Left out when nothing was selected.
   */
  about?: string[];
  /** The step of the code animation the student asked from, which went to the tutor with their words; shown under the message. */
  step?: AskedStep;
}

/** A step of a code animation, as a question asked from it names it: counted from 1, of how many, and its title. */
export interface AskedStep {
  number: number;
  of: number;
  title: string;
}

export interface PlayerState {
  /** Set while the tutor waits for an answer before planning; `session` is null until it has planned. */
  readonly asking: Asking | null;
  /** The session being played, or null when none is. */
  readonly session: SessionInPlay | null;
  /** True when the parts come from the backend one at a time; false for a recorded session held in full. */
  readonly live: boolean;
  /** True while waiting for the backend: starting a session, or fetching the next part or the summary. */
  readonly pending: boolean;
  /** What went wrong with the last request to the backend, in words for the student; null when nothing did. */
  readonly error: string | null;
  /** Identifies this play-through, so it can be kept in the history and reopened. */
  readonly runId: string | null;
  /** When this play-through began, as milliseconds since 1970. */
  readonly startedAt: number;
  /** Index of the part on screen. Equal to the number of parts once the summary is showing. */
  readonly index: number;
  /** The furthest index reached so far. Parts up to here are shown in the thread. */
  readonly reached: number;
  /** Where the damage point sits on each slider part, by part id. */
  readonly damage: Readonly<Record<string, number>>;
  /**
   * Which beat each scene is on, and which step each code animation, by part id,
   * counted from 0. One not yet opened is on its first.
   */
  readonly beats: Readonly<Record<string, number>>;
  /** Scenes and code animations the student has paused, by part id. They play on their own unless paused. */
  readonly paused: Readonly<Record<string, boolean>>;
  /** How each click case and multiple-choice question stands, by part id. */
  readonly outcomes: Readonly<Record<string, CaseOutcome>>;
  /** Every click on a case and pick on a question, oldest first, in the shape sent to the backend. */
  readonly answers: readonly Answer[];
  /** What the student and the tutor said during the session, oldest first. */
  readonly messages: readonly SessionMessage[];
  /** While waiting for the backend, what the tutor is doing, as it last reported. Empty otherwise. */
  readonly working: readonly Working[];
}

export const IDLE: PlayerState = {
  asking: null,
  session: null,
  live: false,
  pending: false,
  error: null,
  runId: null,
  startedAt: 0,
  index: 0,
  reached: 0,
  damage: {},
  beats: {},
  paused: {},
  outcomes: {},
  answers: [],
  messages: [],
  working: [],
};

/**
 * What has to be fetched before the student can move on from the part on
 * screen: the next part, the summary, or nothing because it is already here.
 */
export function nextNeeds(state: PlayerState): "part" | "summary" | null {
  const { session, index } = state;
  if (!session) return null;
  if (index + 1 < session.plan.length) return index + 1 < session.parts.length ? null : "part";
  return session.summary === null ? "summary" : null;
}

/** The part on screen, or null when no session is playing or the summary is showing. */
export function currentPart(state: PlayerState): Part | null {
  return state.session?.parts[state.index] ?? null;
}

/** True while a case is waiting for a click: not yet answered correctly, and the answer not shown. */
/** The scene on screen and which beat it is on, or null when the part on screen is not a scene. */
export function currentBeat(state: PlayerState): { scene: Scene; beat: number; paused: boolean } | null {
  const part = currentPart(state);
  if (part?.kind !== "scene") return null;
  return { scene: part, ...placeIn(state, part.id, part.beats.length) };
}

/** The code animation on screen and which step it is on, or null when the part on screen is not one. */
export function currentStep(state: PlayerState): { animation: CodeAnimation; step: number; paused: boolean } | null {
  const part = currentPart(state);
  if (part?.kind !== "code_animation") return null;
  const { beat, paused } = placeIn(state, part.id, part.steps.length);
  return { animation: part, step: beat, paused };
}

function placeIn(state: PlayerState, partId: string, count: number): { beat: number; paused: boolean } {
  // A history entry saved before scenes existed has neither field.
  const beat = Math.max(0, Math.min(count - 1, state.beats?.[partId] ?? 0));
  return { beat, paused: state.paused?.[partId] ?? false };
}

/** The part on screen if the student walks through it step by step: a scene's beats or a code animation's steps. */
function stepped(state: PlayerState): { id: string; count: number; at: number; paused: boolean } | null {
  const scene = currentBeat(state);
  if (scene) return { id: scene.scene.id, count: scene.scene.beats.length, at: scene.beat, paused: scene.paused };
  const animation = currentStep(state);
  if (animation) return { id: animation.animation.id, count: animation.animation.steps.length, at: animation.step, paused: animation.paused };
  return null;
}

export function caseIsOpen(state: PlayerState): boolean {
  const part = currentPart(state);
  if (part?.kind !== "click_case") return false;
  const outcome = state.outcomes[part.id];
  return !outcome?.correct && !outcome?.revealed;
}

/**
 * Wrong picks on a multiple-choice question before its answer is shown. Without
 * a limit a student can guess through every option and learn little from it. The
 * answer is also shown once a wrong pick leaves only one option. The backend
 * counts the same way (MAX_WRONG_PICKS in backend/app/sessions.py).
 */
export const MAX_WRONG_PICKS = 2;

/** True when this many picks on a question with this many options means its answer should now be shown. */
export function outOfPicks(wrong: number, options: number): boolean {
  return wrong >= MAX_WRONG_PICKS || options - wrong <= 1;
}

/** True while a multiple-choice question is waiting for a pick: not yet answered correctly, and the answer not shown. */
export function questionIsOpen(state: PlayerState): boolean {
  const part = currentPart(state);
  if (part?.kind !== "multiple_choice") return false;
  const outcome = state.outcomes[part.id];
  return !outcome?.correct && !outcome?.revealed;
}

/** How the student did on one case or question, for the summary. */
export interface QuizResult {
  part: ClickCase | MultipleChoice;
  /** Index of the part in the session, to go back to it. */
  index: number;
  /** "first": right on the first try; "later": right after wrong tries; "shown": the answer was shown; "skipped": never answered. */
  result: "first" | "later" | "shown" | "skipped";
  attempts: number;
}

/** Every case and question in the session, in order, with how the student did on it. */
export function quizResults(session: SessionInPlay, outcomes: PlayerState["outcomes"]): QuizResult[] {
  return session.parts.flatMap((part, index) => {
    if (part.kind !== "click_case" && part.kind !== "multiple_choice") return [];
    const outcome = outcomes[part.id];
    const attempts = outcome?.attempts ?? 0;
    const result = outcome?.correct ? (attempts <= 1 ? "first" : "later") : outcome?.revealed ? "shown" : "skipped";
    return [{ part, index, result, attempts }];
  });
}

/**
 * What to ask for in a follow-up session on what went less well: the summary's
 * shaky topics, or, if it names none, the questions not right first time.
 * Null when there is nothing to go over.
 */
export function followUpRequest(session: SessionInPlay, outcomes: PlayerState["outcomes"]): string | null {
  const topics = session.summary?.shaky.length
    ? session.summary.shaky
    : quizResults(session, outcomes)
        .filter((quiz) => quiz.result !== "first")
        .map((quiz) => quiz.part.title);
  if (topics.length === 0) return null;
  return `Go over these again with me: ${topics.join("; ")}`;
}

/** True while the part on screen is a case or question still waiting for an answer. */
export function quizIsOpen(state: PlayerState): boolean {
  return caseIsOpen(state) || questionIsOpen(state);
}

/**
 * True while names on the model would give an answer away: a case asking for a
 * place, or a question about what is highlighted.
 */
export function namesHidden(state: PlayerState): boolean {
  const part = currentPart(state);
  return caseIsOpen(state) || (part?.kind === "multiple_choice" && part.highlight.length > 0 && questionIsOpen(state));
}

/**
 * Plays a recorded session: which part is on screen, where the slider is, and
 * how each case was answered.
 *
 * Lives outside React, like the selection: the 3D stage and the session panel
 * both follow it. It only keeps state; drawing is done by `Stage`.
 */
export class PlayerStore {
  private state: PlayerState = IDLE;
  private readonly listeners = new Set<() => void>();
  private readonly now: () => number;
  /** When the part on screen appeared, for timing an answer. */
  private shownAt = 0;

  constructor(now: () => number = () => performance.now() / 1000) {
    this.now = now;
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): PlayerState => this.state;

  /** Begin a session at its first part. A live session may start with no parts yet. */
  start(session: SessionInPlay, live = false): void {
    this.shownAt = this.now();
    const startedAt = Date.now();
    this.update({ ...IDLE, session, live, startedAt, runId: `${session.session_id}-${startedAt.toString(36)}` });
  }

  /** Add a part that has arrived from the backend. A part already held is ignored. */
  addPart(part: Part): void {
    const { session } = this.state;
    if (!session || session.parts.some((held) => held.id === part.id)) return;
    if (session.parts.length === 0) this.shownAt = this.now();
    this.update({ ...this.state, session: { ...session, parts: [...session.parts, part] } });
  }

  /** Swap in a new version of a part the session already has, as when the tutor rewrites an animation that stopped. */
  replacePart(part: Part): void {
    const { session } = this.state;
    if (!session || !session.parts.some((held) => held.id === part.id)) return;
    this.update({ ...this.state, session: { ...session, parts: session.parts.map((held) => (held.id === part.id ? part : held)) } });
  }

  /** Replace the plan, when the backend sends a changed one. */
  setPlan(plan: PlanItem[]): void {
    const { session } = this.state;
    if (session) this.update({ ...this.state, session: { ...session, plan } });
  }

  /** Add the summary, once the backend has sent it. */
  setSummary(summary: Summary): void {
    const { session } = this.state;
    if (session) this.update({ ...this.state, session: { ...session, summary } });
  }

  /** Replace what has been said during the session. */
  setMessages(messages: readonly SessionMessage[]): void {
    this.update({ ...this.state, messages });
  }

  /** Show the tutor's question, or clear it. */
  setAsking(asking: Asking | null): void {
    this.update({ ...this.state, asking });
  }

  setPending(pending: boolean): void {
    // What the tutor was doing is stale once nothing is being waited for.
    if (pending !== this.state.pending) this.update({ ...this.state, pending, working: pending ? this.state.working : [] });
  }

  /** What the tutor is doing, as the backend last reported it while the student waits. */
  setWorking(working: readonly Working[]): void {
    if (working.length === 0 && this.state.working.length === 0) return;
    this.update({ ...this.state, working });
  }

  setError(error: string | null): void {
    if (error !== this.state.error) this.update({ ...this.state, error });
  }

  /** Reopen a play-through exactly as it was left, e.g. from the history. */
  restore(saved: PlayerState): void {
    this.shownAt = this.now();
    this.update(saved);
  }

  /** Stop playing and clear any error. The heart is reset. */
  close(): void {
    if (this.state !== IDLE) this.update(IDLE);
  }

  next(): void {
    this.goTo(this.state.index + 1);
  }

  back(): void {
    this.goTo(this.state.index - 1);
  }

  /**
   * Jump to a part by index. One past the last part is the summary. Only what
   * has arrived can be shown: the summary needs every part and the summary itself.
   */
  goTo(index: number): void {
    const { session } = this.state;
    if (!session) return;
    const total = session.plan.length;
    const complete = session.parts.length >= total && session.summary !== null;
    const last = complete ? total : Math.max(0, session.parts.length - 1);
    const clamped = Math.max(0, Math.min(last, index));
    if (clamped === this.state.index) return;
    this.shownAt = this.now();
    this.update({ ...this.state, index: clamped, reached: Math.max(this.state.reached, clamped) });
  }

  /** Where the damage point is on the slider part on screen, or null if that part is not a slider. */
  damageAt(): number | null {
    const part = currentPart(this.state);
    return part?.kind === "damage_slider" ? (this.state.damage[part.id] ?? part.start_at) : null;
  }

  /** Move the damage point on the slider part on screen, kept inside its track. */
  setDamage(at: number): void {
    const part = currentPart(this.state);
    if (part?.kind !== "damage_slider") return;
    const clamped = Math.max(part.track.from, Math.min(part.track.to, at));
    if (clamped === this.damageAt()) return;
    this.update({ ...this.state, damage: { ...this.state.damage, [part.id]: clamped } });
  }

  /** Go to a beat of the scene on screen, or a step of the code animation, kept inside it. */
  setBeat(beat: number): void {
    const current = stepped(this.state);
    if (!current) return;
    const clamped = Math.max(0, Math.min(current.count - 1, beat));
    if (clamped === current.at) return;
    this.update({ ...this.state, beats: { ...this.state.beats, [current.id]: clamped } });
  }

  /** Pause the scene or code animation on screen, or let it play on its own again. */
  setPaused(paused: boolean): void {
    const current = stepped(this.state);
    if (!current || current.paused === paused) return;
    this.update({ ...this.state, paused: { ...this.state.paused, [current.id]: paused } });
  }

  /** Play the scene or code animation on screen again from its first step. */
  replay(): void {
    const current = stepped(this.state);
    if (!current) return;
    this.update({
      ...this.state,
      beats: { ...this.state.beats, [current.id]: 0 },
      paused: { ...this.state.paused, [current.id]: false },
    });
  }

  /**
   * A click on the model while a case is waiting for one. Grades it and records
   * the answer. Returns false, and does nothing, when no case is open.
   */
  answer(structureId: string, place: ClickPlace): boolean {
    const part = currentPart(this.state);
    if (part?.kind !== "click_case" || !caseIsOpen(this.state)) return false;
    const clicked: Clicked = { structureId, piece: place.vessel?.pieceId ?? null, at: place.vessel?.along ?? null };
    const result = grade(part, clicked);
    const attempts = (this.state.outcomes[part.id]?.attempts ?? 0) + 1;
    const answer: ClickAnswer = {
      part_id: part.id,
      attempt: attempts,
      structure_id: structureId,
      point: place.point,
      piece: clicked.piece,
      at: clicked.at,
      correct: result.correct,
      seconds: this.now() - this.shownAt,
    };
    const outcome: CaseOutcome = { attempts, correct: result.correct, revealed: false, statement: result.statement, lastClick: clicked };
    this.update({
      ...this.state,
      outcomes: { ...this.state.outcomes, [part.id]: outcome },
      answers: [...this.state.answers, answer],
    });
    return true;
  }

  /**
   * A pick on the multiple-choice question on screen. Grades it and records the
   * answer. Returns false, and does nothing, when no question is open, the
   * option does not exist or it was already picked.
   */
  pick(choice: number): boolean {
    const part = currentPart(this.state);
    if (part?.kind !== "multiple_choice" || !questionIsOpen(this.state)) return false;
    const option = part.options[choice];
    const before = this.state.outcomes[part.id];
    if (!option || before?.picks?.includes(choice)) return false;
    const attempts = (before?.attempts ?? 0) + 1;
    const answer: ChoiceAnswer = { part_id: part.id, attempt: attempts, choice, correct: option.correct, seconds: this.now() - this.shownAt };
    const picks = [...(before?.picks ?? []), choice];
    // Too many wrong picks: show the answer, with the right option's feedback.
    const revealed = !option.correct && outOfPicks(picks.length, part.options.length);
    const outcome: CaseOutcome = {
      attempts,
      correct: option.correct,
      revealed,
      statement: revealed ? part.options.find((candidate) => candidate.correct)!.feedback : option.feedback,
      lastClick: null,
      picks,
    };
    this.update({
      ...this.state,
      outcomes: { ...this.state.outcomes, [part.id]: outcome },
      answers: [...this.state.answers, answer],
    });
    return true;
  }

  /** Show the answer to the case or question on screen. It then stops taking answers. */
  reveal(): void {
    const part = currentPart(this.state);
    if (!quizIsOpen(this.state) || (part?.kind !== "click_case" && part?.kind !== "multiple_choice")) return;
    const before = this.state.outcomes[part.id];
    const outcome: CaseOutcome = {
      attempts: before?.attempts ?? 0,
      correct: false,
      revealed: true,
      statement: part.kind === "click_case" ? part.feedback.correct : part.options.find((option) => option.correct)!.feedback,
      lastClick: null,
      ...(before?.picks ? { picks: before.picks } : {}),
    };
    this.update({ ...this.state, outcomes: { ...this.state.outcomes, [part.id]: outcome } });
  }

  private update(next: PlayerState): void {
    this.state = next;
    this.listeners.forEach((listener) => listener());
  }
}

export const playerStore = new PlayerStore();

export function usePlayer(): PlayerState {
  return useSyncExternalStore(playerStore.subscribe, playerStore.getState);
}
