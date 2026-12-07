import * as THREE from "three";
import { describe, expect, it } from "vitest";
import { centerlines, type Point } from "../centerlines.ts";
import { structures } from "../registry.ts";
import { AnimationRun, type AnimationHost } from "./animation.ts";

/*
 * The helpers an animation is given as `kit`, tried through the real runner: the code
 * under test is what the agent would write. The centre lines are the model's own; the
 * chambers are boxes, the left ventricle's put just below where the ascending aorta begins.
 */

const V = (p: Point) => new THREE.Vector3(...p);
const ascending = centerlines.pieces("ascending_aorta")[0].points;
const arch = centerlines.pieces("aortic_arch")[0].points;
const archMiddle = V(arch[Math.floor(arch.length / 2)]);
/** The end of the ascending aorta away from the arch: where it leaves the heart. */
const root = [ascending[0], ascending[ascending.length - 1]].map(V).sort((a, b) => b.distanceTo(archMiddle) - a.distanceTo(archMiddle))[0];
const ventricle: Point = [root.x, root.y - 0.02, root.z];

function host() {
  const structureIds = structures.map((structure) => structure.id);
  const seen = {
    tints: new Map<string, unknown>(),
    seeThrough: new Map<string, number>(),
    scales: new Map<string, number>(),
    labelled: [] as string[],
    notes: [] as { text: string; structure?: string | null; point?: Point | null }[],
    framed: [] as { ids: readonly string[]; side: string | null }[],
  };
  const fake: AnimationHost = {
    structureIds,
    removeLayer: () => undefined,
    boundsOf: (id) => {
      const index = structureIds.indexOf(id);
      if (index < 0) return null;
      const center: Point = id === "left_ventricle" ? ventricle : [0.001 * index, 1.2 + 0.001 * index, 0];
      return { min: [center[0] - 0.01, center[1] - 0.01, center[2] - 0.01], max: [center[0] + 0.01, center[1] + 0.01, center[2] + 0.01], center };
    },
    setTints: (colors) => void (seen.tints = new Map(colors)),
    setSeeThrough: (opacities) => void (seen.seeThrough = new Map(opacities)),
    setScales: (scales) => void (seen.scales = new Map(scales)),
    setLabelled: (ids) => void (seen.labelled = [...ids]),
    setNotes: (notes) => void (seen.notes = [...notes]),
    frame: (ids, side) => void seen.framed.push({ ids, side }),
    setHidden: () => undefined,
  };
  return { fake, seen };
}

/** Run code through the real runner, with what the viewer was told. */
function run(code: string, steps = 1) {
  const { fake, seen } = host();
  const layer = new THREE.Group();
  const errors: string[] = [];
  const animation = new AnimationRun(code, fake, layer, (message) => errors.push(message), steps);
  return { animation, seen, layer, errors };
}

/** Run set-up code and read back a value it works out: the code throws it as JSON, and the runner reports it as its error. */
function value<T>(setup: string, expression: string): T {
  const { fake } = host();
  let message = "";
  new AnimationRun(`${setup}\nthrow new Error("VALUE " + JSON.stringify(${expression}));`, fake, new THREE.Group(), (error) => (message = error));
  if (!message.startsWith("VALUE ")) throw new Error(message);
  return JSON.parse(message.slice(6)) as T;
}

/** Run code that should fail, and return why. */
function failure(code: string, steps = 1): string {
  const { fake } = host();
  let message = "";
  new AnimationRun(code, fake, new THREE.Group(), (error) => (message = error), steps);
  return message;
}

