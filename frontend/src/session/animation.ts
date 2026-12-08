import { useSyncExternalStore } from "react";
import * as THREE from "three";
import { centerlines, type Point } from "../centerlines.ts";
import { getGroup, getStructure, structuresUnder } from "../registry.ts";
import { COMPARE_COLOR, DAMAGE_COLOR, HIGHLIGHT_COLOR, LOST_COLOR, OXYGEN_POOR_GLOW, OXYGEN_RICH_GLOW } from "../viewer/colors.ts";
import type { StructureBounds } from "../viewer/controller.ts";
import { MAX_CODE_CHARS, SIDES, type Side } from "./format.ts";
import { makeKit } from "./kit.ts";
import { makeSkills, type SkillSource } from "./skills.ts";

/*
 * Running an animation that arrives as JavaScript source: a `code_animation` part.
 *
 * The code is the body of a function that is given one object, `lumen`, tested
 * helpers built on it as `kit` (./kit.ts), and the Three.js library as `THREE`. It
 * sets the animation up and returns the function to call on every frame:
 *
 *   const path = lumen.centerline("superior_vena_cava");
 *   const blood = lumen.dots(40, { color: lumen.colors.oxygenPoor });
 *   lumen.opacity("right_atrium", 0.3);
 *   return (t, dt) => { ... move the dots along the path ... };
 *
 * Everything is in the model's own frame: metres, x toward the patient's left, y up,
 * z toward the front. The heart is about 0.12 m tall, so a blood particle is about
 * 0.001 m across.
 *
 * The code changes the model only through `lumen`, and the runner undoes every
 * change when the part ends. It may draw whatever it likes with Three.js inside
 * `lumen.group`, which is removed with the part.
 *
 * An animation is played in steps, which the part lists with what the student
 * reads at each. To show a different stage at each step, the code returns an
 * object in place of the function:
 *
 *   return {
 *     enter(step) { ... the look of this step: tints, labels, notes, the camera ... },
 *     update(t, dt) { ... move things, reading lumen.step and lumen.stepTime ... },
 *   };
 *
 * What the code sets up before it returns is the look every step starts from.
 * Each time a step begins, forwards, backwards or by a jump, the runner puts the
 * model back to that look, hides every dot, and calls `enter` with the step's
 * number, counted from 0. So `enter` only says what its own step adds.
 *
 * This is NOT a sandbox. The names in BLOCKED are hidden from the code so that it
 * can't reach the page or the network by accident, but code that sets out to get
 * round that can. It is safe only as long as the code comes from our own agent.
 */

/** What the runner needs from the viewer. The stage passes the real controller; tests pass a fake. */
export interface AnimationHost {
  readonly structureIds: readonly string[];
  removeLayer(layer: THREE.Group): void;
  boundsOf(structureId: string): StructureBounds | null;
  setTints(colors: ReadonlyMap<string, THREE.ColorRepresentation>): void;
  setSeeThrough(opacities: ReadonlyMap<string, number>): void;
  setScales(scales: ReadonlyMap<string, number>): void;
  setLabelled(structureIds: Iterable<string>): void;
  setNotes(notes: readonly { text: string; structure?: string | null; point?: Point | null }[]): void;
  frame(structureIds: readonly string[], side: Side | null): void;
  /** Hide these structures, on top of what the part itself hides. */
  setHidden(structureIds: readonly string[]): void;
}

/** Dots drawn by `lumen.dots`: small spheres that the code places one by one, such as particles of blood. */
export interface Dots {
  readonly count: number;
  /** Put dot `index` at a point, optionally with its own radius in metres. */
  place(index: number, point: Point, size?: number): void;
  /** Give dot `index` its own color. */
  color(index: number, color: THREE.ColorRepresentation): void;
  /** Stop drawing dot `index` until it is placed again. */
  hide(index: number): void;
}

