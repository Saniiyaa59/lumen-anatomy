import * as THREE from "three";
import { describe, expect, it } from "vitest";
import sample from "../../../assets/fixtures/sessions/coronary_arteries.json";
import { structures } from "../registry.ts";
import type { Point } from "../centerlines.ts";
import { AnimationRun, AnimationStatusStore, type AnimationHost } from "./animation.ts";
import { MAX_CODE_CHARS } from "./format.ts";

/** A viewer that only remembers what it was last told, with every structure a 2 cm box around its own made-up middle. */
function fakeHost() {
  const structureIds = structures.map((structure) => structure.id);
  const seen = {
    tints: new Map<string, unknown>(),
    seeThrough: new Map<string, number>(),
    scales: new Map<string, number>(),
    labelled: [] as string[],
    notes: [] as { text: string; structure?: string | null; point?: Point | null }[],
    hidden: [] as string[],
    framed: [] as { ids: readonly string[]; side: string | null }[],
    removed: 0,
  };
  const host: AnimationHost = {
    structureIds,
    removeLayer: () => void (seen.removed += 1),
    boundsOf: (id) => {
      const index = structureIds.indexOf(id);
      if (index < 0) return null;
      const center: Point = [0.001 * index, 1.2 + 0.001 * index, 0];
      return { min: [center[0] - 0.01, center[1] - 0.01, -0.01], max: [center[0] + 0.01, center[1] + 0.01, 0.01], center };
    },
    setTints: (colors) => void (seen.tints = new Map(colors)),
    setSeeThrough: (opacities) => void (seen.seeThrough = new Map(opacities)),
    setScales: (scales) => void (seen.scales = new Map(scales)),
    setLabelled: (ids) => void (seen.labelled = [...ids]),
    setNotes: (notes) => void (seen.notes = [...notes]),
    frame: (ids, side) => void seen.framed.push({ ids, side }),
    setHidden: (ids) => void (seen.hidden = [...ids]),
  };
  return { host, seen };
}

function run(code: string, steps = 1, step = 0) {
  const { host, seen } = fakeHost();
  const layer = new THREE.Group();
  const errors: string[] = [];
  const animation = new AnimationRun(code, host, layer, (message) => errors.push(message), steps, step);
  return { animation, seen, layer, errors };
}

/** Where a dot is drawn, and how big: a hidden dot has no size. */
function dot(layer: THREE.Group, index: number) {
  const matrix = new THREE.Matrix4();
  (layer.children[0] as THREE.InstancedMesh).getMatrixAt(index, matrix);
  return { at: new THREE.Vector3().setFromMatrixPosition(matrix), size: new THREE.Vector3().setFromMatrixScale(matrix).x };
}

