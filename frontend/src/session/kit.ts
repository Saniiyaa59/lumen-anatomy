import * as THREE from "three";
import type { Centerlines, Point } from "../centerlines.ts";
import { SIDES, type Side } from "./format.ts";
import type { AnimationApi, Dots } from "./animation.ts";

/*
 * `kit`: tested helpers an animation's code is given next to `lumen` and `THREE`.
 *
 * Every animation the agent wrote kept writing the same plumbing: turning a centre
 * line so it runs with the blood, joining stops into one path, finding how far along
 * the path a place is, giving a stream of dots width, a heartbeat. Here it is written
 * once, with the rules the animation guide used to ask for in prose (dots darker than
 * what they run in, a stream with width, nothing made on each frame) as defaults.
 *
 * Everything here works through the public `lumen` object and reads the centre
 * lines, which are the model's own data: kit adds no power the code didn't have.
 * Its mistakes are thrown as errors that start with `kit.`, as `lumen`'s start with
 * `lumen.`, so the trial reports them the same way.
 *
 * The table in backend/app/animation_guide.py must say what this file does.
 */

type Ids = string | readonly string[];
type Where = string | Point | THREE.Vector3;

/** A path through the stops blood passes, in order. `u` runs from 0 at the first stop to 1 at the last, by distance. */
export interface Route {
  /** Metres from end to end. */
  readonly length: number;
  /** The smallest tube radius along the route, in metres; Infinity if it passes through no tube. */
  readonly narrowest: number;
  /** The curve itself, for anything else Three.js can do with it. */
  readonly curve: THREE.CatmullRomCurve3;
  /** The point `u` of the way along, into `out` if given. */
  point(u: number, out?: THREE.Vector3): THREE.Vector3;
  /** The point `u` of the way along as `[x, y, z]`, for `lumen.note`. */
  at(u: number): Point;
  /** How far along, 0 to 1, the route passes closest to a point or a structure's middle. */
  nearest(where: Where): number;
  /** The stretch of the route, `[from, to]`, spent in one of its stops. */
  span(stop: string): [number, number];
}

export interface StreamOptions {
  count?: number;
  /** The color of what the blood runs in; the dots are drawn darker by `shade` so they show against it. */
  color?: THREE.ColorRepresentation;
  shade?: number;
  /** Each dot's radius, in metres. */
  size?: number;
  /** How far across the stream dots spread from the path, in metres. Defaults to under the narrowest tube's radius. */
  width?: number;
  /** Route lengths per second at rest, and added at a full surge. */
  speed?: number;
  surgeSpeed?: number;
}

export interface Stream {
  readonly dots: Dots;
  /** Move the blood on by `dt` seconds and draw it on the stretch `from` to `to`. Call it from `update`. */
  draw(dt: number, options?: { from?: number; to?: number; surge?: number; grow?: number }): void;
  /** Put the flow back where it started. */
  reset(): void;
}

export interface Beat {
  /** 0 to 1: how hard the heart squeezes now. */
  squeeze: number;
  /** 0 to 1: where in the beat it is. */
  phase: number;
  /** True while it squeezes (systole). */
  contracting: boolean;
}

/** One entry for each step of the part, in order. Every field may be left out. */
export interface StepEntry {
  /** Brought out: drawn at `showOpacity` (still see-through) and labelled. */
  show?: Ids;
  label?: Ids;
  /** A caption, or several: `[text, where]`. */
  note?: [string, Where] | [string, Where][];
  camera?: Ids | { look: Ids; side?: Side | null };
  /** The stretch of a route this step has blood on, read back with `current().span`. */
  span?: [number, number];
  /** Anything else the step needs, called after the rest. */
  enter?: (step: number) => void;
  [own: string]: unknown;
}

export interface StepTable {
  /** Give it to the runner as is: `return { enter: steps.enter, update(t, dt) { ... } }`. */
  enter(step: number): void;
  /** The entry of the step showing now. */
  current(): StepEntry;
}

export interface Kit {
  route(stops: readonly (string | Point)[], options?: { samples?: number }): Route;
  stream(route: Route, options?: StreamOptions): Stream;
  heartbeat(t: number, options?: { period?: number; systole?: number }): Beat;
  pump(ids: Ids, squeeze: number, amount?: number): void;
  seeThrough(options?: { walls?: number; path?: Ids; pathOpacity?: number; tint?: THREE.ColorRepresentation | null }): void;
  ramp(time: number, over?: number): number;
  ease(x: number): number;
  steps(entries: readonly StepEntry[], options?: { showOpacity?: number }): StepTable;
}

