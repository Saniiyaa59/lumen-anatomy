import * as THREE from "three";
import type { Point } from "../centerlines.ts";
import { middleOf } from "../middles.ts";
import { structures } from "../registry.ts";
import { AnimationRun, type AnimationHost } from "./animation.ts";
import type { Side } from "./format.ts";
import type { SkillSource } from "./skills.ts";
import { COMPARE_COLOR, DAMAGE_COLOR, HIGHLIGHT_COLOR, LOST_COLOR, OXYGEN_POOR_GLOW, OXYGEN_RICH_GLOW } from "../viewer/colors.ts";

/*
 * A trial run of a code animation, without a browser.
 *
 * The backend runs this (frontend/scripts/try-animation.mjs) on an animation the agent
 * has written, before the student is given it. It is the same runner the browser uses,
 * with a viewer that draws nothing: the code is set up, every step is entered and
 * played for a while, and then the steps are visited out of order, as a student who
 * steps back would. What comes out is a list of problems worded for whoever wrote the
 * code, empty if it ran clean.
 *
 * It finds what running finds: code that does not parse, a structure that is not on
 * the model, an error thrown on a frame, frames that take too long, steps that all
 * look alike, dots drawn far from the heart. It can't tell whether the animation
 * shows the right thing, but it reports what each step shows (`runTrial`), so the
 * backend can compare that with the step's notes (backend/app/trial.py).
 *
 * Asked for a trace (`trace: true`), it also writes down what each step did in full:
 * the colors, what is see-through or hidden, what changes size, where a sample of the
 * dots was every tenth of a second, and what else the code drew. Those are
 * measurements, with no judgement in them. The backend turns them into text for the
 * critic, which reads it beside the step's notes (backend/app/trace.py, app/critic.py).
 */

export interface TrialInput {
  code: string;
  /** How many steps the part has. */
  steps: number;
  /** How long each step is played for, in seconds. Longer than MAX_STEP_TRIAL_SECONDS is cut short. */
  seconds?: number[];
  /** Each structure's box in the model's frame, as the viewer would measure it from the meshes. */
  bounds: Record<string, { min: Point; max: Point }>;
  /** The saved skills the code may call (./skills.ts). */
  skills?: SkillSource[];
  /** Also write down what each step did in full (`TrialResult.trace`). */
  trace?: boolean;
}

/** What a step showed while it played: the structures it tinted, labelled, framed (camera) or put a note on, and whether it drew dots. */
export interface StepShown {
  tinted: string[];
  labelled: string[];
  framed: string[];
  noted: string[];
  dots: boolean;
}
type Means = Exclude<keyof StepShown, "dots">;

/** One set of dots (`lumen.dots`) over a step: how many, what they look like, and where a sample of them went. */
export interface DotsTrace {
  /** How many the set has, and the most drawn at once. */
  count: number;
  drawn: number;
  /** The colour most of the followed dots have, as "#rrggbb", and their radius in metres. */
  color: string;
  radius: number;
  /**
   * The same few dots followed through the step: `tracks[d][s]` is where dot d was at
   * `times[s]` seconds into it, or null while it was not drawn (or not yet followed).
   * They are chosen from the dots that are drawn, so a set that shows one part of
   * itself in a step is followed there.
   */
  times: number[];
  tracks: (Point | null)[][];
  /** The colour each followed dot had most of the time: the code may give every dot its own (`Dots.color`). */
  trackColors: string[];
}

/** Something the code drew for itself inside `lumen.group`, as it stood when the step ended. */
export interface DrawingTrace {
  kind: string;
  center: Point;
  size: Point;
  color: string | null;
  opacity: number;
}