/** The object an animation's code is given as `lumen`. */
export interface AnimationApi {
  /** The code's own Three.js group, in the model's frame. Removed when the part ends. */
  readonly group: THREE.Group;
  /** The id of every structure on the model. */
  readonly structures: readonly string[];
  /** How many steps the part has. */
  readonly steps: number;
  /** The step showing now, counted from 0. */
  readonly step: number;
  /** Seconds since the step showing now began. */
  readonly stepTime: number;
  /** Colors the rest of the app uses, so an animation matches it. */
  readonly colors: Readonly<Record<"oxygenRich" | "oxygenPoor" | "highlight" | "compare" | "damage" | "lost", number>>;
  /** The middle of a structure: a point inside it, which the middle of its box often is not (../middles.ts). */
  center(structureId: string): Point;
  /** A structure's bounding box, its middle (the same point as `center` gives) and its size along x, y and z. */
  bounds(structureId: string): { min: Point; max: Point; center: Point; size: Point };
  /** The pieces of a vessel's centre line: the trunk first, then its branches. */
  pieces(structureId: string): { id: string; length: number }[];
  /** The points along one piece of a centre line. A structure id stands for its first piece. */
  centerline(pieceOrStructureId: string): Point[];
  /** The point a number of metres along a piece. */
  pointAt(pieceId: string, metres: number): Point;
  /** Tint structures in a color; null takes the tint off. Ids may be groups. */
  tint(ids: string | readonly string[], color: THREE.ColorRepresentation | null): void;
  /** Draw structures see-through: 1 is solid, 0 hides them. Ids may be groups. */
  opacity(ids: string | readonly string[], value: number): void;
  /** Draw structures bigger or smaller around their middles: 1 is their own size. */
  scale(ids: string | readonly string[], factor: number): void;
  /** Show structures' name labels at full strength, or stop. */
  label(ids: string | readonly string[], shown?: boolean): void;
  /** Pin a short caption to a structure or a point. The same text again moves it; null removes it. */
  note(text: string, where: string | Point | null): void;
  /** Glide the camera to frame structures, from a side of the body or the side they are seen best from. */
  camera(ids: string | readonly string[], side?: Side | null): void;
  /** Make dots to place each frame. `size` is a radius in metres. */
  dots(count: number, options?: { color?: THREE.ColorRepresentation; size?: number }): Dots;
}

type Update = (seconds: number, deltaSeconds: number) => void;
type Enter = (step: number) => void;

/** The changes an animation has made to the model, by kind. */
interface Look {
  tints: Map<string, THREE.ColorRepresentation>;
  opacities: Map<string, number>;
  scales: Map<string, number>;
  labelled: Set<string>;
  notes: Map<string, string | Point>;
}

const KINDS = ["tints", "opacities", "scales", "labels", "notes"] as const;

/**
 * Global names the code can't see. A guard against accidents, not a sandbox: see the note at the top.
 * The last five are Node's: the backend tries the code out there before the browser gets it (./trial.ts).
 */
const BLOCKED = [
  "window", "document", "globalThis", "self", "top", "parent", "frames", "fetch", "XMLHttpRequest", "WebSocket", "EventSource", "Worker",
  "localStorage", "sessionStorage", "indexedDB", "navigator", "location", "history", "Function", "setTimeout", "setInterval",
  "requestAnimationFrame", "importScripts", "alert", "open",
  "process", "require", "module", "Buffer", "global",
] as const;

/** Limits on what one animation may ask for. */
const MAX_DOTS = 4000;
const MAX_NOTES = 6;
const MAX_NOTE_CHARS = 32;
const DEFAULT_DOT_RADIUS = 0.0012;
/** An update that takes about this long, on average, stops the animation: the page would stutter. */
const SLOW_UPDATE_MS = 25;
const SLOW_AFTER_FRAMES = 30;

const COLORS = {
  oxygenRich: OXYGEN_RICH_GLOW,
  oxygenPoor: OXYGEN_POOR_GLOW,
  highlight: HIGHLIGHT_COLOR,
  compare: COMPARE_COLOR,
  damage: DAMAGE_COLOR,
  lost: LOST_COLOR,
} as const;

