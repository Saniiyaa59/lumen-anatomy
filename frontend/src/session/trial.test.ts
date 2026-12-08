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

  it("writes down nothing more unless a trace is asked for", () => {
    const plain = runTrial({ code: SOUND, steps: 3, seconds: [3, 3, 3], bounds });
    expect(plain.trace).toBeUndefined();
    expect(plain.colors).toBeUndefined();
  });

  it("traces what each step did: colours, what is see-through, what beats, where the dots went, and what else was drawn", () => {
    const code = `
      lumen.opacity(lumen.structures, 0.2);
      lumen.opacity("aortic_arch", 0);
      const blood = lumen.dots(48, { color: lumen.colors.oxygenPoor, size: 0.002 });
      const still = lumen.dots(2);
      const tube = new THREE.Mesh(new THREE.BoxGeometry(0.01, 0.02, 0.03), new THREE.MeshBasicMaterial({ color: 0x808080 }));
      tube.position.set(0.5, 1, 0);
      lumen.group.add(tube);
      const unseen = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshBasicMaterial());
      unseen.visible = false;
      lumen.group.add(unseen);
      return {
        enter(step) {
          tube.visible = step === 1;
          lumen.tint("right_atrium", step === 0 ? lumen.colors.oxygenPoor : null);
          lumen.label("right_ventricle");
          lumen.note("valve", [0, 1.2, 0]);
          lumen.camera(["right_atrium", "right_ventricle"], step === 0 ? "anterior" : null);
        },
        update(t) {
          if (lumen.step === 1) return;
          lumen.scale("right_ventricle", 1 - 0.1 * Math.abs(Math.sin(Math.PI * lumen.stepTime)));
          // Each dot moves one metre a second along x, and starts again after two.
          for (let i = 0; i < blood.count; i++) blood.place(i, [(lumen.stepTime + i / blood.count) % 2, 1.2, 0]);
        },
      };`;
    const { problems, trace, colors, steps } = runTrial({ code, steps: 2, seconds: [3, 3], bounds, trace: true });
    // The dots are far from the row of boxes, which the trial says, and the trace is written all the same.
    expect(problems).toHaveLength(1);
    expect(steps).toHaveLength(2);
    expect(colors).toMatchObject({ oxygenPoor: "#6f8cff", oxygenRich: "#ff5a64" });
    const [first, second] = trace!;

    expect(first.played).toBe(3);
    expect(first.tints).toEqual({ right_atrium: "#6f8cff" });
    expect(first.seeThrough.right_atrium).toBe(0.2);
    expect(first.seeThrough.aortic_arch).toBeUndefined();
    expect(first.hidden).toEqual(["aortic_arch"]);
    expect(first.labelled).toEqual(["right_ventricle"]);
    expect(first.notes).toEqual([{ text: "valve", point: [0, 1.2, 0] }]);
    expect([first.framed, first.side]).toEqual([["right_atrium", "right_ventricle"], "anterior"]);
    // One squeeze a second for three seconds: the size turns round at each end of it.
    expect(first.scales.right_ventricle.min).toBeCloseTo(0.9, 2);
    expect(first.scales.right_ventricle.max).toBeCloseTo(1, 2);
    expect(first.scales.right_ventricle.turns).toBeGreaterThanOrEqual(4);
    expect(first.drawings).toEqual([]);

    // Only the dots that were drawn are traced: the two that were never placed are left out.
    expect(first.dots).toHaveLength(1);
    const [blood] = first.dots;
    expect([blood.count, blood.drawn, blood.color, blood.radius]).toEqual([48, 48, "#6f8cff", 0.002]);
    expect(blood.times.length).toBeGreaterThanOrEqual(28);
    expect(blood.times[1] - blood.times[0]).toBeCloseTo(0.1, 2);
    expect(blood.tracks).toHaveLength(12);
    expect(blood.tracks.every((track) => track.length === blood.times.length)).toBe(true);
    expect(blood.trackColors).toEqual(Array(12).fill("#6f8cff"));
    // Four dots are followed from the first look, and four more from each of the next two.
    expect(blood.tracks.map((followed) => followed.findIndex((point) => point !== null))).toEqual([0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2]);
    // A dot is 0.1 m further along x a tenth of a second later, until it starts again.
    const track = blood.tracks[0] as Point[];
    expect(track[1][0] - track[0][0]).toBeCloseTo(0.1, 2);
    expect(track.every((point) => point[1] === 1.2)).toBe(true);

    // The second step: nothing tinted, the viewer chooses the side, the tube shows, and no dot is drawn.
    expect(second.tints).toEqual({});
    expect(second.side).toBeNull();
    expect(second.scales).toEqual({});
    expect(second.dots).toEqual([]);
    expect(second.drawings).toEqual([{ kind: "Mesh (BoxGeometry)", center: [0.5, 1, 0], size: [0.01, 0.02, 0.03], color: "#808080", opacity: 1 }]);
  });

  it("follows the dots that are drawn, each with its own colour, when a set shows only some of its dots", () => {
    // Only every fourth dot is drawn, and never the first of each four: following every so-manieth dot would find none.
    // The lower half of those drawn is red and the upper half blue.
    const code = `
      const blood = lumen.dots(48, { size: 0.001 });
      return () => {
        for (let i = 0; i < blood.count; i++) {
          if (i % 4 !== 1) { blood.hide(i); continue; }
          blood.place(i, [0, 1.2 + i / 1000, 0]);
          blood.color(i, i < 24 ? lumen.colors.oxygenRich : lumen.colors.oxygenPoor);
        }
      };`;
    const { trace } = runTrial({ code, steps: 1, seconds: [1], bounds, trace: true });
    const [blood] = trace![0].dots;
    expect([blood.count, blood.drawn, blood.radius]).toEqual([48, 12, 0.001]);
    expect(blood.tracks).toHaveLength(12);
    expect(blood.tracks.every((followed) => followed.some((point) => point !== null))).toBe(true);
    expect(blood.trackColors.filter((color) => color === "#ff5a64")).toHaveLength(6);
    expect(blood.trackColors.filter((color) => color === "#6f8cff")).toHaveLength(6);
  });
});