/** What one step did, in full. All but `dots` and `scales` is how things stood when the step had played. */
export interface StepTrace {
  /** How many seconds of the step were played: a long step is cut short. */
  played: number;
  /** Structure id to "#rrggbb". */
  tints: Record<string, string>;
  /** Structure id to how solid it is drawn, for those between hidden (0) and solid (1). */
  seeThrough: Record<string, number>;
  hidden: string[];
  labelled: string[];
  notes: { text: string; structure?: string | null; point?: Point | null }[];
  /** What the camera was last told to frame, and from which side (null: the viewer chooses). Empty if the code never said. */
  framed: string[];
  side: Side | null;
  /** Structures drawn bigger or smaller during the step: the range, and how often the size turned round (twice a beat). */
  scales: Record<string, { min: number; max: number; turns: number }>;
  dots: DotsTrace[];
  drawings: DrawingTrace[];
}

export interface TrialResult {
  problems: string[];
  /** One per step, in order; empty when the code failed before every step was played. */
  steps: StepShown[];
  /** With `trace` asked for: one per step played, and the colours `lumen.colors` names. */
  trace?: StepTrace[];
  colors?: Record<string, string>;
}

const FRAME = 1 / 30;
const MAX_STEP_TRIAL_SECONDS = 8;
const DEFAULT_STEP_TRIAL_SECONDS = 4;
/** How far outside the model's box, as a share of its largest side, a dot may be before it counts as lost. */
const STRAY_MARGIN = 0.5;

/** A trace follows this many dots of each set, and notes where they are this often. */
const TRACKED_DOTS = 12;
const NEW_TRACKS_A_LOOK = 4;
const TRACK_EVERY_SECONDS = 0.1;
const MAX_DRAWINGS = 20;
const NAMED_COLORS = { oxygenRich: OXYGEN_RICH_GLOW, oxygenPoor: OXYGEN_POOR_GLOW, highlight: HIGHLIGHT_COLOR, compare: COMPARE_COLOR, damage: DAMAGE_COLOR, lost: LOST_COLOR };

const hex = (color: THREE.ColorRepresentation) => `#${new THREE.Color(color).getHexString()}`;
const short = (n: number) => Number(n.toFixed(4));
const asPoint = (v: THREE.Vector3): Point => [short(v.x), short(v.y), short(v.z)];

const round = (point: THREE.Vector3) => `[${point.toArray().map((n) => Number(n.toFixed(4))).join(", ")}]`;

/** A viewer that only remembers what it was last told. */
function recordingHost(bounds: TrialInput["bounds"]) {
  const seen = {
    tints: new Map<string, unknown>(),
    seeThrough: new Map<string, number>(),
    labelled: [] as string[],
    notes: [] as { text: string; structure?: string | null; point?: Point | null }[],
    hidden: [] as string[],
    framed: "",
    framedIds: [] as string[],
    side: null as Side | null,
    scales: new Map<string, number>(),
  };
  const host: AnimationHost = {
    structureIds: structures.map((structure) => structure.id),
    removeLayer: () => undefined,
    boundsOf: (id) => {
      const box = bounds[id];
      if (!box) return null;
      return { min: box.min, max: box.max, center: middleOf(id, box.min, box.max) };
    },
    setTints: (colors) => void (seen.tints = new Map(colors)),
    setSeeThrough: (opacities) => void (seen.seeThrough = new Map(opacities)),
    setScales: (scales) => void (seen.scales = new Map(scales)),
    setLabelled: (ids) => void (seen.labelled = [...ids]),
    setNotes: (notes) => void (seen.notes = [...notes]),
    frame: (ids, side) => {
      seen.framed = `${[...ids].sort().join(",")}@${side}`;
      seen.framedIds = [...ids];
      seen.side = side;
    },
    setHidden: (ids) => void (seen.hidden = [...ids]),
  };
  return { host, seen };
}

/** Run an animation's code through every step. Returns what is wrong with it, or an empty list. */
export function tryAnimation(input: TrialInput): string[] {
  return runTrial(input).problems;
}

