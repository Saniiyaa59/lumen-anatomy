import { describe, expect, it } from "vitest";
import type { Point } from "../centerlines.ts";
import { structures } from "../registry.ts";
import { runTrial, tryAnimation, type TrialInput } from "./trial.ts";

/*
 * The trial run the backend gives an animation's code before a student sees it. Here
 * it is called directly, with every structure a 2 cm box in a row; the backend's own
 * tests (backend/tests/test_trial.py) run it in Node with the real model's boxes.
 */
const bounds: TrialInput["bounds"] = Object.fromEntries(
  structures.map((structure, index) => {
    const center: Point = [0.001 * index, 1.2 + 0.001 * index, 0];
    return [structure.id, { min: [center[0] - 0.01, center[1] - 0.01, -0.01] as Point, max: [center[0] + 0.01, center[1] + 0.01, 0.01] as Point }];
  }),
);

const tried = (code: string, steps = 3) => tryAnimation({ code, steps, seconds: Array.from({ length: steps }, () => 3), bounds });

const SOUND = `
  lumen.opacity(lumen.structures, 0.2);
  const dots = lumen.dots(4);
  const NAMES = ["right_atrium", "right_ventricle", "pulmonary_trunk"];
  return {
    enter(step) { lumen.label(NAMES[step]); lumen.camera(NAMES[step]); },
    update(t) { const c = lumen.center(NAMES[lumen.step]); dots.place(0, [c[0], c[1] + 0.001 * Math.sin(t), c[2]]); },
  };
`;

describe("trying an animation out", () => {
  it("finds nothing wrong with code that shows each step and can go back", () => {
    expect(tried(SOUND)).toEqual([]);
  });

  it("gives a structure the middle and size of its box", () => {
    const code = `
      const box = lumen.bounds("right_atrium");
      const middle = lumen.center("right_atrium");
      if (Math.abs(box.size[0] - 0.02) > 1e-9 || Math.abs(middle[1] - (box.min[1] + box.max[1]) / 2) > 1e-9) throw new Error("the box is wrong");
      return { enter(step) { lumen.label(step ? "right_atrium" : "left_atrium"); } };
    `;
    expect(tried(code, 2)).toEqual([]);
  });

  it.each([
    ["code that does not parse", "const = ;", /^The code failed while setting up or entering step 1: /],
    ["a structure that is not on the model", `lumen.tint("spleen", 0xff0000); return () => {};`, /setting up or entering step 1: lumen\.tint: "spleen" is not a structure or a group/],
    ["a step that can't be entered", SOUND.replace("lumen.camera(NAMES[step]);", `if (step === 2) lumen.note("x".repeat(40), "right_atrium");`), /^The code failed on entering step 3: lumen\.note/],
    ["fewer steps in the code than in the part", SOUND.replace(`, "pulmonary_trunk"]`, "]"), /^The code failed on entering step 3: lumen\.label/],
    ["a frame that throws part of the way through a step", SOUND.replace("const c =", `if (lumen.step === 1 && lumen.stepTime > 1) throw new Error("ran out of road"); const c =`), /^The code failed 1\.0 s into step 2: ran out of road$/],
  ])("says where it failed: %s", (_name, code, message) => {
    const problems = tried(code);
    expect(problems).toHaveLength(1);
    expect(problems[0]).toMatch(message);
  });

  it("says when a step fails only on being shown again, as when the student goes back", () => {
    const code = `
      const used = new Set();
      return { enter(step) { lumen.label(step ? "right_atrium" : "left_atrium"); if (used.has(step)) throw new Error("already used up"); used.add(step); } };
    `;
    expect(tried(code, 2)).toEqual(["The code failed when step 1 was shown again after a later step: already used up"]);
  });

  it("says when every step looks the same", () => {
    const [problem, ...more] = tried(`lumen.opacity(lumen.structures, 0.2); lumen.label("right_atrium"); return (t, dt) => {};`);
    expect(problem).toMatch(/^Every step looks the same/);
    expect(more).toEqual([]);
    // One step can't differ from another, and blood on some steps only is a difference.
    expect(tried(`lumen.label("right_atrium"); return (t, dt) => {};`, 1)).toEqual([]);
    expect(tried(`const d = lumen.dots(1); return () => { if (lumen.step === 1) d.place(0, lumen.center("right_atrium")); };`)).toEqual([]);
  });

  it("says when dots are drawn far from the model, as when a length is given in millimetres", () => {
    const [problem, ...more] = tried(SOUND.replace("[c[0], c[1] + 0.001 * Math.sin(t), c[2]]", "[c[0] * 1000, c[1] * 1000, 0]"));
    expect(problem).toMatch(/^Some dots are drawn far from the model \(step 1, 2, 3\): in step 1, 1 of the 1 drawn, one of them at \[/);
    expect(problem).toMatch(/everything is in metres in the model's frame\.$/);
    expect(more).toEqual([]);
  });

  it("reports what each step shows: what is labelled, tinted, framed or has a note, and whether dots are drawn", () => {
    const { problems, steps } = runTrial({ code: SOUND, steps: 3, seconds: [3, 3, 3], bounds });
    expect(problems).toEqual([]);
    expect(steps.map((step) => step.dots)).toEqual([true, true, true]);
    expect(steps[0]).toMatchObject({ labelled: ["right_atrium"], framed: ["right_atrium"], tinted: [], noted: [] });
    expect(steps[2].framed).toEqual(["pulmonary_trunk"]);
    const tinted = runTrial({
      code: `return { enter(step) { lumen.tint("left_ventricle", step === 1 ? lumen.colors.highlight : null); lumen.note("here", step === 0 ? "aortic_arch" : null); } };`,
      steps: 2,
      seconds: [3, 3],
      bounds,
    });
    expect(tinted.steps.map((step) => [step.tinted, step.noted])).toEqual([[[], ["aortic_arch"]], [["left_ventricle"], []]]);
    expect(tinted.steps.map((step) => step.dots)).toEqual([false, false]);
    // Code that fails reports no steps.
    expect(runTrial({ code: "return () => { throw new Error('boom'); };", steps: 2, seconds: [3, 3], bounds }).steps).toEqual([]);
  });
});
