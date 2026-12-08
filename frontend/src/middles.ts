import middlesJson from "../../assets/regions/heart/middles.json";
import type { Point } from "./centerlines.ts";

/**
 * The middle of each structure: a point that is inside it.
 *
 * The middle of a structure's box is often outside the structure. The left atrium's
 * box takes in its auricle and its veins, and the middle of that box is inside the
 * left ventricle; a coronary artery's is deep in the muscle. So the points are worked
 * out once from the model (backend/app/middles.py, which says how) and written to
 * middles.json beside it. The app and the trial run both read them from here, so an
 * animation's `lumen.center(id)` is the same point in both.
 */

const onFile = (middlesJson as { middles: Record<string, number[]> }).middles;

/** A point on file may be this far outside the box it is checked against: the file is rounded. */
const SLACK = 1e-4;

/**
 * The middle of the structure with this box: the point on file for it, or the middle
 * of the box when there is none. A point on file that is not in the box belongs to
 * another model (a test's made-up box, a model exported since the file was written),
 * and the middle of the box is used then too.
 */
export function middleOf(structureId: string, min: Point, max: Point): Point {
  const point = onFile[structureId];
  if (point && [0, 1, 2].every((axis) => point[axis] >= min[axis] - SLACK && point[axis] <= max[axis] + SLACK)) return [point[0], point[1], point[2]];
  return [(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2];
}