const isPoint = (value: unknown): value is Point => Array.isArray(value) && value.length === 3 && value.every((n) => typeof n === "number" && Number.isFinite(n));

/** One animation in progress: the code, compiled and set up, and everything it has changed on the model. */
export class AnimationRun {
  /** Why the animation stopped, or null while it is fine. */
  error: string | null = null;

  private readonly host: AnimationHost;
  private readonly known: ReadonlySet<string>;
  private readonly onError: (message: string) => void;
  private layer: THREE.Group | null;
  /** False before the code has set up, and once it has failed or the part has ended. */
  private running = false;
  private update: Update | null = null;
  private enter: Enter | null = null;
  private readonly stepCount: number;
  private step = 0;
  private seconds = 0;
  private stepSeconds = 0;
  private frames = 0;
  private averageMs = 0;

  private readonly tints = new Map<string, THREE.ColorRepresentation>();
  private readonly opacities = new Map<string, number>();
  private readonly scales = new Map<string, number>();
  private readonly labelled = new Set<string>();
  private readonly notes = new Map<string, string | Point>();
  /** The look the code set up before it returned: what every step starts from. */
  private base: Look = { tints: new Map(), opacities: new Map(), scales: new Map(), labelled: new Set(), notes: new Map() };
  private readonly dotSets: DotSet[] = [];
  /** Which kinds of change the viewer has not been told about yet. */
  private readonly changed = new Set<(typeof KINDS)[number]>();

  /**
   * Compile the code, run its setup, and begin a step. A mistake in the code is not thrown:
   * it is kept in `error` and reported through `onError`, and the model is left as it was.
   */
  constructor(
    code: string,
    host: AnimationHost,
    layer: THREE.Group,
    onError: (message: string) => void = () => undefined,
    steps = 1,
    step = 0,
    /** The saved skills the code may call as `skills.<name>`, which the part carries (./skills.ts). */
    skills: readonly SkillSource[] = [],
  ) {
    this.host = host;
    this.layer = layer;
    this.known = new Set(host.structureIds);
    this.onError = onError;
    this.stepCount = Math.max(1, steps);
    try {
      if (code.length > MAX_CODE_CHARS) throw new Error(`the code is ${code.length} characters long; the most allowed is ${MAX_CODE_CHARS}`);
      // The code runs one function further in, so that a name of its own such as `top` or `history` hides a blocked one instead of clashing with it.
      const build = new Function("lumen", "THREE", "kit", "skills", ...BLOCKED, `"use strict";\nreturn (() => {\n${code}\n})();`);
      const lumen = this.api(layer);
      const made: unknown = build(lumen, THREE, makeKit(lumen, centerlines), makeSkills(skills, lumen, BLOCKED));
      const hooks = typeof made === "function" ? { update: made } : ((made ?? {}) as { update?: unknown; enter?: unknown });
      if (typeof hooks.update !== "function" && typeof hooks.enter !== "function") {
        throw new Error("the code must return the function to call on every frame, return (t, dt) => { ... }, or an object with `enter(step)`, `update(t, dt)` or both");
      }
      this.update = typeof hooks.update === "function" ? (hooks.update as Update) : null;
      this.enter = typeof hooks.enter === "function" ? (hooks.enter as Enter) : null;
      this.base = {
        tints: new Map(this.tints),
        opacities: new Map(this.opacities),
        scales: new Map(this.scales),
        labelled: new Set(this.labelled),
        notes: new Map(this.notes),
      };
      this.running = true;
      this.begin(step);
    } catch (error) {
      this.fail(error);
    }
  }

  /** Show another step: the model goes back to the look the code set up, and the code's `enter` adds this step's. */
  setStep(step: number): void {
    if (!this.running || step === this.step) return;
    try {
      this.begin(step);
    } catch (error) {
      this.fail(error);
    }
  }

