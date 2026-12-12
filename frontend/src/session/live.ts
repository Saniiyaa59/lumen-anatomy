import * as backend from "../api.ts";
import { animationStatus, type AnimationStatusStore } from "./animation.ts";
import type { SessionOptions } from "./options.ts";
import {
  checkChatReply,
  checkPart,
  checkQuestion,
  checkStart,
  checkSummary,
  isTutorQuestion,
  type ChatReply,
  type Part,
  type PlanItem,
  type SessionStart,
  type Summary,
  type TutorQuestion,
} from "./format.ts";
import { currentPart, nextNeeds, playerStore, type ChatLine, type PlayerState, type PlayerStore, type SessionMessage } from "./player.ts";

/** The backend calls a live session makes; lets tests pass a stand-in. */
export type SessionApi = Pick<typeof backend, "startSession" | "replyToTutor" | "chat" | "nextPart" | "sendAnswer" | "finishSession"> &
  Partial<Pick<typeof backend, "getProgress" | "repairPart">>;

/** How often to ask what the tutor is doing while waiting for it. */
const PROGRESS_EVERY_MS = 1000;

/** A key for asking about a session's progress before the backend has given it an id. */
function newProgressKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

/** Refuse a reply that does not fit the format or the loaded model, saying what is wrong with it. */
function mustFit(problems: string[], what: string): void {
  if (problems.length > 0) throw new Error(`The backend sent ${what} that doesn't fit the format: ${problems[0]}`);
}

function toBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    // The result is "data:application/pdf;base64,<data>".
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(new Error("The notes file couldn't be read."));
    reader.readAsDataURL(file);
  });
}

/**
 * Runs a session against the backend: starts it, fetches each part when the
 * student reaches it and the summary at the end, and sends back their answers.
 *
 * The player still holds all the state; this only decides when to ask the
 * backend and feeds what comes back into the player. A recorded session never
 * needs the backend, so for one of those `advance` simply steps on.
 */
/** Whether the part on screen is a question or case the student got wrong at least once: after the last part, the tutor may add one. */
function missedLast(state: PlayerState): boolean {
  const part = currentPart(state);
  if (part?.kind !== "click_case" && part?.kind !== "multiple_choice") return false;
  return state.answers.some((answer) => answer.part_id === part.id && !answer.correct);
}

export class LiveSessions {
  private readonly player: PlayerStore;
  private readonly api: SessionApi;
  private readonly status: AnimationStatusStore;
  /** How many answers of each play-through have been sent, by run id. */
  private readonly sent = new Map<string, number>();
  /** Animations the tutor has been asked to rewrite, as "run id/part id". Each gets one go. */
  private readonly repairs = new Set<string>();
  /** Parts of each play-through that arrived but didn't fit the format, by run id. They count as had, so the backend moves on past them. */
  private readonly refused = new Map<string, number>();

  constructor(player: PlayerStore, api: SessionApi = backend, status: AnimationStatusStore = animationStatus) {
    this.player = player;
    this.api = api;
    this.status = status;
    player.subscribe(this.sendNewAnswers);
    status.subscribe(this.repairStoppedAnimation);
  }

  /**
   * Start a session from what the student asked for and, optionally, their notes as a PDF.
   * An empty request opens the model to explore. `selected` is what they have selected on
   * the model, which goes to the tutor with the request so "this" can be understood; with
   * nothing asked it is left out. Returns the structures the tutor's answer points to, if
   * its first reply was an answer, for the caller to select.
   */
  async start(request: string, notes: (Blob & { name: string }) | null, options?: SessionOptions, selected: readonly string[] = []): Promise<string[]> {
    this.player.close();
    this.player.setPending(true);
    try {
      const upload = notes ? { filename: notes.name, data: await toBase64(notes) } : null;
      const key = newProgressKey();
      const about = request.trim() === "" ? [] : [...selected];
      const reply = await this.watching(key, () => this.api.startSession(request, upload, key, options, about));
      return await this.open(reply, [], about);
    } catch (error) {
      this.player.setError(messageOf(error));
      return [];
    } finally {
      this.player.setPending(false);
    }
  }

  /** Answer the tutor's question. It replies with a plan, and the first part is fetched, or with one more question. */
  async reply(text: string): Promise<string[]> {
    const { asking, pending } = this.player.getState();
    if (!asking || pending) return [];
    this.player.setError(null);
    this.player.setAsking({ ...asking, chat: [...asking.chat, { from: "student", text }] });
    this.player.setPending(true);
    try {
      const reply = await this.watching(asking.session_id, () => this.api.replyToTutor(asking.session_id, text));
      return await this.open(reply, [...asking.chat, { from: "student", text }], asking.about ?? []);
    } catch (error) {
      // The backend forgets a reply that failed, so take it back off the screen too.
      this.player.setAsking(asking);
      this.player.setError(messageOf(error));
      return [];
    } finally {
      this.player.setPending(false);
    }
  }