describe("kit.route", () => {
  it("joins tubes into one path that runs with the blood, whichever way their centre lines are stored", () => {
    const forward = value<{ start: number[]; end: number[] }>(`const r = kit.route(["ascending_aorta", "aortic_arch"]);`, `{ start: r.at(0), end: r.at(1) }`);
    const backward = value<{ start: number[]; end: number[] }>(`const r = kit.route(["aortic_arch", "ascending_aorta"]);`, `{ start: r.at(0), end: r.at(1) }`);
    // Leaving from the root, ending at the far end of the arch.
    expect(V(forward.start as unknown as Point).distanceTo(root)).toBeLessThan(0.002);
    expect(V(backward.end as unknown as Point).distanceTo(root)).toBeLessThan(0.002);
    expect(V(forward.end as unknown as Point).distanceTo(V(backward.start as unknown as Point))).toBeLessThan(0.002);
  });

  it("gives each stop its own stretch, in order, and starts a chamber at the beginning", () => {
    const spans = value<number[][]>(
      `const r = kit.route(["left_ventricle", "ascending_aorta", "aortic_arch"]);`,
      `["left_ventricle", "ascending_aorta", "aortic_arch"].map((s) => r.span(s))`,
    );
    expect(spans[0][0]).toBe(0);
    expect(spans[2][1]).toBe(1);
    for (let i = 0; i < spans.length; i++) expect(spans[i][0]).toBeLessThanOrEqual(spans[i][1]);
    expect(spans[0][1]).toBeLessThanOrEqual(spans[1][0] + 0.01);
    expect(spans[1][1]).toBeLessThanOrEqual(spans[2][0] + 0.01);
  });

  it("knows how narrow it gets, and where it passes closest to a point", () => {
    const found = value<{ narrowest: number; nearRoot: number; length: number }>(
      `const r = kit.route(["ascending_aorta", "aortic_arch"]);`,
      `{ narrowest: r.narrowest, nearRoot: r.nearest(${JSON.stringify([root.x, root.y, root.z])}), length: r.length }`,
    );
    const radii = [...centerlines.pieces("ascending_aorta")[0].radius, ...centerlines.pieces("aortic_arch")[0].radius];
    expect(found.narrowest).toBeCloseTo(Math.min(...radii), 6);
    expect(found.nearRoot).toBeLessThan(0.02);
    expect(found.length).toBeGreaterThan(0.02);
  });

  it("names a stop it doesn't know, and a span it doesn't have", () => {
    expect(failure(`kit.route(["left_ventrical", "aortic_arch"]); return () => {};`)).toContain('kit.route: "left_ventrical" is not a structure on this model');
    expect(failure(`kit.route(["ascending_aorta"]).span("aortic_arch"); return () => {};`)).toContain('kit.route.span: "aortic_arch" is not one of this route\'s stops (ascending_aorta)');
    expect(failure(`kit.route(["left_ventricle"]); return () => {};`)).toContain("at least two places");
  });
});

describe("kit.stream", () => {
  it("draws dots only on the stretch asked for, darker than the color given, with width under the narrowest tube", () => {
    const { animation, layer, errors } = run(`
      const r = kit.route(["ascending_aorta", "aortic_arch"]);
      const blood = kit.stream(r, { count: 100, color: 0xff0000 });
      return (t, dt) => blood.draw(dt, { from: 0.5, to: 1 });
    `);
    animation.frame(0.1);
    expect(errors).toEqual([]);
    const mesh = layer.children[0] as THREE.InstancedMesh;
    const matrix = new THREE.Matrix4();
    let drawn = 0;
    for (let i = 0; i < 100; i++) {
      mesh.getMatrixAt(i, matrix);
      if (matrix.elements[0] !== 0) drawn += 1;
    }
    expect(drawn).toBeGreaterThan(30);
    expect(drawn).toBeLessThan(70);
    const color = new THREE.Color();
    mesh.getColorAt(0, color);
    expect(color.r).toBeLessThan(0.6);
    expect(color.r).toBeGreaterThan(0);
  });

  it("keeps the stream inside the narrowest tube by default, and lets the code ask for its own width", () => {
    const spread = (options: string) => {
      const { animation, layer } = run(`
        const r = kit.route(["ascending_aorta", "aortic_arch"]);
        const blood = kit.stream(r, { count: 200${options} });
        return (t, dt) => blood.draw(dt);
      `);
      animation.frame(0.1);
      const mesh = layer.children[0] as THREE.InstancedMesh;
      const matrix = new THREE.Matrix4();
      const at = new THREE.Vector3();
      const line = [...ascending, ...arch].map(V);
      let widest = 0;
      for (let i = 0; i < 200; i++) {
        mesh.getMatrixAt(i, matrix);
        at.setFromMatrixPosition(matrix);
        widest = Math.max(widest, Math.min(...line.map((p) => p.distanceTo(at))));
      }
      return widest;
    };
    const narrowest = Math.min(...centerlines.pieces("ascending_aorta")[0].radius, ...centerlines.pieces("aortic_arch")[0].radius);
    // A little room for the curve cutting between centre-line points.
    expect(spread("")).toBeLessThan(Math.min(0.005, 0.7 * narrowest) + 0.001);
    expect(spread(", width: 0.02")).toBeGreaterThan(0.01);
  });
});

