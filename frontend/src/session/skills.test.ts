import * as THREE from "three";
import { describe, expect, it } from "vitest";
import sample from "../../../assets/fixtures/sessions/coronary_arteries.json";
import type { Point } from "../centerlines.ts";
import { structures } from "../registry.ts";
import { AnimationRun, type AnimationHost } from "./animation.ts";
import { checkPart, MAX_CODE_CHARS } from "./format.ts";
import type { SkillSource } from "./skills.ts";
import { tryAnimation, type TrialInput } from "./trial.ts";

/*
 * `skills`: the functions an animation's code is given next to `lumen`, which the
 * agent wrote for earlier animations and saved (backend/app/skills.py). The part
 * carries their code. Here they are run as the browser and the trial run them.
 */

const BEAT: SkillSource = {
  name: "beatChambers",
  code: `function (chambers, options = {}) {
    const amount = options.amount ?? 0.1;
    return { update(t) { lumen.scale(chambers, 1 - amount * t); } };
  }`,
};

/** A viewer that only remembers the sizes and labels it was last told. */
function run(code: string, skills: SkillSource[], steps = 1) {
  const structureIds = structures.map((structure) => structure.id);
  const seen = { scales: new Map<string, number>(), labelled: [] as string[] };
  const host: AnimationHost = {
    structureIds,
    removeLayer: () => undefined,
    boundsOf: (id) => (structureIds.includes(id) ? { min: [-0.01, 1.19, -0.01], max: [0.01, 1.21, 0.01], center: [0, 1.2, 0] } : null),
    setTints: () => undefined,
    setSeeThrough: () => undefined,
    setScales: (scales) => void (seen.scales = new Map(scales)),
    setLabelled: (ids) => void (seen.labelled = [...ids]),
    setNotes: () => undefined,
    frame: () => undefined,
    setHidden: () => undefined,
  };
  const errors: string[] = [];
  const animation = new AnimationRun(code, host, new THREE.Group(), (message) => errors.push(message), steps, 0, skills);
  return { animation, seen, errors };
}

describe("the skills an animation's code is given", () => {
  it("runs a skill on the inputs the code hands it, with lumen to draw with", () => {
    const { animation, seen, errors } = run(`const beat = skills.beatChambers(["left_ventricle"], { amount: 0.2 }); return (t, dt) => beat.update(t, dt);`, [BEAT]);
    animation.frame(0.5);
    expect(errors).toEqual([]);
    expect(Object.fromEntries(seen.scales)).toEqual({ left_ventricle: 0.9 });
  });

  it("lets one skill call another, whichever comes first, and gives each THREE", () => {
    const twice: SkillSource = { name: "twice", code: `(ids) => { skills.labelAll(ids); return new THREE.Vector3(1, 2, 3).length() > 3; }` };
    const labelAll: SkillSource = { name: "labelAll", code: `function (ids) { lumen.label(ids); }` };
    const { seen, errors } = run(`if (!skills.twice(["right_atrium", "left_atrium"])) throw new Error("no THREE"); return () => {};`, [twice, labelAll]);
    expect(errors).toEqual([]);
    expect(seen.labelled).toEqual(["right_atrium", "left_atrium"]);
  });

  it("gives code that calls no skill an empty set, and says so when it calls one it was not given", () => {
    expect(run(`if (Object.keys(skills).length) throw new Error("not empty"); return () => {};`, []).errors).toEqual([]);
    expect(run(`skills.flowThrough(["right_atrium"]); return () => {};`, [BEAT]).errors[0]).toMatch(/skills\.flowThrough is not a function/);
  });

  it("names the skill in an error thrown inside it, at once or on a later frame", () => {
    const atOnce = run(`skills.beatChambers(["left_ventricle"]); skills.labelIt("spleen"); return () => {};`, [BEAT, { name: "labelIt", code: `(id) => lumen.label(id)` }]);
    expect(atOnce.errors).toEqual([`skills.labelIt: lumen.label: "spleen" is not a structure or a group on this model`]);

    const later = run(`const beat = skills.beatChambers(["spleen"]); return (t, dt) => beat.update(t, dt);`, [BEAT]);
    expect(later.errors).toEqual([]);
    later.animation.frame(0.1);
    expect(later.errors).toEqual([`skills.beatChambers: lumen.scale: "spleen" is not a structure or a group on this model`]);
  });

  it("names both when a skill fails inside another, the one that threw last", () => {
    const outer: SkillSource = { name: "outer", code: `(id) => skills.inner(id)` };
    const inner: SkillSource = { name: "inner", code: `(id) => { throw new Error("no " + id); }` };
    expect(run(`skills.outer("x"); return () => {};`, [outer, inner]).errors).toEqual(["skills.outer: skills.inner: no x"]);
  });

  it("refuses a skill that is not a function, has a name that is not one, or reaches for the page", () => {
    expect(run(`return () => {};`, [{ name: "notOne", code: `42` }]).errors).toEqual(["skills.notOne: the code must be one function expression"]);
    expect(run(`return () => {};`, [{ name: "bad name", code: `() => {}` }]).errors).toEqual([`skills: "bad name" is not a name a skill can have`]);
    expect(run(`return () => {};`, [{ name: "broken", code: `function ( {` }]).errors[0]).toMatch(/^skills\.broken: /);
    // The names hidden from an animation's code are hidden from a skill's too.
    const reaches = run(`skills.reach(); return () => {};`, [{ name: "reach", code: `() => { if (typeof window !== "undefined" || typeof fetch !== "undefined") throw new Error("sees the page"); }` }]);
    expect(reaches.errors).toEqual([]);
  });
});

