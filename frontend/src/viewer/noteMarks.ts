import * as THREE from "three";
import { displayName } from "../registry.ts";
import { spreadPoints } from "./labels.ts";

/** How many candidate points are kept per structure, and how many are ray-tested when choosing a visible one. */
const POINTS_PER_STRUCTURE = 8;
const MAX_POINT_TESTS = 3;
/** Seconds between checks of which points the camera can see. Positions still update every frame. */
const VISIBILITY_INTERVAL = 0.15;

/** The same small page as NoteIcon in structureNotes/NoteCard.tsx. */
const ICON =
  '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3h9l4 4v14H6z"/><path d="M9.5 11h6M9.5 15h6"/></svg>';

export interface NoteMarkLayerOptions {
  container: HTMLElement;
  camera: THREE.PerspectiveCamera;
  /** The structure first hit by a ray from the camera toward a world point on `structureId`, or null. */
  structureToward(point: THREE.Vector3, structureId: string): string | null;
  /** Points on a structure's surface, in world space. Empty for a structure the model doesn't draw. */
  surfacePoints(structureId: string): THREE.Vector3[];
  onClick(structureId: string): void;
}

interface Mark {
  candidates: THREE.Vector3[];
  /** The candidate the mark sits on, or null while the structure can't be seen. */
  anchor: THREE.Vector3 | null;
  button: HTMLButtonElement;
}

/**
 * A small page icon floating on each structure the student has written a note
 * on (structureNotes/store.ts); clicking one brings that note up. Not the
 * captions a session pins to the model: those are in notes.ts.
 *
 * A mark is round with one pointed corner, and the point touches a place on
 * its structure that the camera can see. It is not drawn while the structure
 * is hidden or covered.
 */
export class NoteMarkLayer {
  private readonly options: NoteMarkLayerOptions;
  private readonly root: HTMLDivElement;
  private readonly marks = new Map<string, Mark>();
  private sinceVisibilityCheck = Infinity;

  constructor(options: NoteMarkLayerOptions) {
    this.options = options;
    this.root = document.createElement("div");
    this.root.className = "scene-note-marks";
    options.container.appendChild(this.root);
  }

  /** Mark exactly these structures. */
  set(structureIds: Iterable<string>): void {
    const wanted = new Set(structureIds);
    for (const [structureId, mark] of this.marks) {
      if (wanted.has(structureId)) continue;
      mark.button.remove();
      this.marks.delete(structureId);
    }
    for (const structureId of wanted) {
      if (this.marks.has(structureId)) continue;
      const candidates = spreadPoints(this.options.surfacePoints(structureId), POINTS_PER_STRUCTURE);
      if (candidates.length === 0) continue;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "scene-note-mark";
      button.title = `Your note on ${displayName(structureId)}`;
      button.setAttribute("aria-label", button.title);
      button.innerHTML = ICON;
      button.hidden = true;
      button.addEventListener("click", () => this.options.onClick(structureId));
      this.root.appendChild(button);
      this.marks.set(structureId, { candidates, anchor: null, button });
    }
    // Place the new ones on the next frame.
    this.sinceVisibilityCheck = Infinity;
  }

  /** Call once per frame, after the camera has moved. */
  update(deltaSeconds: number): void {
    if (this.marks.size === 0) return;
    this.sinceVisibilityCheck += deltaSeconds;
    if (this.sinceVisibilityCheck >= VISIBILITY_INTERVAL) {
      this.sinceVisibilityCheck = 0;
      this.chooseAnchors();
    }
    const { container, camera } = this.options;
    const width = container.clientWidth;
    const height = container.clientHeight;
    for (const { anchor, button } of this.marks.values()) {
      const ndc = anchor?.clone().project(camera);
      const shown = ndc !== undefined && Math.abs(ndc.x) <= 1 && Math.abs(ndc.y) <= 1 && ndc.z < 1;
      button.hidden = !shown;
      // No shift to centre it: the mark's top-left corner is its point (.scene-note-mark in index.css).
      if (shown) button.style.transform = `translate(${((ndc.x + 1) / 2) * width}px, ${((1 - ndc.y) / 2) * height}px)`;
    }
  }

  dispose(): void {
    this.root.remove();
  }

  /** For each marked structure, find a surface point the camera can see, keeping the current one while it can. */
  private chooseAnchors(): void {
    const { camera, structureToward } = this.options;
    for (const [structureId, mark] of this.marks) {
      const byDistance = [...mark.candidates].sort((a, b) => a.distanceToSquared(camera.position) - b.distanceToSquared(camera.position));
      const order = mark.anchor ? [mark.anchor, ...byDistance.filter((point) => point !== mark.anchor)] : byDistance;
      mark.anchor = order.slice(0, MAX_POINT_TESTS).find((point) => structureToward(point, structureId) === structureId) ?? null;
    }
  }
}