describe("kit.heartbeat and kit.pump", () => {
  it("squeezes for the first part of each beat and rests for the rest", () => {
    const beats = value<{ squeeze: number; contracting: boolean }[]>("", `[0, 0.32, 1.0, 1.6 + 0.32].map((t) => kit.heartbeat(t))`);
    expect(beats[0].squeeze).toBe(0);
    expect(beats[1].squeeze).toBeCloseTo(1, 5);
    expect(beats[1].contracting).toBe(true);
    expect(beats[2].contracting).toBe(false);
    expect(beats[2].squeeze).toBe(0);
    expect(beats[3].squeeze).toBeCloseTo(1, 5);
  });

  it("draws a chamber a little smaller while it squeezes", () => {
    const { animation, seen, errors } = run(`return (t) => kit.pump("left_ventricle", 1, 0.1);`);
    animation.frame(0.1);
    expect(errors).toEqual([]);
    expect(seen.scales.get("left_ventricle")).toBeCloseTo(0.9, 6);
  });
});

describe("kit.seeThrough, kit.ramp and kit.ease", () => {
  it("fades everything, brings the path out a little and tints it", () => {
    const { seen, errors } = run(`kit.seeThrough({ path: ["aortic_arch"], tint: 0xff0000 }); return () => {};`);
    expect(errors).toEqual([]);
    expect(seen.seeThrough.get("right_atrium")).toBeCloseTo(0.12);
    expect(seen.seeThrough.get("aortic_arch")).toBeCloseTo(0.3);
    expect([...seen.tints.keys()]).toEqual(["aortic_arch"]);
  });

  it("ramps from 0 to 1 over the time given, and eases in and out", () => {
    expect(value<number[]>("", `[kit.ramp(0), kit.ramp(0.25), kit.ramp(2), kit.ramp(1, 2), kit.ease(0.5), kit.ease(-1)]`)).toEqual([0, 0.5, 1, 0.5, 0.5, 0]);
  });
});

describe("kit.steps", () => {
  it("brings out, labels, captions and frames what each step lists, and hands back its entry", () => {
    const { animation, seen, errors } = run(
      `
      const steps = kit.steps([
        { show: ["left_atrium"], note: ["squeezes", "left_atrium"], camera: ["left_atrium"], span: [0, 0.5] },
        { label: "aortic_arch", note: [["one", [0, 0, 0]], ["two", new THREE.Vector3(1, 2, 3)]], camera: { look: ["aortic_arch"], side: "left" }, span: [0.5, 1] },
      ]);
      return { enter: steps.enter, update() { if (steps.current().span[0] !== (lumen.step ? 0.5 : 0)) throw new Error("wrong entry"); } };
    `,
      2,
    );
    expect(errors).toEqual([]);
    expect(seen.seeThrough.get("left_atrium")).toBeCloseTo(0.4);
    expect(seen.labelled).toEqual(["left_atrium"]);
    expect(seen.notes).toEqual([{ text: "squeezes", structure: "left_atrium" }]);
    animation.frame(0.1);
    animation.setStep(1);
    animation.frame(0.1);
    expect(errors).toEqual([]);
    expect(seen.labelled).toEqual(["aortic_arch"]);
    expect(seen.notes).toEqual([
      { text: "one", point: [0, 0, 0] },
      { text: "two", point: [1, 2, 3] },
    ]);
    expect(seen.framed.at(-1)).toEqual({ ids: ["aortic_arch"], side: "left" });
  });

  it("refuses a table with a different number of entries than the part has steps", () => {
    expect(failure(`kit.steps([{}, {}]); return () => {};`, 3)).toContain("kit.steps: the list has 2 entries but the part has 3 steps");
    expect(failure(`kit.steps([{ span: [0] }]); return () => {};`)).toContain("span must be [from, to]");
  });
});
