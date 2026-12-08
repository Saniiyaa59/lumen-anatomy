import { centerlines } from "../centerlines.ts";
import { getGroup, getStructure, region } from "../registry.ts";

/**
 * The shape of a study session as it travels between the backend and the
 * browser. Described field by field in docs/session_format.md; keep the two in
 * step. Field names are snake_case to match the JSON, and distances are metres
 * along a centre-line piece, as in centerlines.json.
 */

export const SESSION_FORMAT = "lumen.session/0.1";

/** Where a fact came from. Every piece of text the student reads has one. */
export type Source =
  | { type: "notes"; file: string; page: number }
  | { type: "atlas"; article: string; url: string | null }
  | { type: "web"; title: string; url: string }
  /** Measured on the 3D model itself, e.g. a length. */
  | { type: "model" }
  /** Written by the tutor from what it knows of anatomy. Not checked against any text, and shown as such. */
  | { type: "tutor" };

/**
 * What to call an atlas source when showing it: the title of the page it links
 * to. Several atlas entries hold a whole page under one structure's name (the
 * entry "Left ventricle" is the page "Ventricle (heart)", about both ventricles),
 * so the entry's name can mislabel a fact. Falls back to the entry's name when
 * there is no link or the link is not to a Wikipedia article.
 */
export function atlasTitle(source: { article: string; url: string | null }): string {
  const match = source.url?.match(/^https?:\/\/[a-z]+\.wikipedia\.org\/wiki\/([^#?]+)/);
  if (!match) return source.article;
  try {
    return decodeURIComponent(match[1]).replace(/_/g, " ");
  } catch {
    return source.article;
  }
}

export interface Statement {
  text: string;
  source: Source;
}

/** A place on a vessel: a centre-line piece and a distance along it. */
export interface Place {
  piece: string;
  at: number;
}

/** Part of one centre-line piece. */
export interface Region {
  piece: string;
  from: number;
  to: number;
}

export const SIDES = ["anterior", "posterior", "left", "right", "superior", "inferior"] as const;
export type Side = (typeof SIDES)[number];

/** What the camera should show. The viewer works out the camera position. */
export interface View {
  /** Structure ids to frame. */
  look_at: string[];
  /** The side to look from, or null to let the viewer pick one where they can be seen. */
  side: Side | null;
}

interface PartBase {
  id: string;
  title: string;
  view: View;
  /** What is hidden for this part, e.g. what is in the way: structure ids, or group ids to hide everything in a group. */
  hide: string[];
  /** What the student reads, in order. */
  statements: Statement[];
}

/** The model turns, hides what is in the way and highlights structures. */
export interface Demonstration extends PartBase {
  kind: "demonstration";
  highlight: string[];
}

/** A pulse runs along a vessel. With no end it spreads into every branch beyond the start. */
export interface Pulse extends PartBase {
  kind: "pulse";
  from: Place;
  to: Place | null;
}

/** The student drags a damage point along one piece; everything beyond it greys out. */
export interface DamageSlider extends PartBase {
  kind: "damage_slider";
  track: Region;
  start_at: number;
  /** Text shown while the damage point is inside a zone. */
  zones: { regions: Region[]; statement: Statement }[];
}

/** Where on the model a click counts: stretches of vessel and/or whole structures. */
export interface Target {
  regions: Region[];
  structures: string[];
}

/** A short patient story; the student clicks where the problem is. */
export interface ClickCase extends PartBase {
  kind: "click_case";
  /** An invented patient, so it has no source. The facts behind the answer are in `feedback`. */
  story: string;
  question: string;
  /** `tolerance` is how far past the end of a region a click still counts, in metres. */
  answer: Target & { tolerance: number };
  feedback: {
    correct: Statement;
    wrong: Statement;
    /** Wrong places that deserve their own explanation. */
    near_misses: (Target & { statement: Statement })[];
  };
}

/** One answer to a multiple-choice question, with what the student reads after picking it. */
export interface Option {
  /** Short, e.g. "Right coronary artery". An answer, not a claim, so it has no source. */
  text: string;
  correct: boolean;
  /** Why this answer is right or wrong. */
  feedback: Statement;
}

/**
 * A question with a few answers to pick from, exactly one right. With
 * `highlight` it asks about what is marked on the model, which is how the
 * student is asked to name a structure; without, it quizzes what the model
 * can't show.
 */
export interface MultipleChoice extends PartBase {
  kind: "multiple_choice";
  highlight: string[];
  /** An invented patient, so it has no source; null for a plain question. */
  story: string | null;
  question: string;
  options: Option[];
}

/**
 * How a tint marks a structure: what the beat is about, something set against it, or
 * the blood it carries (oxygen-poor blue, oxygen-rich red, as in the atlas).
 */
export const TINT_ROLES = ["focus", "compare", "oxygen_poor", "oxygen_rich"] as const;
export type TintRole = (typeof TINT_ROLES)[number];

/**
 * One thing a scene's beat does on the model. Tints, fades and labels last until a
 * later beat changes them; a pulse or a blockage runs only during its own beat.
 */
export type SceneAction =
  | { do: "tint"; structures: string[]; role: TintRole }
  | { do: "untint"; structures: string[] }
  /** 0 hides, 1 shows fully again; ids may be groups. */
  | { do: "fade"; structures: string[]; opacity: number }
  | { do: "label"; structures: string[] }
  | { do: "unlabel"; structures: string[] }
  /** Until `unghost`, everything the beats are not acting on is drawn see-through at this opacity. */
  | { do: "ghost"; opacity: number }
  | { do: "unghost" }
  /** A short caption for this beat, pinned to a place on a vessel or to a structure (exactly one). */
  | { do: "note"; text: string; at?: Place | null; structure?: string | null }
  /**
   * With no end, the pulse spreads into every branch beyond the start. With `reverse`
   * it runs back toward the start instead: blood in a vein flows toward its trunk.
   */
  | { do: "pulse"; from: Place; to: Place | null; reverse?: boolean }
  /** Everything beyond the blockage greys out. */
  | { do: "block"; at: Place };

export const SCENE_ACTIONS = ["tint", "untint", "fade", "label", "unlabel", "ghost", "unghost", "note", "pulse", "block"] as const satisfies readonly SceneAction["do"][];

/** One step of a scene: the camera moves (or stays), the actions run, and the statements show. */
export interface Beat {
  view: View | null;
  actions: SceneAction[];
  statements: Statement[];
  /** How long the beat plays before the next one, when the scene plays on its own. */
  seconds: number;
}

/** Limits on a scene, as in backend/app/session_schemas.py. */
export const MIN_BEATS = 2;
export const MAX_BEATS = 8;
export const MAX_ACTIONS = 6;
export const MAX_BEAT_STATEMENTS = 3;
export const MIN_BEAT_SECONDS = 1;
export const MAX_BEAT_SECONDS = 20;
export const MAX_SCENE_SECONDS = 90;
export const MIN_GHOST = 0.05;
export const MAX_GHOST = 0.6;
export const MAX_NOTE_CHARS = 32;

/** A short animation in beats. `view` and `hide` are how it opens; `statements` are read before the first beat. */
export interface Scene extends PartBase {
  kind: "scene";
  beats: Beat[];
}

/** Limits on a code animation, as in backend/app/session_schemas.py. */
export const MAX_CODE_CHARS = 40000;
export const MIN_STEPS = 2;
export const MAX_STEPS = 12;
export const MAX_STEP_TITLE_CHARS = 60;
export const MAX_STEP_STATEMENTS = 4;
export const MIN_STEP_SECONDS = 2;
export const MAX_STEP_SECONDS = 30;

/** One step of a code animation: what the student reads while the code shows that step. */
export interface AnimationStep {
  title: string;
  statements: Statement[];
  /** How long the step plays before the next one, when the animation plays on its own. */
  seconds: number;
}

/**
 * An animation written as JavaScript for this session, played by session/animation.ts,
 * which says what the code is given and what it must return. `view` and `hide` are how
 * the part opens; the code takes it from there. The student walks through `steps`: the
 * code is told which one is showing and each has its own statements. The part's own
 * `statements` are an introduction and may be empty. `skills` is the code of the saved
 * skills the code calls as `skills.<name>` (session/skills.ts); it may be left out.
 */
/** A saved skill as a part carries it: its name and its code, one JavaScript function expression (session/skills.ts). */
export interface SkillSource {
  name: string;
  code: string;
}

/** What a skill may be called: a JavaScript name. */
export const SKILL_NAME = /^[A-Za-z_$][\w$]*$/;

export interface CodeAnimation extends PartBase {
  kind: "code_animation";
  code: string;
  steps: AnimationStep[];
  skills?: SkillSource[];
}

export type Part = Demonstration | Pulse | DamageSlider | ClickCase | MultipleChoice | Scene | CodeAnimation;

export const PART_KINDS = ["demonstration", "pulse", "damage_slider", "click_case", "multiple_choice", "scene", "code_animation"] as const satisfies readonly Part["kind"][];

/** A multiple-choice question has two to five options. */
export const MIN_OPTIONS = 2;
export const MAX_OPTIONS = 5;

export interface PlanItem {
  part_id: string;
  title: string;
  kind: Part["kind"];
}

/** What the agent can show on the model and what it can only explain in words. */
export interface Scope {
  can_show: string[];
  words_only: string[];
}

export interface Summary {
  solid: string[];
  shaky: string[];
  sources: Source[];
}

/** The tutor's answer when the student's first message was a question rather than a request for a session. */
export interface OpeningAnswer {
  statements: Statement[];
  point_to: string[];
}

/**
 * The backend's first reply: what it understood and what it plans. An empty plan
 * means the student is exploring: they ask about what they select, and a plan
 * arrives only if they ask for one.
 */
export interface SessionStart {
  format: typeof SESSION_FORMAT;
  session_id: string;
  region: string;
  request: string;
  scope: Scope;
  plan: PlanItem[];
  /** The tutor's answer, when the first message was a question. */
  answer?: OpeningAnswer;
}

/** A question the tutor asks before it plans, when it can't tell what to cover. */
export interface Question {
  text: string;
  /** Answers the student can pick with one click. The app adds "Other" after them, with a box to type in. */
  options: string[];
}

/** How many of a question's answers are shown as buttons, before "Other". */
export const MAX_ASK_OPTIONS = 3;

/**
 * The answers to show as buttons under a question from the tutor. The backend sends at most
 * three and never "Other"; a session saved before that rule may hold more, or an "Other" of
 * its own, which would sit beside the app's.
 */
export function askOptions(question: Question): string[] {
  return question.options.filter((option) => option.trim().toLowerCase() !== "other").slice(0, MAX_ASK_OPTIONS);
}

/** The backend's first reply when the tutor asks something before planning. Answered with `/reply`. */
export interface TutorQuestion {
  format: typeof SESSION_FORMAT;
  session_id: string;
  region: string;
  request: string;
  question: Question;
}

/** A whole session in one file: the start, every part and the summary. Used for the sample and for replaying. */
export interface RecordedSession extends SessionStart {
  parts: Part[];
  summary: Summary;
}

/**
 * A session while it is being played. From the backend the parts arrive one at
 * a time and the summary last, so there may be fewer parts than plan items and
 * no summary yet. A recorded session is one where everything has arrived.
 */
export interface SessionInPlay extends SessionStart {
  parts: Part[];
  summary: Summary | null;
}

/** What the browser sends after each click on a case. */
export interface ClickAnswer {
  part_id: string;
  /** 1 for the first try. */
  attempt: number;
  structure_id: string;
  /** The exact point clicked, in the model's frame. */
  point: [number, number, number];
  /** For a vessel, where on it; both null otherwise. */
  piece: string | null;
  at: number | null;
  correct: boolean;
  /** Time from the case appearing to the click. */
  seconds: number;
}

/** What the browser sends after each pick on a multiple-choice question. */
export interface ChoiceAnswer {
  part_id: string;
  /** 1 for the first try. */
  attempt: number;
  /** Which option, counted from 0 in the order the part lists them. */
  choice: number;
  correct: boolean;
  /** Time from the question appearing to the pick. */
  seconds: number;
}

/** Any answer the student gives: a click on a case or a pick on a question. */
export type Answer = ClickAnswer | ChoiceAnswer;

/** Slack when comparing distances with a piece's length, for rounding in the files. */
const EPSILON = 1e-4;

type Fields = Record<string, unknown>;

/** How many entries a list field has, whether or not they are valid. Used so one bad entry is reported once, not also as "empty". */
function listed(fields: Fields, key: string): number {
  const value = fields[key];
  return Array.isArray(value) ? value.length : 0;
}

/** Collects everything wrong with a session, each with the path to the field. */
class Check {
  readonly problems: string[] = [];

  fail(path: string, message: string): void {
    this.problems.push(`${path}: ${message}`);
  }

  object(value: unknown, path: string): Fields | null {
    if (typeof value === "object" && value !== null && !Array.isArray(value)) return value as Fields;
    this.fail(path, "must be an object");
    return null;
  }

  text(fields: Fields, key: string, path: string): string | null {
    const value = fields[key];
    if (typeof value === "string" && value.trim() !== "") return value;
    this.fail(`${path}.${key}`, "must be a non-empty string");
    return null;
  }

  number(fields: Fields, key: string, path: string): number | null {
    const value = fields[key];
    if (typeof value === "number" && Number.isFinite(value)) return value;
    this.fail(`${path}.${key}`, "must be a number");
    return null;
  }

  list(fields: Fields, key: string, path: string): unknown[] {
    const value = fields[key];
    if (Array.isArray(value)) return value;
    this.fail(`${path}.${key}`, "must be a list");
    return [];
  }

  texts(fields: Fields, key: string, path: string): string[] {
    const items = this.list(fields, key, path);
    items.forEach((item, i) => {
      if (typeof item !== "string" || item.trim() === "") this.fail(`${path}.${key}[${i}]`, "must be a non-empty string");
    });
    return items.filter((item): item is string => typeof item === "string");
  }

  structures(fields: Fields, key: string, path: string): string[] {
    const ids = this.texts(fields, key, path);
    ids.forEach((id, i) => {
      if (!getStructure(id)) this.fail(`${path}.${key}[${i}]`, `"${id}" is not a structure in this region`);
    });
    return ids;
  }

  /** Ids that may each be a structure or an atlas group. */
  structuresOrGroups(fields: Fields, key: string, path: string): void {
    this.texts(fields, key, path).forEach((id, i) => {
      if (!getStructure(id) && !getGroup(id)) this.fail(`${path}.${key}[${i}]`, `"${id}" is not a structure or a group in this region`);
    });
  }

  source(value: unknown, path: string): void {
    const fields = this.object(value, path);
    if (!fields) return;
    switch (fields.type) {
      case "notes": {
        this.text(fields, "file", path);
        const page = this.number(fields, "page", path);
        if (page !== null && (!Number.isInteger(page) || page < 1)) this.fail(`${path}.page`, "must be a page number, 1 or more");
        break;
      }
      case "atlas":
        this.text(fields, "article", path);
        if (fields.url !== null) this.link(fields, path);
        break;
      case "web":
        this.text(fields, "title", path);
        this.link(fields, path);
        break;
      case "model":
      case "tutor":
        break;
      default:
        this.fail(`${path}.type`, 'must be "notes", "atlas", "web", "model" or "tutor"');
    }
  }

  private link(fields: Fields, path: string): void {
    const url = this.text(fields, "url", path);
    if (url !== null && !/^https?:\/\//.test(url)) this.fail(`${path}.url`, "must start with http:// or https://");
  }

  statement(value: unknown, path: string): void {
    const fields = this.object(value, path);
    if (!fields) return;
    this.text(fields, "text", path);
    this.source(fields.source, `${path}.source`);
  }

  place(value: unknown, path: string): Place | null {
    const fields = this.object(value, path);
    if (!fields) return null;
    const piece = this.text(fields, "piece", path);
    const at = this.number(fields, "at", path);
    if (piece === null || at === null) return null;
    const length = centerlines.piece(piece)?.length;
    if (length === undefined) {
      this.fail(`${path}.piece`, `"${piece}" is not a centre-line piece in this region`);
      return null;
    }
    if (at < 0 || at > length + EPSILON) {
      this.fail(`${path}.at`, `${at} is outside the piece, which is ${length} m long`);
      return null;
    }
    return { piece, at };
  }

  region(value: unknown, path: string): Region | null {
    const fields = this.object(value, path);
    if (!fields) return null;
    const piece = this.text(fields, "piece", path);
    const from = this.number(fields, "from", path);
    const to = this.number(fields, "to", path);
    if (piece === null || from === null || to === null) return null;
    const length = centerlines.piece(piece)?.length;
    if (length === undefined) {
      this.fail(`${path}.piece`, `"${piece}" is not a centre-line piece in this region`);
      return null;
    }
    if (from < 0 || to > length + EPSILON || from >= to) {
      this.fail(path, `from ${from} to ${to} is not a stretch of the piece, which is ${length} m long`);
      return null;
    }
    return { piece, from, to };
  }

  regions(fields: Fields, key: string, path: string): Region[] {
    return this.list(fields, key, path)
      .map((item, i) => this.region(item, `${path}.${key}[${i}]`))
      .filter((item): item is Region => item !== null);
  }

  target(fields: Fields, path: string): Target {
    return { regions: this.regions(fields, "regions", path), structures: this.structures(fields, "structures", path) };
  }

  view(value: unknown, path: string): void {
    const fields = this.object(value, path);
    if (!fields) return;
    if (this.structures(fields, "look_at", path).length === 0) this.fail(`${path}.look_at`, "must name at least one structure");
    if (fields.side !== null && !SIDES.includes(fields.side as Side)) {
      this.fail(`${path}.side`, `must be null or one of ${SIDES.join(", ")}`);
    }
  }

  part(value: unknown, path: string): { id: string; kind: string } | null {
    const fields = this.object(value, path);
    if (!fields) return null;
    const id = this.text(fields, "id", path);
    this.text(fields, "title", path);
    this.view(fields.view, `${path}.view`);
    this.structuresOrGroups(fields, "hide", path);
    const statements = this.list(fields, "statements", path);
    statements.forEach((item, i) => this.statement(item, `${path}.statements[${i}]`));

    switch (fields.kind) {
      case "demonstration":
        this.structures(fields, "highlight", path);
        if (statements.length === 0) this.fail(`${path}.statements`, "a demonstration needs at least one statement");
        break;
      case "pulse":
        this.pulse(fields, path);
        break;
      case "damage_slider": {
        const track = this.region(fields.track, `${path}.track`);
        const start = this.number(fields, "start_at", path);
        if (track && start !== null && (start < track.from || start > track.to)) {
          this.fail(`${path}.start_at`, `${start} is outside the track (${track.from} to ${track.to})`);
        }
        this.list(fields, "zones", path).forEach((zone, i) => {
          const zonePath = `${path}.zones[${i}]`;
          const zoneFields = this.object(zone, zonePath);
          if (!zoneFields) return;
          this.regions(zoneFields, "regions", zonePath);
          if (listed(zoneFields, "regions") === 0) this.fail(`${zonePath}.regions`, "must name at least one stretch");
          this.statement(zoneFields.statement, `${zonePath}.statement`);
        });
        break;
      }
      case "click_case":
        this.clickCase(fields, path);
        break;
      case "multiple_choice":
        this.multipleChoice(fields, path);
        break;
      case "scene":
        this.scene(fields, path);
        break;
      case "code_animation": {
        // Only the size of the code is checked here: whether it runs is found out by running it.
        const code = this.text(fields, "code", path);
        if (code !== null && code.length > MAX_CODE_CHARS) this.fail(`${path}.code`, `is ${code.length} characters long; the most allowed is ${MAX_CODE_CHARS}`);
        this.animationSteps(fields, path);
        // Left out by a part that calls none, and by every part saved before there were skills.
        if (fields.skills !== undefined) {
          this.list(fields, "skills", path).forEach((skill, i) => {
            const skillPath = `${path}.skills[${i}]`;
            const skillFields = this.object(skill, skillPath);
            if (!skillFields) return;
            const name = this.text(skillFields, "name", skillPath);
            if (name !== null && !SKILL_NAME.test(name)) this.fail(`${skillPath}.name`, "is not a name a skill can have");
            const skillCode = this.text(skillFields, "code", skillPath);
            if (skillCode !== null && skillCode.length > MAX_CODE_CHARS) this.fail(`${skillPath}.code`, `is ${skillCode.length} characters long; the most allowed is ${MAX_CODE_CHARS}`);
          });
        }
        break;
      }
      default:
        this.fail(`${path}.kind`, `must be one of ${PART_KINDS.join(", ")}`);
    }
    return id === null || typeof fields.kind !== "string" ? null : { id, kind: fields.kind };
  }

  summary(value: unknown, path: string): void {
    const fields = this.object(value, path);
    if (!fields) return;
    this.texts(fields, "solid", path);
    this.texts(fields, "shaky", path);
    this.list(fields, "sources", path).forEach((item, i) => this.source(item, `${path}.sources[${i}]`));
  }

  /** A pulse's `from` and `to`, with the end further along the vessel than the start. */
  private pulse(fields: Fields, path: string): void {
    const from = this.place(fields.from, `${path}.from`);
    const to = fields.to === null ? null : this.place(fields.to, `${path}.to`);
    if (from && to) {
      const beyond = centerlines.beyond(from.piece, from.at);
      const reached = beyond.some((stretch) => stretch.pieceId === to.piece && to.at >= stretch.from - EPSILON);
      if (!reached) this.fail(`${path}.to`, "is not further along the vessel than the start, so a pulse can't run there");
    }
  }

  private scene(fields: Fields, path: string): void {
    const beats = this.list(fields, "beats", path);
    if (Array.isArray(fields.beats) && (beats.length < MIN_BEATS || beats.length > MAX_BEATS)) {
      this.fail(`${path}.beats`, `must have ${MIN_BEATS} to ${MAX_BEATS} beats`);
    }
    let total = 0;
    beats.forEach((beat, i) => {
      const beatPath = `${path}.beats[${i}]`;
      const beatFields = this.object(beat, beatPath);
      if (!beatFields) return;
      if (beatFields.view !== null) this.view(beatFields.view, `${beatPath}.view`);
      const actions = this.list(beatFields, "actions", beatPath);
      if (actions.length > MAX_ACTIONS) this.fail(`${beatPath}.actions`, `may have at most ${MAX_ACTIONS} actions`);
      actions.forEach((action, j) => this.sceneAction(action, `${beatPath}.actions[${j}]`));
      const blocks = actions.filter((action) => (action as Fields | null)?.do === "block").length;
      if (blocks > 1) this.fail(`${beatPath}.actions`, `a beat may have one blockage, not ${blocks}`);
      const statements = this.list(beatFields, "statements", beatPath);
      if (statements.length > MAX_BEAT_STATEMENTS) this.fail(`${beatPath}.statements`, `may have at most ${MAX_BEAT_STATEMENTS} statements`);
      statements.forEach((statement, j) => this.statement(statement, `${beatPath}.statements[${j}]`));
      if (beatFields.view === null && actions.length === 0 && statements.length === 0) {
        this.fail(beatPath, "a beat must move the camera, do something or say something");
      }
      const seconds = this.number(beatFields, "seconds", beatPath);
      if (seconds !== null) {
        if (seconds < MIN_BEAT_SECONDS || seconds > MAX_BEAT_SECONDS) {
          this.fail(`${beatPath}.seconds`, `must be ${MIN_BEAT_SECONDS} to ${MAX_BEAT_SECONDS}`);
        }
        total += seconds;
      }
    });
    if (total > MAX_SCENE_SECONDS) this.fail(`${path}.beats`, `last ${total} s; a scene may last at most ${MAX_SCENE_SECONDS} s`);
  }

  private animationSteps(fields: Fields, path: string): void {
    const steps = this.list(fields, "steps", path);
    if (Array.isArray(fields.steps) && (steps.length < MIN_STEPS || steps.length > MAX_STEPS)) {
      this.fail(`${path}.steps`, `must have ${MIN_STEPS} to ${MAX_STEPS} steps`);
    }
    steps.forEach((step, i) => {
      const stepPath = `${path}.steps[${i}]`;
      const stepFields = this.object(step, stepPath);
      if (!stepFields) return;
      const title = this.text(stepFields, "title", stepPath);
      if (title !== null && title.length > MAX_STEP_TITLE_CHARS) {
        this.fail(`${stepPath}.title`, `is ${title.length} characters long; the most allowed is ${MAX_STEP_TITLE_CHARS}`);
      }
      const statements = this.list(stepFields, "statements", stepPath);
      if (Array.isArray(stepFields.statements) && (statements.length < 1 || statements.length > MAX_STEP_STATEMENTS)) {
        this.fail(`${stepPath}.statements`, `must have 1 to ${MAX_STEP_STATEMENTS} statements`);
      }
      statements.forEach((statement, j) => this.statement(statement, `${stepPath}.statements[${j}]`));
      const seconds = this.number(stepFields, "seconds", stepPath);
      if (seconds !== null && (seconds < MIN_STEP_SECONDS || seconds > MAX_STEP_SECONDS)) {
        this.fail(`${stepPath}.seconds`, `must be ${MIN_STEP_SECONDS} to ${MAX_STEP_SECONDS}`);
      }
    });
  }

  private sceneAction(value: unknown, path: string): void {
    const fields = this.object(value, path);
    if (!fields) return;
    const named = (groups: boolean) => {
      if (groups) this.structuresOrGroups(fields, "structures", path);
      else this.structures(fields, "structures", path);
      if (listed(fields, "structures") === 0 && Array.isArray(fields.structures)) this.fail(`${path}.structures`, "must name at least one structure");
    };
    switch (fields.do) {
      case "tint":
        named(false);
        if (!TINT_ROLES.includes(fields.role as TintRole)) this.fail(`${path}.role`, `must be one of ${TINT_ROLES.join(", ")}`);
        break;
      case "untint":
      case "label":
      case "unlabel":
        named(false);
        break;
      case "fade": {
        named(true);
        const opacity = this.number(fields, "opacity", path);
        if (opacity !== null && (opacity < 0 || opacity > 1)) this.fail(`${path}.opacity`, "must be 0 to 1");
        break;
      }
      case "ghost": {
        const opacity = this.number(fields, "opacity", path);
        if (opacity !== null && (opacity < MIN_GHOST || opacity > MAX_GHOST)) this.fail(`${path}.opacity`, `must be ${MIN_GHOST} to ${MAX_GHOST}`);
        break;
      }
      case "unghost":
        break;
      case "note": {
        const text = this.text(fields, "text", path);
        if (text !== null && text.length > MAX_NOTE_CHARS) this.fail(`${path}.text`, `must be at most ${MAX_NOTE_CHARS} characters`);
        const pinnedAt = fields.at !== undefined && fields.at !== null;
        const pinnedOn = fields.structure !== undefined && fields.structure !== null;
        if (pinnedAt === pinnedOn) this.fail(path, "must be pinned to `at` (a place on a vessel) or to `structure`, exactly one of them");
        else if (pinnedAt) this.place(fields.at, `${path}.at`);
        else if (typeof fields.structure !== "string" || !getStructure(fields.structure)) this.fail(`${path}.structure`, `"${String(fields.structure)}" is not a structure in this region`);
        break;
      }
      case "pulse":
        this.pulse(fields, path);
        if (fields.reverse !== undefined && typeof fields.reverse !== "boolean") this.fail(`${path}.reverse`, "must be true or false");
        break;
      case "block":
        this.place(fields.at, `${path}.at`);
        break;
      default:
        this.fail(`${path}.do`, `must be one of ${SCENE_ACTIONS.join(", ")}`);
    }
  }

  private multipleChoice(fields: Fields, path: string): void {
    this.structures(fields, "highlight", path);
    if (fields.story !== null) this.text(fields, "story", path);
    this.text(fields, "question", path);
    const options = this.list(fields, "options", path);
    if (Array.isArray(fields.options) && (options.length < MIN_OPTIONS || options.length > MAX_OPTIONS)) {
      this.fail(`${path}.options`, `must have ${MIN_OPTIONS} to ${MAX_OPTIONS} options`);
    }
    let right = 0;
    const seen = new Set<string>();
    options.forEach((option, i) => {
      const optionPath = `${path}.options[${i}]`;
      const optionFields = this.object(option, optionPath);
      if (!optionFields) return;
      const text = this.text(optionFields, "text", optionPath);
      if (text !== null) {
        const key = text.trim().toLowerCase();
        if (seen.has(key)) this.fail(`${optionPath}.text`, "is the same as another option's");
        seen.add(key);
      }
      if (typeof optionFields.correct !== "boolean") this.fail(`${optionPath}.correct`, "must be true or false");
      else if (optionFields.correct) right += 1;
      this.statement(optionFields.feedback, `${optionPath}.feedback`);
    });
    if (options.length > 0 && right !== 1) this.fail(`${path}.options`, `exactly one option must be correct, not ${right}`);
  }

  private clickCase(fields: Fields, path: string): void {
    this.text(fields, "story", path);
    this.text(fields, "question", path);

    let answer: Target = { regions: [], structures: [] };
    const answerFields = this.object(fields.answer, `${path}.answer`);
    if (answerFields) {
      answer = this.target(answerFields, `${path}.answer`);
      if (listed(answerFields, "regions") + listed(answerFields, "structures") === 0) {
        this.fail(`${path}.answer`, "must name at least one stretch of vessel or one structure");
      }
      const tolerance = this.number(answerFields, "tolerance", `${path}.answer`);
      if (tolerance !== null && tolerance < 0) this.fail(`${path}.answer.tolerance`, "must be 0 or more");
    }

    const feedback = this.object(fields.feedback, `${path}.feedback`);
    if (!feedback) return;
    this.statement(feedback.correct, `${path}.feedback.correct`);
    this.statement(feedback.wrong, `${path}.feedback.wrong`);
    this.list(feedback, "near_misses", `${path}.feedback`).forEach((miss, i) => {
      const missPath = `${path}.feedback.near_misses[${i}]`;
      const missFields = this.object(miss, missPath);
      if (!missFields) return;
      const target = this.target(missFields, missPath);
      if (listed(missFields, "regions") + listed(missFields, "structures") === 0) {
        this.fail(missPath, "must name at least one stretch of vessel or one structure");
      }
      this.statement(missFields.statement, `${missPath}.statement`);
      // A place can't be both right and a near miss.
      const overlapsAnswer =
        target.structures.some((id) => answer.structures.includes(id)) ||
        target.regions.some((a) => answer.regions.some((b) => a.piece === b.piece && a.from < b.to && b.from < a.to));
      if (overlapsAnswer) this.fail(missPath, "overlaps the correct answer");
    });
  }
}

/**
 * Everything wrong with a recorded session, or an empty list if it is sound.
 *
 * Checks the shape and that every id, piece and distance refers to something
 * real on the loaded model. It cannot check that an atlas article exists (the
 * articles file is not loaded in the browser) or that the anatomy is right.
 *
 * With `partial`, the session may still be arriving: plan items need not have
 * their part yet, and the summary may be null.
 */
export function checkSession(data: unknown, { partial = false }: { partial?: boolean } = {}): string[] {
  const check = new Check();
  const session = check.object(data, "session");
  if (!session) return check.problems;

  if (session.format !== SESSION_FORMAT) check.fail("session.format", `must be "${SESSION_FORMAT}"`);
  check.text(session, "session_id", "session");
  check.text(session, "request", "session");
  if (session.region !== region.region) check.fail("session.region", `must be "${region.region}", the region this viewer has loaded`);

  const scope = check.object(session.scope, "session.scope");
  if (scope) {
    check.texts(scope, "can_show", "session.scope");
    check.texts(scope, "words_only", "session.scope");
  }

  const parts = new Map<string, string>();
  check.list(session, "parts", "session").forEach((item, i) => {
    const part = check.part(item, `session.parts[${i}]`);
    if (!part) return;
    if (parts.has(part.id)) check.fail(`session.parts[${i}].id`, `"${part.id}" is used by more than one part`);
    parts.set(part.id, part.kind);
  });

  const plan = check.list(session, "plan", "session");
  // A session still arriving may have no plan: the student is exploring. A recorded one always has one.
  if (plan.length === 0 && !partial) check.fail("session.plan", "must have at least one item");
  plan.forEach((item, i) => {
    const path = `session.plan[${i}]`;
    const fields = check.object(item, path);
    if (!fields) return;
    check.text(fields, "title", path);
    const partId = check.text(fields, "part_id", path);
    if (partId === null) return;
    if (!parts.has(partId)) {
      if (!partial) check.fail(`${path}.part_id`, `"${partId}" is not the id of a part`);
      else if (!PART_KINDS.includes(fields.kind as Part["kind"])) check.fail(`${path}.kind`, `must be one of ${PART_KINDS.join(", ")}`);
    } else if (parts.get(partId) !== fields.kind) {
      check.fail(`${path}.kind`, `must be "${parts.get(partId)}", the kind of part "${partId}"`);
    }
  });

  if (!(partial && session.summary === null)) check.summary(session.summary, "session.summary");
  return check.problems;
}

/** Everything wrong with the backend's first reply: the start of a session, before any part. */
export function checkStart(data: unknown): string[] {
  const { answer, ...fields } = (typeof data === "object" && data !== null ? data : {}) as Record<string, unknown>;
  const problems = checkSession({ ...fields, parts: [], summary: null }, { partial: true });
  if (answer !== undefined && answer !== null) {
    const check = new Check();
    const found = check.object(answer, "answer");
    if (found) {
      const statements = check.list(found, "statements", "answer");
      if (Array.isArray(found.statements) && statements.length === 0) check.fail("answer.statements", "must not be empty");
      statements.forEach((statement, i) => check.statement(statement, `answer.statements[${i}]`));
      check.structures(found, "point_to", "answer");
    }
    problems.push(...check.problems);
  }
  return problems;
}

/** True when the backend's reply is a question for the student rather than a plan. */
export function isTutorQuestion(data: unknown): boolean {
  return typeof data === "object" && data !== null && "question" in data;
}

/** Everything wrong with a question from the tutor. */
export function checkQuestion(data: unknown): string[] {
  const fields = (typeof data === "object" && data !== null ? data : {}) as Record<string, unknown>;
  const problems: string[] = [];
  if (fields.format !== SESSION_FORMAT) problems.push(`format: must be "${SESSION_FORMAT}"`);
  for (const key of ["session_id", "region", "request"]) {
    if (typeof fields[key] !== "string" || fields[key] === "") problems.push(`${key}: must be a non-empty string`);
  }
  const question = (typeof fields.question === "object" && fields.question !== null ? fields.question : {}) as Record<string, unknown>;
  if (typeof question.text !== "string" || question.text === "") problems.push("question.text: must be a non-empty string");
  if (!Array.isArray(question.options) || question.options.some((option) => typeof option !== "string" || option === "")) {
    problems.push("question.options: must be a list of non-empty strings");
  }
  return problems;
}

/** The tutor's answer to something said mid-session. */
export interface ChatReply {
  statements: Statement[];
  point_to: string[];
  plan: PlanItem[];
  plan_changed: boolean;
}

/** Everything wrong with the tutor's answer to a chat message. */
export function checkChatReply(data: unknown): string[] {
  const check = new Check();
  const fields = check.object(data, "reply");
  if (!fields) return check.problems;
  const statements = check.list(fields, "statements", "reply");
  if (Array.isArray(fields.statements) && statements.length === 0) check.fail("reply.statements", "must not be empty");
  statements.forEach((statement, i) => check.statement(statement, `reply.statements[${i}]`));
  check.structures(fields, "point_to", "reply");
  check.list(fields, "plan", "reply");
  return check.problems;
}

/** Everything wrong with one part as it arrives from the backend. */
export function checkPart(data: unknown): string[] {
  const check = new Check();
  check.part(data, "part");
  return check.problems;
}

/** Everything wrong with a summary as it arrives from the backend. */
export function checkSummary(data: unknown): string[] {
  const check = new Check();
  check.summary(data, "summary");
  return check.problems;
}

/** A recorded session, checked. Throws with every problem listed if it does not fit the format. */
export function parseSession(data: unknown): RecordedSession {
  const problems = checkSession(data);
  if (problems.length > 0) {
    throw new Error(`The session does not fit the format:\n- ${problems.join("\n- ")}`);
  }
  return data as RecordedSession;
}