describe("running an animation's code", () => {
  it("sets the model up, calls the returned function each frame with the time so far, and undoes it all at the end", () => {
    const { animation, seen, layer, errors } = run(`
      lumen.tint("right_atrium", lumen.colors.oxygenPoor);
      lumen.opacity("left_ventricle", 0.3);
      lumen.label("right_atrium");
      lumen.note("in here", "right_atrium");
      const dots = lumen.dots(3);
      return (t, dt) => { lumen.scale("right_atrium", 1 - t); dots.place(0, [t, dt, 0]); };
    `);
    expect(errors).toEqual([]);
    expect([...seen.tints.keys()]).toEqual(["right_atrium"]);
    expect(Object.fromEntries(seen.seeThrough)).toEqual({ left_ventricle: 0.3 });
    expect(seen.labelled).toEqual(["right_atrium"]);
    expect(seen.notes).toEqual([{ text: "in here", structure: "right_atrium" }]);
    expect(layer.children).toHaveLength(1);

    animation.frame(0.25);
    animation.frame(0.25);
    expect(Object.fromEntries(seen.scales)).toEqual({ right_atrium: 0.5 });
    const placed = new THREE.Matrix4();
    (layer.children[0] as THREE.InstancedMesh).getMatrixAt(0, placed);
    expect(new THREE.Vector3().setFromMatrixPosition(placed).toArray()).toEqual([0.5, 0.25, 0]);

    animation.dispose();
    expect([seen.tints.size, seen.seeThrough.size, seen.scales.size, seen.labelled.length, seen.notes.length, seen.hidden.length]).toEqual([0, 0, 0, 0, 0, 0]);
    expect(seen.removed).toBe(1);
  });

  it("takes an object with an update function as well", () => {
    const { animation, seen, errors } = run(`return { update: (t) => lumen.scale("right_atrium", 2) };`);
    animation.frame(0.1);
    expect(errors).toEqual([]);
    expect(Object.fromEntries(seen.scales)).toEqual({ right_atrium: 2 });
  });

  it("hides a structure faded all the way, and lets a group stand for everything in it", () => {
    const { seen } = run(`
      lumen.opacity("pulmonary_valve", 0);
      lumen.opacity("right_atrium", 0.5);
      lumen.opacity("right_atrium", 1);
      return () => {};
    `);
    expect([...seen.hidden].sort()).toEqual([
      "anterior_semilunar_leaflet_of_pulmonary_valve",
      "left_semilunar_leaflet_of_pulmonary_valve",
      "right_semilunar_leaflet_of_pulmonary_valve",
    ]);
    expect(seen.seeThrough.size).toBe(0);
  });

  it("keeps numbers inside what the viewer can draw", () => {
    const { seen } = run(`lumen.scale("right_atrium", 50); lumen.opacity("left_atrium", -3); return () => {};`);
    expect(Object.fromEntries(seen.scales)).toEqual({ right_atrium: 3 });
    expect(seen.hidden).toEqual(["left_atrium"]);
  });

  it.each([
    ["code that does not parse", "const = ;", /./],
    ["no function returned", `lumen.tint("right_atrium", 0xff0000);`, /must return the function/],
    ["a structure that is not on the model", `lumen.tint("spleen", 0xff0000); return () => {};`, /lumen\.tint: "spleen" is not a structure or a group/],
    ["a vessel with no centre line", `lumen.centerline("pulmonary_trunk"); return () => {};`, /lumen\.centerline: "pulmonary_trunk"/],
    ["a number that is not one", `lumen.opacity("right_atrium", NaN); return () => {};`, /lumen\.opacity: expected a number/],
    ["too many dots", `lumen.dots(5000); return () => {};`, /lumen\.dots/],
    ["a note that is too long", `lumen.note("${"x".repeat(40)}", "right_atrium"); return () => {};`, /lumen\.note/],
    ["code that is too long", `return () => {}; //${"x".repeat(MAX_CODE_CHARS)}`, /the most allowed is/],
  ])("stops with a message that names the mistake: %s", (_name, code, message) => {
    const { animation, seen, errors } = run(`lumen.tint("left_atrium", 0x00ff00);\n${code}`);
    expect(animation.error).toMatch(message);
    expect(errors).toEqual([animation.error]);
    // What the code did before the mistake is undone too.
    expect(seen.tints.size).toBe(0);
    expect(seen.removed).toBe(1);
  });

  it("stops when a frame throws, undoes its changes, and ignores frames after that", () => {
    const { animation, seen, errors } = run(`
      lumen.tint("right_atrium", 0xff0000);
      return (t) => { if (t > 0.15) throw new Error("ran out of road"); };
    `);
    animation.frame(0.1);
    expect(animation.error).toBeNull();
    animation.frame(0.1);
    animation.frame(0.1);
    expect(errors).toEqual(["ran out of road"]);
    expect(seen.tints.size).toBe(0);
    expect(seen.removed).toBe(1);
  });

  it("stops an animation whose frames take too long to work out", () => {
    const { animation } = run(`return () => { const until = performance.now() + 30; while (performance.now() < until); };`);
    for (let frame = 0; frame < 30 && animation.error === null; frame++) animation.frame(0.016);
    expect(animation.error).toMatch(/too slow/);
  });

  it("keeps the page and the network out of the code's reach", () => {
    const { animation } = run(`
      const names = [typeof window, typeof document, typeof fetch, typeof globalThis, typeof setTimeout, typeof Function];
      if (names.some((name) => name !== "undefined")) throw new Error("reached " + names.join(" "));
      return () => {};
    `);
    expect(animation.error).toBeNull();
  });

  it("keeps Node out of reach too, for when the backend tries the code out", () => {
    const { animation } = run(`
      const names = [typeof process, typeof require, typeof module, typeof Buffer, typeof global];
      if (names.some((name) => name !== "undefined")) throw new Error("reached " + names.join(" "));
      return () => {};
    `);
    expect(animation.error).toBeNull();
  });

  it("lets the code use a hidden name for a variable of its own", () => {
    const { animation, seen } = run(`
      const top = lumen.bounds("right_atrium").max[1];
      const history = [];
      let location = lumen.center("right_atrium");
      const frames = 3, parent = "right_atrium", open = true;
      return (t) => { history.push(t); if (open && history.length === frames && location[1] < top) lumen.label(parent); };
    `);
    for (let frame = 0; frame < 3; frame++) animation.frame(0.1);
    expect(animation.error).toBeNull();
    expect(seen.labelled).toEqual(["right_atrium"]);
  });
});