  private begin(step: number): void {
    this.step = Math.max(0, Math.min(this.stepCount - 1, Math.round(step)));
    this.stepSeconds = 0;
    this.restore(this.base);
    this.dotSets.forEach((dots) => dots.hideAll());
    this.enter?.(this.step);
    this.flush();
  }

  private restore(look: Look): void {
    const copy = <K, V>(into: Map<K, V>, from: Map<K, V>) => {
      into.clear();
      from.forEach((value, key) => into.set(key, value));
    };
    copy(this.tints, look.tints);
    copy(this.opacities, look.opacities);
    copy(this.scales, look.scales);
    copy(this.notes, look.notes);
    this.labelled.clear();
    look.labelled.forEach((id) => this.labelled.add(id));
    KINDS.forEach((kind) => this.changed.add(kind));
  }

  /** Advance the animation by one frame. Does nothing once it has failed. */
  frame(deltaSeconds: number): void {
    if (!this.running) return;
    this.seconds += deltaSeconds;
    this.stepSeconds += deltaSeconds;
    try {
      const started = performance.now();
      this.update?.(this.seconds, deltaSeconds);
      this.flush();
      this.frames += 1;
      this.averageMs += (performance.now() - started - this.averageMs) / Math.min(this.frames, SLOW_AFTER_FRAMES);
      if (this.frames >= SLOW_AFTER_FRAMES && this.averageMs > SLOW_UPDATE_MS) {
        throw new Error(`each frame takes about ${Math.round(this.averageMs)} ms to work out, which is too slow to play smoothly`);
      }
    } catch (error) {
      this.fail(error);
    }
  }

  /** Stop, and put the model back as the part opened it. */
  dispose(): void {
    this.running = false;
    this.update = null;
    this.enter = null;
    this.restore({ tints: new Map(), opacities: new Map(), scales: new Map(), labelled: new Set(), notes: new Map() });
    this.flush();
    this.dotSets.length = 0;
    if (this.layer) this.host.removeLayer(this.layer);
    this.layer = null;
  }

  private fail(error: unknown): void {
    this.error = error instanceof Error ? error.message : String(error);
    this.dispose();
    this.onError(this.error);
  }

  /** Tell the viewer about what the code changed since the last frame. */
  private flush(): void {
    if (this.changed.has("tints")) this.host.setTints(this.tints);
    if (this.changed.has("opacities")) {
      const hidden = [...this.opacities].filter(([, opacity]) => opacity <= 0).map(([id]) => id);
      this.host.setHidden(hidden);
      this.host.setSeeThrough(new Map([...this.opacities].filter(([, opacity]) => opacity > 0)));
    }
    if (this.changed.has("scales")) this.host.setScales(this.scales);
    if (this.changed.has("labels")) this.host.setLabelled(this.labelled);
    if (this.changed.has("notes")) {
      this.host.setNotes([...this.notes].map(([text, where]) => (typeof where === "string" ? { text, structure: where } : { text, point: where })));
    }
    this.changed.clear();
    this.dotSets.forEach((dots) => dots.flush());
  }

  /** The structures a call names: each id is a structure, or a group standing for everything in it. */
  private expand(call: string, ids: string | readonly string[]): string[] {
    const list = typeof ids === "string" ? [ids] : ids;
    if (!Array.isArray(list)) throw new Error(`lumen.${call}: give a structure id or a list of them`);
    return list.flatMap((id) => {
      if (this.known.has(id)) return [id];
      if (typeof id === "string" && getGroup(id)) return structuresUnder(id).map((structure) => structure.id).filter((member) => this.known.has(member));
      throw new Error(`lumen.${call}: "${String(id)}" is not a structure or a group on this model`);
    });
  }

  private structure(call: string, id: string): string {
    if (!this.known.has(id)) throw new Error(`lumen.${call}: "${String(id)}" is not a structure on this model`);
    return id;
  }

  private number(call: string, value: unknown, low: number, high: number): number {
    if (typeof value !== "number" || !Number.isFinite(value)) throw new Error(`lumen.${call}: expected a number, got ${String(value)}`);
    return Math.min(high, Math.max(low, value));
  }

