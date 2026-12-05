import { getStructure, structuresUnder } from "../registry.ts";
import type { Place, Scene, TintRole, View } from "./format.ts";

/** A pulse during one beat. */
export interface BeatPulse {
  from: Place;
  to: Place | null;
}

/** What is on the model while one beat of a scene plays. */
export interface BeatState {
  /** The camera during this beat. */
  view: View;
  /** Structures at opacity 0. */
  hidden: ReadonlySet<string>;
  /** Structures between 0 and 1, by opacity. */
  seeThrough: ReadonlyMap<string, number>;
  tinted: ReadonlyMap<string, TintRole>;
  labelled: ReadonlySet<string>;
  /** This beat's only. */
  pulses: readonly BeatPulse[];
  /** This beat's only. */
  block: Place | null;
}

/** The structures these ids stand for: each is a structure, or a group standing for everything in it. Unknown ids are left out. */
const covered = (ids: readonly string[]): string[] =>
  ids.flatMap((id) => (getStructure(id) ? [id] : structuresUnder(id).map((structure) => structure.id)));

/**
 * What each beat of a scene shows. Tints, fades and labels last until a later
 * beat changes them; a pulse or a blockage runs only during its own beat. In a
 * beat, fades come first, so a beat can bring something back and tint it.
 *
 * The same walk as backend/app/scene.py, which also checks that nothing hidden
 * is acted on; keep the two in step.
 */
export function walkScene(scene: Scene): BeatState[] {
  let view = scene.view;
  const hidden = new Set(covered(scene.hide));
  const seeThrough = new Map<string, number>();
  const tinted = new Map<string, TintRole>();
  const labelled = new Set<string>();
  return scene.beats.map((beat) => {
    if (beat.view !== null) view = beat.view;
    for (const action of beat.actions) {
      if (action.do !== "fade") continue;
      for (const id of covered(action.structures)) {
        seeThrough.delete(id);
        if (action.opacity === 0) hidden.add(id);
        else {
          hidden.delete(id);
          if (action.opacity < 1) seeThrough.set(id, action.opacity);
        }
      }
    }
    const pulses: BeatPulse[] = [];
    let block: Place | null = null;
    for (const action of beat.actions) {
      switch (action.do) {
        case "tint":
          action.structures.forEach((id) => tinted.set(id, action.role));
          break;
        case "untint":
          action.structures.forEach((id) => tinted.delete(id));
          break;
        case "label":
          action.structures.forEach((id) => labelled.add(id));
          break;
        case "unlabel":
          action.structures.forEach((id) => labelled.delete(id));
          break;
        case "pulse":
          pulses.push({ from: action.from, to: action.to });
          break;
        case "block":
          block = action.at;
          break;
      }
    }
    return { view, hidden: new Set(hidden), seeThrough: new Map(seeThrough), tinted: new Map(tinted), labelled: new Set(labelled), pulses, block };
  });
}
