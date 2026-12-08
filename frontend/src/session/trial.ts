import * as THREE from "three";
import type { Point } from "../centerlines.ts";
import { structures } from "../registry.ts";
import { AnimationRun, type AnimationHost } from "./animation.ts";
import type { SkillSource } from "./skills.ts";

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

export interface TrialResult {
  problems: string[];
  /** One per step, in order; empty when the code failed before every step was played. */
  steps: StepShown[];
}

const FRAME = 1 / 30;
const MAX_STEP_TRIAL_SECONDS = 8;
const DEFAULT_STEP_TRIAL_SECONDS = 4;
/** How far outside the model's box, as a share of its largest side, a dot may be before it counts as lost. */
const STRAY_MARGIN = 0.5;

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
  };
  const host: AnimationHost = {
    structureIds: structures.map((structure) => structure.id),
    removeLayer: () => undefined,
    boundsOf: (id) => {
      const box = bounds[id];
      if (!box) return null;
      return { min: box.min, max: box.max, center: [0, 1, 2].map((axis) => (box.min[axis] + box.max[axis]) / 2) as unknown as Point };
    },
    setTints: (colors) => void (seen.tints = new Map(colors)),
    setSeeThrough: (opacities) => void (seen.seeThrough = new Map(opacities)),
    setScales: () => undefined,
    setLabelled: (ids) => void (seen.labelled = [...ids]),
    setNotes: (notes) => void (seen.notes = [...notes]),
    frame: (ids, side) => {
      seen.framed = `${[...ids].sort().join(",")}@${side}`;
      seen.framedIds = [...ids];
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

  const problems: string[] = [];
  const steps: StepShown[] = [];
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
    for (let played = 0; played < play; played += FRAME) {
      animation.frame(FRAME);
      if (animation.error !== null) return failed(`The code failed ${played.toFixed(1)} s into ${name}: ${animation.error}`);
      keep();
      const now = dots();
      most = Math.max(most, now.drawn);
      if (now.stray && !lost) lost = now;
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
  return { problems, steps };
}