  private api(layer: THREE.Group): AnimationApi {
    const bounds = (call: string, id: string) => {
      const found = this.host.boundsOf(this.structure(call, id));
      if (!found) throw new Error(`lumen.${call}: "${id}" has no shape on this model`);
      return found;
    };
    const run = this;
    return {
      group: layer,
      structures: [...this.known],
      steps: this.stepCount,
      get step() {
        return run.step;
      },
      get stepTime() {
        return run.stepSeconds;
      },
      colors: COLORS,
      center: (id) => bounds("center", id).center,
      bounds: (id) => {
        const { min, max, center } = bounds("bounds", id);
        return { min, max, center, size: [max[0] - min[0], max[1] - min[1], max[2] - min[2]] };
      },
      pieces: (id) => centerlines.pieces(this.structure("pieces", id)).map((piece) => ({ id: piece.id, length: piece.length })),
      centerline: (id) => {
        const piece = centerlines.piece(id) ?? (getStructure(id) ? centerlines.pieces(id)[0] : undefined);
        if (!piece) throw new Error(`lumen.centerline: "${String(id)}" is not a centre-line piece, or a vessel that has one`);
        return piece.points.map(([x, y, z]) => [x, y, z] as const);
      },
      pointAt: (pieceId, metres) => {
        const point = centerlines.pointAt(pieceId, this.number("pointAt", metres, 0, Infinity));
        if (!point) throw new Error(`lumen.pointAt: "${String(pieceId)}" is not a centre-line piece`);
        return point;
      },
      tint: (ids, color) => {
        for (const id of this.expand("tint", ids)) {
          if (color === null || color === undefined) this.tints.delete(id);
          else this.tints.set(id, color);
        }
        this.changed.add("tints");
      },
      opacity: (ids, value) => {
        const opacity = this.number("opacity", value, 0, 1);
        for (const id of this.expand("opacity", ids)) {
          if (opacity >= 1) this.opacities.delete(id);
          else this.opacities.set(id, opacity);
        }
        this.changed.add("opacities");
      },
      scale: (ids, factor) => {
        const scale = this.number("scale", factor, 0.2, 3);
        for (const id of this.expand("scale", ids)) {
          if (scale === 1) this.scales.delete(id);
          else this.scales.set(id, scale);
        }
        this.changed.add("scales");
      },
      label: (ids, shown = true) => {
        for (const id of this.expand("label", ids)) {
          if (shown) this.labelled.add(id);
          else this.labelled.delete(id);
        }
        this.changed.add("labels");
      },
      note: (text, where) => {
        if (typeof text !== "string" || text.length === 0 || text.length > MAX_NOTE_CHARS) throw new Error(`lumen.note: the text must be 1 to ${MAX_NOTE_CHARS} characters`);
        if (where === null || where === undefined) this.notes.delete(text);
        else if (isPoint(where)) this.notes.set(text, where);
        else this.notes.set(text, this.structure("note", where));
        if (this.notes.size > MAX_NOTES) throw new Error(`lumen.note: at most ${MAX_NOTES} notes can show at once`);
        this.changed.add("notes");
      },
      camera: (ids, side = null) => {
        if (side !== null && !SIDES.includes(side)) throw new Error(`lumen.camera: the side must be null or one of ${SIDES.join(", ")}`);
        this.host.frame(this.expand("camera", ids), side);
      },
      dots: (count, options = {}) => {
        const total = this.dotSets.reduce((sum, dots) => sum + dots.count, 0);
        if (!Number.isInteger(count) || count < 1 || total + count > MAX_DOTS) throw new Error(`lumen.dots: an animation may have 1 to ${MAX_DOTS} dots in all`);
        const dots = new DotSet(count, options.color ?? COLORS.highlight, this.number("dots", options.size ?? DEFAULT_DOT_RADIUS, 0.0001, 0.02));
        layer.add(dots.mesh);
        this.dotSets.push(dots);
        return dots;
      },
    };
  }
}