describe("an animation in steps", () => {
  const STEPPED = `
    lumen.opacity("left_ventricle", 0.3);
    lumen.note("always here", "left_ventricle");
    const dots = lumen.dots(2);
    const entered = [];
    return {
      enter(step) {
        entered.push(step);
        lumen.label(step === 0 ? "right_atrium" : "right_ventricle");
        lumen.note("step " + step + " of " + lumen.steps, "right_atrium");
        if (step === 2) lumen.tint("right_ventricle", 0xff0000);
      },
      update(t) {
        lumen.scale("right_atrium", 1 + lumen.stepTime);
        if (lumen.step === 0) dots.place(0, [entered.length, t, 0]);
      },
    };
  `;

  it("starts on the step it is given, and tells the code how many there are", () => {
    const { seen, errors } = run(STEPPED, 3, 1);
    expect(errors).toEqual([]);
    expect(seen.labelled).toEqual(["right_ventricle"]);
    expect(seen.notes.map((note) => note.text)).toEqual(["always here", "step 1 of 3"]);
  });

  it("puts the model back as the code set it up before each step, so a step only says what it adds", () => {
    const { animation, seen, layer, errors } = run(STEPPED, 3);
    animation.frame(0.5);
    expect(dot(layer, 0).size).toBeGreaterThan(0);
    expect(Object.fromEntries(seen.scales)).toEqual({ right_atrium: 1.5 });

    animation.setStep(2);
    expect(seen.labelled).toEqual(["right_ventricle"]);
    expect(seen.notes.map((note) => note.text)).toEqual(["always here", "step 2 of 3"]);
    expect([...seen.tints.keys()]).toEqual(["right_ventricle"]);
    // What the last step moved is undone: the scale is gone and its dot is hidden.
    expect(seen.scales.size).toBe(0);
    expect(dot(layer, 0).size).toBe(0);
    expect(Object.fromEntries(seen.seeThrough)).toEqual({ left_ventricle: 0.3 });

    animation.setStep(0);
    expect(seen.labelled).toEqual(["right_atrium"]);
    expect(seen.tints.size).toBe(0);
    expect(errors).toEqual([]);
  });

  it("counts a step's time from when it began, while the whole animation's time runs on", () => {
    const { animation, seen, layer } = run(STEPPED, 3);
    animation.frame(0.5);
    animation.setStep(1);
    animation.frame(0.25);
    expect(Object.fromEntries(seen.scales)).toEqual({ right_atrium: 1.25 });
    animation.setStep(0);
    animation.frame(0.25);
    // `t` is 1 by now; the code has entered three steps.
    expect(dot(layer, 0).at.toArray()).toEqual([3, 1, 0]);
  });

  it("keeps a step inside the part, and does nothing when asked for the step it is on", () => {
    const { animation, seen } = run(STEPPED, 3);
    animation.setStep(0);
    animation.setStep(9);
    expect(seen.notes.map((note) => note.text)).toEqual(["always here", "step 2 of 3"]);
    animation.setStep(9);
    animation.frame(0.5);
    // Asking again did not start the step over.
    animation.setStep(2);
    animation.frame(0.5);
    expect(Object.fromEntries(seen.scales)).toEqual({ right_atrium: 2 });
  });

  it("takes an object with only `enter`, for an animation that changes by step and never moves", () => {
    const { animation, seen, errors } = run(`return { enter(step) { lumen.label(step ? "right_ventricle" : "right_atrium"); } };`, 2);
    animation.frame(0.1);
    animation.setStep(1);
    expect(errors).toEqual([]);
    expect(seen.labelled).toEqual(["right_ventricle"]);
  });

  it("stops with the reason when a step can't be entered, and undoes everything", () => {
    const { animation, seen, errors } = run(
      `lumen.tint("right_atrium", 0xff0000); return { enter(step) { if (step === 1) lumen.label("spleen"); } };`,
      2,
    );
    expect(animation.error).toBeNull();
    animation.setStep(1);
    expect(errors).toEqual([animation.error]);
    expect(animation.error).toMatch(/lumen\.label: "spleen"/);
    expect(seen.tints.size).toBe(0);
    expect(seen.removed).toBe(1);
  });
});