describe("skills in the trial run and in the format", () => {
  const bounds: TrialInput["bounds"] = Object.fromEntries(
    structures.map((structure, index) => {
      const center: Point = [0.001 * index, 1.2 + 0.001 * index, 0];
      return [structure.id, { min: [center[0] - 0.01, center[1] - 0.01, -0.01] as Point, max: [center[0] + 0.01, center[1] + 0.01, 0.01] as Point }];
    }),
  );
  const CODE = `
    const beat = skills.beatChambers(WHO);
    return { enter(step) { lumen.label(step ? "right_atrium" : "left_atrium"); }, update(t, dt) { beat.update(t, dt); } };
  `;

  it("tries code out with the skills it carries, and reports a failure with the skill's name", () => {
    const input = { steps: 2, seconds: [3, 3], bounds, skills: [BEAT] };
    expect(tryAnimation({ ...input, code: CODE.replace("WHO", `["left_ventricle"]`) })).toEqual([]);
    const [problem, ...more] = tryAnimation({ ...input, code: CODE.replace("WHO", `["spleen"]`) });
    expect(problem).toMatch(/^The code failed 0\.0 s into step 1: skills\.beatChambers: lumen\.scale: "spleen" is not a structure/);
    expect(more).toEqual([]);
    // Without its skills the same code cannot run.
    expect(tryAnimation({ ...input, skills: undefined, code: CODE.replace("WHO", `["left_ventricle"]`) })[0]).toMatch(/setting up or entering step 1: .*beatChambers/);
  });

  it("lets a code animation carry skills, or none, and checks each one's name and length", () => {
    const withSkills = (skills: unknown) => checkPart({ ...structuredClone(sample.parts.find((part) => part.kind === "code_animation")), skills });
    expect(withSkills(undefined)).toEqual([]);
    expect(withSkills([])).toEqual([]);
    expect(withSkills([BEAT])).toEqual([]);
    expect(withSkills([{ name: "two words", code: BEAT.code }]).join(" ")).toMatch(/skills\[0\]\.name: is not a name a skill can have/);
    expect(withSkills([{ name: "long", code: "x".repeat(MAX_CODE_CHARS + 1) }]).join(" ")).toMatch(/skills\[0\]\.code: is \d+ characters long/);
    expect(withSkills("beatChambers").join(" ")).toMatch(/skills/);
  });
});