  /**
   * Say something to the tutor mid-session. The answer appears in the thread, and the plan
   * changes if the tutor changed it. Returns the structures the answer points to, for
   * the caller to select, or an empty list if it failed. `step` is the step of the code
   * animation on screen the student is asking from, counted from 0, or null to ask without
   * one; it goes with the message only if the part on screen is an animation with that step.
   */
  async chat(text: string, selected: readonly string[], step: number | null = null): Promise<string[]> {
    const state = this.player.getState();
    const { session, live, runId, pending } = state;
    if (!session || !live || pending) return [];
    const before = state.messages;
    const after = session.parts.length === 0 ? -1 : state.index;
    const part = currentPart(state);
    const shown = step !== null && part?.kind === "code_animation" ? part.steps[step] : undefined;
    const asked = shown && part?.kind === "code_animation" ? { number: step! + 1, of: part.steps.length, title: shown.title } : undefined;
    this.player.setError(null);
    this.player.setMessages([...before, { from: "student", text, statements: [], after, ...(selected.length > 0 && { about: [...selected] }), ...(asked && { step: asked }) }]);
    this.player.setPending(true);
    try {
      const message = { text, selected, part_id: part?.id ?? null, ...(asked && { step: step! }) };
      const reply = await this.watching(session.session_id, () => this.api.chat(session.session_id, message));
      if (!this.isCurrent(runId)) return [];
      mustFit(checkChatReply(reply), "an answer");
      const { statements, point_to, plan } = reply as ChatReply;
      this.player.setPlan(plan);
      const said = this.player.getState().messages;
      this.player.setMessages([...said, { from: "tutor", text: "", statements, after, pointTo: point_to }]);
      // Exploring until now, and the tutor has planned a session: fetch its first part.
      if (session.parts.length === 0 && plan.length > 0) await this.fetchPart(runId);
      return point_to;
    } catch (error) {
      if (this.isCurrent(runId)) {
        // The backend keeps nothing from a failed message, so take it back off the screen too.
        this.player.setMessages(before);
        this.player.setError(messageOf(error));
      }
      return [];
    } finally {
      if (this.isCurrent(runId)) this.player.setPending(false);
    }
  }

  /**
   * Act on the reply that opens a session: show the tutor's question, or begin the session and fetch its first part.
   * `about` is what the student had selected when they made the request; it is kept with the request, to show under it.
   */
  private async open(reply: unknown, chat: ChatLine[], about: string[]): Promise<string[]> {
    if (isTutorQuestion(reply)) {
      mustFit(checkQuestion(reply), "a question");
      const { session_id, request, question } = reply as TutorQuestion;
      this.player.setAsking({ session_id, request, question, chat: [...chat, { from: "tutor", text: question.text }], ...(about.length > 0 && { about }) });
      return [];
    }
    mustFit(checkStart(reply), "a session");
    const { answer, ...start } = reply as SessionStart;
    this.player.start({ ...start, parts: [], summary: null }, true);
    // Keep what was said before the session opened: the request, any questions and answers, and the tutor's answer.
    const said: SessionMessage[] = chat.map((line) => ({ from: line.from, text: line.text, statements: [], after: -1 }));
    if (answer) said.push({ from: "tutor", text: "", statements: answer.statements, after: -1, pointTo: answer.point_to });
    // The request alone is drawn from the session, so it is only kept here when something goes with it.
    if (said.length > 0 || about.length > 0) this.player.setMessages([{ from: "student", text: start.request, statements: [], after: -1, ...(about.length > 0 && { about }) }, ...said]);
    // With no plan the student is exploring: there is no part to fetch.
    if (start.plan.length === 0) return answer?.point_to ?? [];
    const { runId } = this.player.getState();
    this.player.setPending(true);
    await this.fetchPart(runId);
    return [];
  }

  /** Move on from the part on screen, fetching the next part or the summary first if it isn't here yet. */
  async advance(): Promise<void> {
    const state = this.player.getState();
    if (!state.session || state.pending) return;
    const needs = state.live ? nextNeeds(state) : null;
    // A live session that failed to load its first part has nothing to step on from.
    const stuckAtStart = state.live && state.session.parts.length === 0;
    if (needs === null && !stuckAtStart) {
      this.player.next();
      return;
    }
    const { runId } = state;
    this.player.setError(null);
    this.player.setPending(true);
    try {
      if (stuckAtStart || needs === "part") {
        await this.fetchPart(runId);
      } else if (missedLast(state) && (await this.fetchPart(runId, true))) {
        // The tutor added a part after the last one, for what the student got wrong; the summary comes after it.
      } else {
        const sessionId = state.session.session_id;
        const summary = await this.watching(sessionId, () => this.api.finishSession(sessionId));
        mustFit(checkSummary(summary), "a summary");
        if (this.isCurrent(runId)) this.player.setSummary(summary as Summary);
      }
      if (this.isCurrent(runId) && !stuckAtStart) this.player.next();
    } catch (error) {
      if (this.isCurrent(runId)) this.player.setError(messageOf(error));
    } finally {
      if (this.isCurrent(runId)) this.player.setPending(false);
    }
  }

