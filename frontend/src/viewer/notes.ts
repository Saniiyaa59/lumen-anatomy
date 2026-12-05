import * as THREE from "three";

/** A caption to draw at a point in the scene, in world coordinates. */
export interface PlacedNote {
  text: string;
  point: THREE.Vector3;
}

/**
 * Short captions pinned to points on the model, such as "from upper body" at the
 * end of a vein. Unlike name labels, which line up in columns beside the heart,
 * a note sits right at its point, so it can say where something comes from.
 * Each frame the notes follow the camera; one whose point is off screen or
 * behind the camera is not drawn.
 */
export class NoteLayer {
  private readonly root: HTMLDivElement;
  private readonly container: HTMLElement;
  private readonly camera: THREE.PerspectiveCamera;
  private notes: { point: THREE.Vector3; element: HTMLDivElement }[] = [];

  constructor(container: HTMLElement, camera: THREE.PerspectiveCamera) {
    this.container = container;
    this.camera = camera;
    this.root = document.createElement("div");
    this.root.className = "scene-notes";
    container.appendChild(this.root);
  }

  /** Replace the notes shown. */
  set(notes: readonly PlacedNote[]): void {
    this.root.replaceChildren();
    this.notes = notes.map(({ text, point }) => {
      const element = document.createElement("div");
      element.className = "scene-note";
      element.textContent = text;
      this.root.appendChild(element);
      return { point: point.clone(), element };
    });
    this.update();
  }

  /** Call once per frame, after the camera has moved. */
  update(): void {
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    for (const { point, element } of this.notes) {
      const ndc = point.clone().project(this.camera);
      const shown = Math.abs(ndc.x) <= 1 && Math.abs(ndc.y) <= 1 && ndc.z < 1;
      element.hidden = !shown;
      if (shown) element.style.transform = `translate(${((ndc.x + 1) / 2) * width}px, ${((1 - ndc.y) / 2) * height}px) translate(-50%, calc(-100% - 10px))`;
    }
  }

  dispose(): void {
    this.root.remove();
  }
}