/** Run an animation's code through every step: what is wrong with it, and what each step showed. */
export function runTrial(input: TrialInput): TrialResult {
  const failed = (problem: string): TrialResult => ({ problems: [problem], steps: [] });
  const { host, seen } = recordingHost(input.bounds);
  const layer = new THREE.Group();
  const model = new THREE.Box3();
  Object.values(input.bounds).forEach((box) => model.union(new THREE.Box3(new THREE.Vector3(...box.min), new THREE.Vector3(...box.max))));
  const size = model.getSize(new THREE.Vector3());
  const reach = model.clone().expandByScalar(STRAY_MARGIN * Math.max(size.x, size.y, size.z));

  const animation = new AnimationRun(input.code, host, layer, () => undefined, input.steps, 0, input.skills ?? []);
  if (animation.error !== null) return failed(`The code failed while setting up or entering step 1: ${animation.error}`);

  /** Where the dots drawn now are: how many, and one that is far from the model, if any. */
  const dots = () => {
    const matrix = new THREE.Matrix4();
    const at = new THREE.Vector3();
    let drawn = 0;
    let stray: THREE.Vector3 | null = null;
    let strays = 0;
    layer.traverse((object) => {
      const mesh = object as THREE.InstancedMesh;
      if (!mesh.isInstancedMesh) return;
      for (let index = 0; index < mesh.count; index++) {
        mesh.getMatrixAt(index, matrix);
        if (matrix.elements[0] === 0) continue; // scaled to nothing: hidden
        drawn += 1;
        at.setFromMatrixPosition(matrix);
        if (!reach.containsPoint(at)) {
          strays += 1;
          stray ??= at.clone();
        }
      }
    });
    return { drawn, stray, strays };
  };
  /** What a step looks like, leaving out what moves: enough to tell two steps apart. */
  const look = (drawn: number) =>
    JSON.stringify([
      [...seen.tints.keys()].sort(),
      [...seen.seeThrough].sort(),
      [...seen.labelled].sort(),
      seen.notes.map((note) => note.text).sort(),
      [...seen.hidden].sort(),
      seen.framed,
      drawn > 0,
    ]);

  /** The structures shown now, by each of the means a student can see. */
  const shownNow = (): Record<Means, string[]> => ({
    tinted: [...seen.tints.keys()],
    labelled: seen.labelled,
    framed: seen.framedIds,
    noted: seen.notes.flatMap((note) => (note.structure ? [note.structure] : [])),
  });
  const MEANS: Means[] = ["tinted", "labelled", "framed", "noted"];

  /** The sets of dots there are, in the order the code made them. */
  const dotSets = () => {
    const sets: THREE.InstancedMesh[] = [];
    layer.traverse((object) => {
      if ((object as THREE.InstancedMesh).isInstancedMesh) sets.push(object as THREE.InstancedMesh);
    });
    return sets;
  };
  /** What the code drew for itself and can be seen: meshes, lines and points that are not dots. */
  const drawings = (): DrawingTrace[] => {
    layer.updateMatrixWorld(true);
    const found: DrawingTrace[] = [];
    layer.traverse((object) => {
      const drawn = object as THREE.Mesh;
      if ((object as THREE.InstancedMesh).isInstancedMesh || !(drawn.isMesh || (object as THREE.Line).isLine || (object as THREE.Points).isPoints)) return;
      for (let up: THREE.Object3D | null = object; up; up = up.parent) if (!up.visible) return;
      const material = (Array.isArray(drawn.material) ? drawn.material[0] : drawn.material) as (THREE.Material & { color?: THREE.Color }) | undefined;
      const opacity = material ? (material.transparent ? material.opacity : 1) : 1;
      const box = new THREE.Box3().setFromObject(object);
      if (opacity <= 0 || box.isEmpty() || found.length >= MAX_DRAWINGS) return;
      found.push({
        kind: `${object.type}${drawn.geometry?.type ? ` (${drawn.geometry.type})` : ""}`,
        center: asPoint(box.getCenter(new THREE.Vector3())),
        size: asPoint(box.getSize(new THREE.Vector3())),
        color: material?.color ? hex(material.color) : null,
        opacity: short(opacity),
      });
    });
    return found;
  };

  const problems: string[] = [];
  const steps: StepShown[] = [];
  const trace: StepTrace[] = [];
  const looks: string[] = [];
  const astray: number[] = [];
  let firstLost: string | null = null;
  for (let step = 0; step < input.steps; step++) {
    const name = `step ${step + 1}`;
    animation.setStep(step);
    if (animation.error !== null) return failed(`The code failed on entering ${name}: ${animation.error}`);
    const shown = Object.fromEntries(MEANS.map((means) => [means, new Set(shownNow()[means])])) as Record<Means, Set<string>>;
    const keep = () => {
      const now = shownNow();
      MEANS.forEach((means) => now[means].forEach((id) => shown[means].add(id)));
    };
    const play = Math.min(MAX_STEP_TRIAL_SECONDS, input.seconds?.[step] ?? DEFAULT_STEP_TRIAL_SECONDS);
    let most = 0;
    let lost: ReturnType<typeof dots> | null = null;
    // For the trace: the sizes structures went through, and a few dots of each set followed through the step.
    const sizes = new Map<string, { min: number; max: number; turns: number; last: number; rising: number }>();
    const followed = new Map<THREE.InstancedMesh, { drawn: number; times: number[]; indexes: number[]; tracks: (Point | null)[][]; radii: number[]; colors: string[][] }>();
    let sampled = -Infinity;
    const follow = (played: number) => {
      seen.scales.forEach((scale, id) => {
        const size = sizes.get(id) ?? { min: scale, max: scale, turns: 0, last: scale, rising: 0 };
        const rising = Math.sign(scale - size.last);
        if (rising !== 0 && size.rising !== 0 && rising !== size.rising) size.turns += 1;
        sizes.set(id, { min: Math.min(size.min, scale), max: Math.max(size.max, scale), turns: size.turns, last: scale, rising: rising || size.rising });
      });
      const sample = played - sampled >= TRACK_EVERY_SECONDS - FRAME / 2;
      if (sample) sampled = played;
      const matrix = new THREE.Matrix4();
      const at = new THREE.Vector3();
      for (const mesh of dotSets()) {
        const kept = followed.get(mesh) ?? { drawn: 0, times: [], indexes: [], tracks: [], radii: [], colors: [] };
        followed.set(mesh, kept);
        const drawn: number[] = [];
        for (let index = 0; index < mesh.count; index++) {
          mesh.getMatrixAt(index, matrix);
          if (matrix.elements[0] !== 0) drawn.push(index);
        }
        kept.drawn = Math.max(kept.drawn, drawn.length);
        if (!sample) continue;
        // The dots to follow are taken from those drawn now, a few more at each look until there are enough.
        // Every so-manieth dot of the set would miss a set that draws, say, each fourth dot in this step; and
        // taking them over several looks follows more than the first few dots of a stream that is still growing.
        const fresh = drawn.filter((index) => !kept.indexes.includes(index));
        const more = Math.min(TRACKED_DOTS - kept.indexes.length, NEW_TRACKS_A_LOOK, fresh.length);
        for (let pick = 0; pick < more; pick++) {
          kept.indexes.push(fresh[Math.floor(((pick + 0.5) * fresh.length) / more)]);
          kept.tracks.push(kept.times.map(() => null));
          kept.colors.push([]);
        }
        kept.times.push(short(played));
        kept.indexes.forEach((index, tracked) => {
          mesh.getMatrixAt(index, matrix);
          if (matrix.elements[0] === 0) return void kept.tracks[tracked].push(null);
          kept.tracks[tracked].push(asPoint(at.setFromMatrixPosition(matrix)));
          kept.radii.push(matrix.elements[0]);
          if (mesh.instanceColor) kept.colors[tracked].push(hex(new THREE.Color().fromBufferAttribute(mesh.instanceColor, index)));
        });
      }
    };
    for (let played = 0; played < play; played += FRAME) {
      animation.frame(FRAME);
      if (animation.error !== null) return failed(`The code failed ${played.toFixed(1)} s into ${name}: ${animation.error}`);
      keep();
      const now = dots();
      most = Math.max(most, now.drawn);
      if (now.stray && !lost) lost = now;
      if (input.trace) follow(played);
    }
    if (lost?.stray) {
      astray.push(step + 1);
      firstLost ??= `in ${name}, ${lost.strays} of the ${lost.drawn} drawn, one of them at ${round(lost.stray)}`;
    }
    looks.push(look(most));
    steps.push({
      tinted: [...shown.tinted].sort(),
      labelled: [...shown.labelled].sort(),
      framed: [...shown.framed].sort(),
      noted: [...shown.noted].sort(),
      dots: most > 0,
    });
    if (input.trace) {
      const commonest = (values: string[]) => {
        const counts = new Map<string, number>();
        values.forEach((value) => counts.set(value, (counts.get(value) ?? 0) + 1));
        return [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] ?? hex(HIGHLIGHT_COLOR);
      };
      const middle = (values: number[]) => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)] ?? 0;
      trace.push({
        played: play,
        tints: Object.fromEntries([...seen.tints].map(([id, color]) => [id, hex(color as THREE.ColorRepresentation)])),
        seeThrough: Object.fromEntries([...seen.seeThrough].map(([id, opacity]) => [id, short(opacity)])),
        hidden: [...seen.hidden].sort(),
        labelled: [...seen.labelled].sort(),
        notes: seen.notes.map((note) => ({ ...note })),
        framed: [...seen.framedIds],
        side: seen.side,
        scales: Object.fromEntries(
          [...sizes].filter(([, size]) => size.max - size.min > 0.001).map(([id, size]) => [id, { min: short(size.min), max: short(size.max), turns: size.turns }]),
        ),
        dots: [...followed]
          .filter(([, kept]) => kept.drawn > 0)
          .map(([mesh, kept]) => ({
            count: mesh.count,
            drawn: kept.drawn,
            color: commonest(kept.colors.flat()),
            radius: short(middle(kept.radii)),
            times: kept.times,
            tracks: kept.tracks,
            trackColors: kept.colors.map((seen) => commonest(seen)),
          })),
        drawings: drawings(),
      });
    }
  }
  if (firstLost) {
    problems.push(
      `Some dots are drawn far from the model (step ${astray.join(", ")}): ${firstLost}. ` +
        `The model lies between ${round(model.min)} and ${round(model.max)}; everything is in metres in the model's frame.`,
    );
  }
  if (input.steps > 1 && new Set(looks).size === 1) {
    problems.push(
      "Every step looks the same: nothing that is named, captioned, tinted, faded or framed changes from one step to the next, and the same steps have dots. " +
        "Show a different stage at each step: return { enter(step) { ... }, update(t, dt) { ... } } and read lumen.step in update.",
    );
  }

  // A student steps back, and jumps: a step must be able to begin after any other.
  const visits = [0, input.steps - 1, Math.floor(input.steps / 2), 0];
  for (const step of visits) {
    animation.setStep(step);
    for (let frame = 0; frame < 10 && animation.error === null; frame++) animation.frame(FRAME);
    if (animation.error !== null) return { problems: [...problems, `The code failed when step ${step + 1} was shown again after a later step: ${animation.error}`], steps };
  }
  animation.dispose();
  if (input.trace) return { problems, steps, trace, colors: Object.fromEntries(Object.entries(NAMED_COLORS).map(([name, color]) => [name, hex(color)])) };
  return { problems, steps };
}