/** Small spheres drawn in one go. Each starts hidden, and is drawn once it has been placed. */
class DotSet implements Dots {
  readonly count: number;
  readonly mesh: THREE.InstancedMesh;
  private readonly radius: number;
  private readonly matrix = new THREE.Matrix4();
  private readonly tint = new THREE.Color();
  private moved = false;
  private recolored = false;

  constructor(count: number, color: THREE.ColorRepresentation, radius: number) {
    this.count = count;
    this.radius = radius;
    // Unlit, so a dot keeps its color inside a chamber, where little light reaches.
    this.mesh = new THREE.InstancedMesh(new THREE.SphereGeometry(1, 10, 8), new THREE.MeshBasicMaterial(), count);
    this.mesh.frustumCulled = false;
    this.matrix.makeScale(0, 0, 0);
    this.tint.set(color);
    for (let index = 0; index < count; index++) {
      this.mesh.setMatrixAt(index, this.matrix);
      this.mesh.setColorAt(index, this.tint);
    }
  }

  place(index: number, point: Point, size = this.radius): void {
    if (!this.has(index)) return;
    if (!isPoint(point)) throw new Error(`dots.place: expected a point [x, y, z], got ${String(point)}`);
    this.matrix.makeScale(size, size, size).setPosition(point[0], point[1], point[2]);
    this.mesh.setMatrixAt(index, this.matrix);
    this.moved = true;
  }

  color(index: number, color: THREE.ColorRepresentation): void {
    if (!this.has(index)) return;
    this.mesh.setColorAt(index, this.tint.set(color));
    this.recolored = true;
  }

  hide(index: number): void {
    if (!this.has(index)) return;
    this.mesh.setMatrixAt(index, this.matrix.makeScale(0, 0, 0));
    this.moved = true;
  }

  /** Stop drawing every dot, as when a new step begins. */
  hideAll(): void {
    this.matrix.makeScale(0, 0, 0);
    for (let index = 0; index < this.count; index++) this.mesh.setMatrixAt(index, this.matrix);
    this.moved = true;
  }

  /** Send this frame's changes to the graphics card, once however many dots moved. */
  flush(): void {
    if (this.moved) this.mesh.instanceMatrix.needsUpdate = true;
    if (this.recolored && this.mesh.instanceColor) this.mesh.instanceColor.needsUpdate = true;
    this.moved = false;
    this.recolored = false;
  }

  private has(index: number): boolean {
    return Number.isInteger(index) && index >= 0 && index < this.count;
  }
}

/**
 * How the animation on screen stands, for the session column: why it stopped, if it did.
 * Which step it is on, and whether it is paused, is the player's to know, as for a scene.
 */
export interface AnimationStatus {
  readonly error: string | null;
  /** True while the tutor is rewriting code that stopped. */
  readonly fixing: boolean;
  /** Counts up each time the code is to be run again: the student asked, or the tutor rewrote it. */
  readonly replays: number;
}

const FRESH: AnimationStatus = { error: null, fixing: false, replays: 0 };

/** Lives outside React, like the player: the stage runs the animation and the session column shows its controls. */
export class AnimationStatusStore {
  private state: AnimationStatus = FRESH;
  private readonly listeners = new Set<() => void>();

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): AnimationStatus => this.state;

  /** A new part is on screen: start from a clean state. */
  reset(): void {
    this.set(FRESH);
  }

  setError(error: string | null): void {
    this.set({ ...this.state, error });
  }

  setFixing(fixing: boolean): void {
    if (fixing !== this.state.fixing) this.set({ ...this.state, fixing });
  }

  replay(): void {
    this.set({ error: null, fixing: false, replays: this.state.replays + 1 });
  }

  private set(state: AnimationStatus): void {
    this.state = state;
    this.listeners.forEach((listener) => listener());
  }
}

export const animationStatus = new AnimationStatusStore();

export function useAnimationStatus(): AnimationStatus {
  return useSyncExternalStore(animationStatus.subscribe, animationStatus.getState);
}
