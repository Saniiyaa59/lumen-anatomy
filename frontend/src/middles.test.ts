import { expect, test } from "vitest";
import middlesJson from "../../assets/regions/heart/middles.json";
import type { Point } from "./centerlines.ts";
import { middleOf } from "./middles.ts";
import { structures } from "./registry.ts";
import { runTrial } from "./session/trial.ts";

const onFile = middlesJson.middles as Record<string, number[]>;
const around = (point: number[], by: number): { min: Point; max: Point } => ({
  min: [point[0] - by, point[1] - by, point[2] - by],
  max: [point[0] + by, point[1] + by, point[2] + by],
});

test("every structure has a middle on file", () => {
  expect(Object.keys(onFile).sort()).toEqual(structures.map((structure) => structure.id).sort());
});

test("a structure's middle is the point on file, not the middle of its box", () => {
  // A box that holds the point on file, with its own middle somewhere else.
  const point = onFile.left_atrium;
  const min: Point = [point[0] - 0.01, point[1] - 0.04, point[2] - 0.01];
  const max: Point = [point[0] + 0.03, point[1] + 0.01, point[2] + 0.02];
  expect(middleOf("left_atrium", min, max)).toEqual(point);
});

test("the middle of the box is used when the point on file is not in the box, or there is none", () => {
  expect(middleOf("left_atrium", [0, 0, 0], [0.02, 0.04, 0.06])).toEqual([0.01, 0.02, 0.03]);
  expect(middleOf("no_such_structure", [0, 0, 0], [0.02, 0.04, 0.06])).toEqual([0.01, 0.02, 0.03]);
});

test("the trial gives an animation the same middle as the app", () => {
  const box = around(onFile.left_atrium, 0.04);
  box.max = [box.max[0] + 0.02, box.max[1], box.max[2]];
  const code = `const dots = lumen.dots(1); const c = lumen.center("left_atrium"); const b = lumen.bounds("left_atrium").center;
    return () => { dots.place(0, c); if (c[0] !== b[0] || c[1] !== b[1] || c[2] !== b[2]) throw new Error("center and bounds disagree"); };`;
  const result = runTrial({ code, steps: 1, seconds: [1], bounds: { left_atrium: box }, trace: true });
  expect(result.problems).toEqual([]);
  const track = result.trace![0].dots[0].tracks[0].find((place) => place !== null)!;
  onFile.left_atrium.forEach((n, axis) => expect(track[axis]).toBeCloseTo(n, 4));
});