describe("the sample session's animation", () => {
  const rightHeart = sample.parts.find((part) => part.kind === "code_animation")!;
  const steps = rightHeart.steps!;

  it("shows each of its steps without a mistake, with its own names and captions", () => {
    const { animation, seen, layer, errors } = run(rightHeart.code!, steps.length);
    const shown = steps.map((_, step) => {
      animation.setStep(step);
      for (let frame = 0; frame < 120; frame++) animation.frame(1 / 60);
      let drawn = 0;
      for (let index = 0; index < 180; index++) if (dot(layer, index).size > 0) drawn += 1;
      return { labelled: seen.labelled, notes: seen.notes.map((note) => note.text), framed: seen.framed.length, drawn };
    });
    expect(errors).toEqual([]);
    expect(shown.map((step) => step.labelled)).toEqual([
      ["superior_vena_cava", "inferior_vena_cava_thoracic_part"],
      ["right_atrium"],
      ["right_atrium", "right_ventricle"],
      ["right_ventricle"],
      ["pulmonary_trunk"],
      ["right_atrium", "right_ventricle", "pulmonary_trunk"],
    ]);
    expect(shown.map((step) => step.notes)).toEqual([
      ["from the upper body", "from the lower body"],
      [],
      ["tricuspid valve"],
      ["pulmonary valve"],
      ["to the lungs"],
      ["from the upper body", "from the lower body", "to the lungs"],
    ]);
    // The camera moves once for each step, and every step has blood on its stretch: all of it only on the last.
    expect(shown.map((step) => step.framed)).toEqual([1, 2, 3, 4, 5, 6]);
    shown.slice(0, 5).forEach((step) => expect(step.drawn).toBeGreaterThan(0));
    shown.slice(0, 5).forEach((step) => expect(step.drawn).toBeLessThan(shown[5].drawn));
  });

  it("moves blood along both routes on its last step", () => {
    const { animation, seen, layer, errors } = run(rightHeart.code!, steps.length, steps.length - 1);
    animation.frame(0.5);
    // Every dot is on one route or the other; find one of each that is in mid-stream.
    const moved = [0, 90].map((first) => {
      const before = Array.from({ length: 90 }, (_, index) => dot(layer, first + index).at.clone());
      for (let frame = 0; frame < 30; frame++) animation.frame(1 / 60);
      return before.filter((at, index) => dot(layer, first + index).at.distanceTo(at) > 0.001).length;
    });
    expect(errors).toEqual([]);
    expect(moved[0]).toBeGreaterThan(40);
    expect(moved[1]).toBeGreaterThan(40);
    // The chambers squeeze, a little, and never grow.
    expect([...seen.scales.values()].every((scale) => scale > 0.9 && scale <= 1)).toBe(true);
  });
});

describe("the animation's status", () => {
  it("clears the error and counts up when the code is to be run again", () => {
    const status = new AnimationStatusStore();
    let told = 0;
    status.subscribe(() => (told += 1));
    status.setError("oops");
    status.setFixing(true);
    status.setFixing(true); // no change, so nobody is told
    expect(status.getState()).toEqual({ error: "oops", fixing: true, replays: 0 });
    status.replay();
    expect(status.getState()).toEqual({ error: null, fixing: false, replays: 1 });
    status.reset();
    expect(status.getState()).toEqual({ error: null, fixing: false, replays: 0 });
    expect(told).toBe(4);
  });
});
