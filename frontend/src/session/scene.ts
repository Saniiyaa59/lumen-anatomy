import { centerlines } from "../centerlines.ts";
import { getStructure, structures, structuresUnder } from "../registry.ts";
import type { Place, Scene, TintRole, View } from "./format.ts";
import { pulseRoute } from "./pulse.ts";

/** A pulse during one beat. */
export interface BeatPulse {
  from: Place;
  to: Place | null;
  /** True when it runs back toward `from`, as blood does in a vein. */
  reverse: boolean;
}

/** A caption shown during one beat, pinned to a place on a vessel or to a structure. */
export interface BeatNote {
  text: string;
  at: Place | null;
  structure: string | null;
}

/** What is on the model while one beat of a scene plays. */
export interface BeatState {
  /** The camera during this beat. */
  view: View;
  /** Structures at opacity 0. */
  hidden: ReadonlySet<string>;
  /** Structures between 0 and 1, by opacity, ghosting included. */
  seeThrough: ReadonlyMap<string, number>;
  tinted: ReadonlyMap<string, TintRole>;
  labelled: ReadonlySet<string>;
  /** This beat's only. */
  pulses: readonly BeatPulse[];
  /** This beat's only. */
  block: Place | null;
  /** This beat's only. */
  notes: readonly BeatNote[];
  /** The ghosting opacity while ghosting is on, else null. */
  ghost: number | null;
}

/** The structures these ids stand for: each is a structure, or a group standing for everything in it. Unknown ids are left out. */
const covered = (ids: readonly string[]): string[] =>
  ids.flatMap((id) => (getStructure(id) ? [id] : structuresUnder(id).map((structure) => structure.id)));

/** The vessels a pulse runs through, or a blockage greys out, so ghosting leaves them solid. */
function reached(stretches: readonly { pieceId: string }[]): string[] {
  return stretches.flatMap((stretch) => centerlines.structureOf(stretch.pieceId) ?? []);
}

/**
 * What each beat of a scene shows. Tints, fades and labels last until a later
 * beat changes them; a pulse or a blockage runs only during its own beat. In a
 * beat, fades come first, so a beat can bring something back and tint it. While
 * ghosting is on, everything a beat is not acting on (tinting, labelling, noting,
 * pulsing or blocking) is see-through, unless it was given its own opacity.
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
  let ghost: number | null = null;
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
    const notes: BeatNote[] = [];
    const solid = new Set<string>();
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
        case "ghost":
          ghost = action.opacity;
          break;
        case "unghost":
          ghost = null;
          break;
        case "note": {
          const note = { text: action.text, at: action.at ?? null, structure: action.structure ?? null };
          const on = note.structure ?? (note.at ? centerlines.structureOf(note.at.piece) : undefined);
          if (on) solid.add(on);
          notes.push(note);
          break;
        }
        case "pulse":
          pulses.push({ from: action.from, to: action.to, reverse: action.reverse ?? false });
          reached(pulseRoute(centerlines, action.from, action.to).segments).forEach((id) => solid.add(id));
          break;
        case "block":
          block = action.at;
          reached(centerlines.beyond(action.at.piece, action.at.at)).forEach((id) => solid.add(id));
          break;
      }
    }
    tinted.forEach((_, id) => solid.add(id));
    labelled.forEach((id) => solid.add(id));
    const shown = new Map(seeThrough);
    if (ghost !== null) {
      for (const { id } of structures) {
        if (!hidden.has(id) && !solid.has(id) && !seeThrough.has(id)) shown.set(id, ghost);
      }
    }
    return { view, hidden: new Set(hidden), seeThrough: shown, tinted: new Map(tinted), labelled: new Set(labelled), pulses, block, notes, ghost };
  });
}