  /**
   * Do some work against the backend, asking every second meanwhile what the tutor
   * is doing so the student can see it. `key` is the session id, or the key sent
   * when starting. What it reports is cleared when the work is done.
   */
  private async watching<T>(key: string, work: () => Promise<T>): Promise<T> {
    const getProgress = this.api.getProgress;
    if (!getProgress) return work();
    let done = false;
    const ask = () =>
      void getProgress(key).then((working) => {
        if (!done) this.player.setWorking(working);
      });
    const timer = setInterval(ask, PROGRESS_EVERY_MS);
    try {
      return await work();
    } finally {
      done = true;
      clearInterval(timer);
      this.player.setWorking([]);
    }
  }

  /** True while the play-through a request was made for is still the one on screen. */
  private isCurrent(runId: string | null): boolean {
    return this.player.getState().runId === runId;
  }

  /** Fetch the next part and add it. With `mayBeNone`, no part left is not an error; returns whether a part came. */
  private async fetchPart(runId: string | null, mayBeNone = false): Promise<boolean> {
    const session = this.player.getState().session;
    if (!session) return false;
    const sessionId = session.session_id;
    const have = session.parts.length + (runId === null ? 0 : (this.refused.get(runId) ?? 0));
    const reply = (await this.watching(sessionId, () => this.api.nextPart(sessionId, have))) as { part?: unknown; plan?: unknown } | null;
    // The student may have opened another session while this was on its way.
    if (!this.isCurrent(runId)) return false;
    if (reply?.part == null) {
      if (mayBeNone) return false;
      throw new Error("The backend has no more parts for this session.");
    }
    const problems = checkPart(reply.part);
    if (problems.length > 0 && runId !== null) this.refused.set(runId, (this.refused.get(runId) ?? 0) + 1);
    mustFit(problems, "a part");
    if (Array.isArray(reply.plan)) this.player.setPlan(reply.plan as PlanItem[]);
    this.player.addPart(reply.part as Part);
    return true;
  }

  /**
   * An animation's code stopped with an error. In a live session, tell the backend, which has
   * the tutor rewrite it; then swap the part in and run it again. Once per animation: if the
   * rewrite fails too, or the backend has nothing to rewrite it with, the error stays on screen.
   */
  private readonly repairStoppedAnimation = () => {
    const { error, fixing } = this.status.getState();
    const state = this.player.getState();
    const part = currentPart(state);
    const repairPart = this.api.repairPart;
    if (error === null || fixing || !repairPart || !state.session || !state.live || part?.kind !== "code_animation") return;
    const { runId } = state;
    const sessionId = state.session.session_id;
    const key = `${runId}/${part.id}`;
    if (this.repairs.has(key)) return;
    this.repairs.add(key);
    this.status.setFixing(true);
    void this.watching(sessionId, () => repairPart(sessionId, part.id, error))
      .then((reply) => {
        if (!this.isCurrent(runId)) return;
        const fixed = (reply as { part?: unknown } | null)?.part;
        mustFit(checkPart(fixed), "a part");
        this.player.replacePart(fixed as Part);
        // Still looking at it: run the new code. Otherwise it runs when they come back.
        if (currentPart(this.player.getState())?.id === part.id) this.status.replay();
      })
      .catch(() => undefined) // nothing more to try: the error the student already sees stays
      .finally(() => this.status.setFixing(false));
  };

  /** Send each new answer of a live session to the backend, once. */
  private readonly sendNewAnswers = () => {
    const { session, live, runId, answers } = this.player.getState();
    if (!session || !live || !runId) return;
    // A new play-through is first seen with no answers. One first seen with some
    // was reopened from the history, and those were sent before.
    const already = this.sent.get(runId) ?? answers.length;
    this.sent.set(runId, answers.length);
    for (const answer of answers.slice(already)) {
      this.api.sendAnswer(session.session_id, answer).catch((error: unknown) => {
        if (this.isCurrent(runId)) this.player.setError(`Your answer couldn't be sent: ${messageOf(error)}`);
      });
    }
  };
}

export const liveSessions = new LiveSessions(playerStore);