const clamp01 = (x: number) => Math.min(1, Math.max(0, x));
const isPoint = (value: unknown): value is Point => Array.isArray(value) && value.length === 3 && value.every((n) => typeof n === "number" && Number.isFinite(n));
const fail = (call: string, message: string): never => {
  throw new Error(`kit.${call}: ${message}`);
};
const number = (call: string, name: string, value: unknown, fallback: number, low = -Infinity, high = Infinity): number => {
  if (value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isFinite(value)) fail(call, `${name} must be a number, got ${String(value)}`);
  return Math.min(high, Math.max(low, value as number));
};

/** A stop on a route: what it is called, and the points it adds (one for a chamber, a centre line for a tube). */
interface Leg {
  name: string;
  structure: string;
  points: THREE.Vector3[];
  radius: number[];
  tube: boolean;
}

/** Points closer than this are one point: a curve through two points in the same place breaks. */
const SAME_POINT = 1e-5;
/** Under the narrowest tube's radius by this much, so the stream stays inside its walls. */
const WIDTH_SHARE = 0.7;
const DEFAULT_WIDTH = 0.005;

export function makeKit(lumen: AnimationApi, lines: Centerlines): Kit {
  const known = new Set(lumen.structures);
  const vector = (call: string, where: Where): THREE.Vector3 => {
    if (where instanceof THREE.Vector3) return where.clone();
    if (isPoint(where)) return new THREE.Vector3(where[0], where[1], where[2]);
    if (typeof where === "string") return new THREE.Vector3(...lumen.center(where));
    return fail(call, `expected a structure id, a point [x, y, z] or a THREE.Vector3, got ${String(where)}`);
  };

  /** What one stop of a route adds to it. */
  const leg = (stop: string | Point, index: number): Leg => {
    if (isPoint(stop)) return { name: `[${stop.join(", ")}]`, structure: "", points: [new THREE.Vector3(...stop)], radius: [Infinity], tube: false };
    if (typeof stop !== "string") return fail("route", `stop ${index + 1} must be a structure id, a centre-line piece or a point [x, y, z], got ${String(stop)}`);
    const piece = lines.piece(stop) ?? (known.has(stop) && lines.has(stop) ? lines.pieces(stop)[0] : undefined);
    if (piece) {
      return { name: stop, structure: lines.structureOf(piece.id) ?? stop, points: piece.points.map((p) => new THREE.Vector3(...p)), radius: [...piece.radius], tube: true };
    }
    if (!known.has(stop)) return fail("route", `"${stop}" is not a structure on this model or a centre-line piece`);
    return { name: stop, structure: stop, points: [new THREE.Vector3(...lumen.center(stop))], radius: [Infinity], tube: false };
  };

  /** Turn each tube so it runs from the end nearest the stop before it (for the first, toward the stop after it). */
  const orient = (legs: Leg[]) => {
    const flip = (item: Leg) => {
      item.points.reverse();
      item.radius.reverse();
    };
    legs.forEach((item, index) => {
      if (!item.tube) return;
      const first = item.points[0];
      const last = item.points[item.points.length - 1];
      if (index > 0) {
        const before = legs[index - 1].points[legs[index - 1].points.length - 1];
        if (last.distanceTo(before) < first.distanceTo(before)) flip(item);
        return;
      }
      const next = legs[1];
      if (!next) return;
      const ends = next.tube ? [next.points[0], next.points[next.points.length - 1]] : [next.points[0]];
      const reach = (from: THREE.Vector3) => Math.min(...ends.map((end) => end.distanceTo(from)));
      if (reach(first) < reach(last)) flip(item);
    });
  };

  const route: Kit["route"] = (stops, options = {}) => {
    if (!Array.isArray(stops) || stops.length === 0) fail("route", "give the stops in the order the blood passes them, such as [\"left_ventricle\", \"ascending_aorta\"]");
    const legs = stops.map(leg);
    orient(legs);
    const points: THREE.Vector3[] = [];
    /** For each leg, the indices in `points` of its first and last point. */
    const ranges: [number, number][] = [];
    for (const item of legs) {
      const start = points.length;
      for (const p of item.points) if (points.length === 0 || p.distanceTo(points[points.length - 1]) > SAME_POINT) points.push(p);
      ranges.push([Math.min(start, points.length - 1), points.length - 1]);
    }
    if (points.length < 2) fail("route", "a route needs at least two places: give a vessel with a centre line, or two stops or more");
    const curve = new THREE.CatmullRomCurve3(points, false, "centripetal");
    const samples = Math.round(number("route", "samples", options.samples, 200, 20, 2000));
    const table = curve.getSpacedPoints(samples);
    const narrowest = Math.min(...legs.flatMap((item) => item.radius));

    const nearestTo = (point: THREE.Vector3) => {
      let best = 0;
      let closest = Infinity;
      table.forEach((sample, i) => {
        const d = sample.distanceToSquared(point);
        if (d < closest) {
          closest = d;
          best = i / samples;
        }
      });
      return best;
    };
    const halfway = (a: THREE.Vector3, b: THREE.Vector3) => nearestTo(a.clone().add(b).multiplyScalar(0.5));
    const spans = legs.map((item, index): [number, number] => {
      const [first, last] = ranges[index];
      if (item.tube) {
        const a = nearestTo(points[first]);
        const b = nearestTo(points[last]);
        return [Math.min(a, b), Math.max(a, b)];
      }
      // A chamber or a point: from halfway from the stop before to halfway to the stop after.
      const here = points[first];
      const from = first > 0 ? halfway(points[first - 1], here) : 0;
      const to = last + 1 < points.length ? halfway(here, points[last + 1]) : 1;
      return [from, to];
    });

    const u = (call: string, value: unknown) => number(`route.${call}`, "u", value, 0, 0, 1);
    return {
      length: curve.getLength(),
      narrowest,
      curve,
      point: (value, out = new THREE.Vector3()) => curve.getPointAt(u("point", value), out),
      at: (value) => {
        const p = curve.getPointAt(u("at", value));
        return [p.x, p.y, p.z];
      },
      nearest: (where) => nearestTo(vector("route.nearest", where)),
      span: (stop) => {
        const index = legs.findIndex((item) => item.name === stop);
        const found = index >= 0 ? index : legs.findIndex((item) => item.structure === stop);
        if (found < 0) fail("route.span", `"${String(stop)}" is not one of this route's stops (${legs.map((item) => item.name).join(", ")})`);
        return [...spans[found]] as [number, number];
      },
    };
  };

  const stream: Kit["stream"] = (path, options = {}) => {
    if (!path || typeof path.point !== "function") fail("stream", "give it a route made with kit.route");
    const count = Math.round(number("stream", "count", options.count, 240, 1, 4000));
    const shade = number("stream", "shade", options.shade, 0.5, 0, 1);
    const size = number("stream", "size", options.size, 0.0013, 0.0001, 0.02);
    const fitted = Number.isFinite(path.narrowest) ? Math.min(DEFAULT_WIDTH, WIDTH_SHARE * path.narrowest) : DEFAULT_WIDTH;
    const width = number("stream", "width", options.width, fitted, 0, 0.05);
    const speed = number("stream", "speed", options.speed, 0.05, 0, 10);
    const surgeSpeed = number("stream", "surgeSpeed", options.surgeSpeed, 0.3, 0, 10);
    const color = new THREE.Color(options.color ?? lumen.colors.oxygenRich).multiplyScalar(shade);
    const dots = lumen.dots(count, { color: color.getHex(), size });

    // Each dot keeps its own place across the stream, so the blood has width instead of
    // running in single file. A fixed seed, so a trial and the browser draw the same thing.
    let seed = 7;
    const random = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
    const across: THREE.Vector3[] = [];
    for (let i = 0; i < count; i++) {
      const direction = new THREE.Vector3(random() * 2 - 1, random() * 2 - 1, random() * 2 - 1);
      if (direction.lengthSq() < 1e-6) direction.set(1, 0, 0);
      across.push(direction.normalize().multiplyScalar(width * Math.cbrt(random())));
    }
    const at = new THREE.Vector3();
    const place: [number, number, number] = [0, 0, 0];
    let flow = 0;

    return {
      dots,
      draw(dt, drawn = {}) {
        const step = number("stream.draw", "dt", dt, 0, 0, 1);
        const from = number("stream.draw", "from", drawn.from, 0, 0, 1);
        const to = number("stream.draw", "to", drawn.to, 1, 0, 1);
        const surge = number("stream.draw", "surge", drawn.surge, 0, 0, 1);
        const grow = number("stream.draw", "grow", drawn.grow, 1, 0, 1);
        flow = (flow + step * (speed + surgeSpeed * surge)) % 1;
        for (let i = 0; i < count; i++) {
          const along = (i / count + flow) % 1;
          if (along < from || along > to || grow === 0) {
            dots.hide(i);
            continue;
          }
          path.point(along, at).add(across[i]);
          place[0] = at.x;
          place[1] = at.y;
          place[2] = at.z;
          dots.place(i, place, size * grow);
        }
      },
      reset() {
        flow = 0;
      },
    };
  };

  const heartbeat: Kit["heartbeat"] = (t, options = {}) => {
    const time = number("heartbeat", "t", t, 0);
    const period = number("heartbeat", "period", options.period, 1.6, 0.2, 10);
    const systole = number("heartbeat", "systole", options.systole, 0.4, 0.05, 0.95);
    const phase = (((time % period) + period) % period) / period;
    const contracting = phase < systole;
    return { phase, contracting, squeeze: contracting ? Math.sin((Math.PI * phase) / systole) : 0 };
  };

  const pump: Kit["pump"] = (ids, squeeze, amount) => {
    const share = number("pump", "amount", amount, 0.08, 0, 0.5);
    lumen.scale(ids, 1 - share * clamp01(number("pump", "squeeze", squeeze, 0)));
  };

  const seeThrough: Kit["seeThrough"] = (options = {}) => {
    lumen.opacity(lumen.structures, number("seeThrough", "walls", options.walls, 0.12, 0, 1));
    if (options.path === undefined) return;
    lumen.opacity(options.path, number("seeThrough", "pathOpacity", options.pathOpacity, 0.3, 0, 1));
    if (options.tint !== undefined && options.tint !== null) lumen.tint(options.path, options.tint);
  };

  const ramp: Kit["ramp"] = (time, over) => clamp01(number("ramp", "time", time, 0) / number("ramp", "over", over, 0.5, 1e-3));
  const ease: Kit["ease"] = (x) => {
    const v = clamp01(number("ease", "x", x, 0));
    return v * v * (3 - 2 * v);
  };

  const steps: Kit["steps"] = (entries, options = {}) => {
    if (!Array.isArray(entries)) fail("steps", "give a list with one entry for each step");
    if (entries.length !== lumen.steps) fail("steps", `the list has ${entries.length} entries but the part has ${lumen.steps} steps: give one entry for each step, in order`);
    const showOpacity = number("steps", "showOpacity", options.showOpacity, 0.4, 0, 1);
    entries.forEach((entry, index) => {
      if (entry === null || typeof entry !== "object") fail("steps", `entry ${index + 1} must be an object such as { show: [...], note: [...] }`);
      const span = entry.span;
      if (span !== undefined && !(Array.isArray(span) && span.length === 2 && span.every((n) => typeof n === "number" && Number.isFinite(n)))) {
        fail("steps", `entry ${index + 1}: span must be [from, to], two numbers from 0 to 1`);
      }
      const camera = entry.camera;
      if (camera && typeof camera === "object" && !Array.isArray(camera)) {
        const side = (camera as { side?: unknown }).side;
        if (side !== undefined && side !== null && !SIDES.includes(side as Side)) fail("steps", `entry ${index + 1}: camera.side must be null or one of ${SIDES.join(", ")}`);
      }
    });
    const place = (where: Where): string | Point => (where instanceof THREE.Vector3 ? [where.x, where.y, where.z] : (where as string | Point));
    return {
      enter(step) {
        const entry = entries[step];
        if (!entry) return;
        if (entry.show !== undefined) {
          lumen.opacity(entry.show, showOpacity);
          lumen.label(entry.show);
        }
        if (entry.label !== undefined) lumen.label(entry.label);
        if (entry.note !== undefined) {
          const notes = (Array.isArray(entry.note[0]) ? entry.note : [entry.note]) as [string, Where][];
          for (const [text, where] of notes) lumen.note(text, place(where));
        }
        if (entry.camera !== undefined) {
          const camera = entry.camera;
          if (typeof camera === "string" || Array.isArray(camera)) lumen.camera(camera as Ids);
          else {
            const { look, side } = camera as { look: Ids; side?: Side | null };
            lumen.camera(look, side ?? null);
          }
        }
        if (typeof entry.enter === "function") entry.enter(step);
      },
      current: () => entries[lumen.step] ?? {},
    };
  };

  return { route, stream, heartbeat, pump, seeThrough, ramp, ease, steps };
}
