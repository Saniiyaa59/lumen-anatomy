import { describe, expect, it } from "vitest";
import sceneFixture from "../../../assets/fixtures/parts/scene_lad_blockage.json";
import sample from "../../../assets/fixtures/sessions/coronary_arteries.json";
import { parseSession, type CodeAnimation, type Scene } from "./format.ts";
import { currentBeat, currentStep, PlayerStore } from "./player.ts";
import { pulseRoute, pulseStretches } from "./pulse.ts";
import { centerlines } from "../centerlines.ts";
import { walkScene } from "./scene.ts";

const fixture = () => structuredClone(sceneFixture) as Scene;

describe("walking a scene", () => {
  it("keeps tints, fades and labels, and runs pulses and blockages for one beat only, as the backend does", () => {
    const [first, second, third] = walkScene(fixture());
    expect([...first.tinted]).toEqual([["left_coronary_artery", "focus"]]);
    expect([...first.labelled]).toEqual(["left_coronary_artery"]);
    expect([...first.hidden]).toEqual(["pulmonary_trunk"]);
    expect([...second.tinted]).toEqual([...first.tinted]);
    expect(second.pulses).toHaveLength(1);
    expect(second.block).toBeNull();
    expect(second.view).toBe(first.view);
    expect(Object.fromEntries(third.tinted)).toEqual({ anterior_interventricular_artery: "focus", circumflex_artery_of_heart: "compare" });
    expect(Object.fromEntries(third.seeThrough)).toEqual({ right_ventricle: 0.4 });
    expect(third.pulses).toEqual([]);
    expect(third.block).toEqual({ piece: "anterior_interventricular_artery.0", at: 0.02 });
    expect(third.view.look_at).toEqual(["anterior_interventricular_artery"]);
  });

  it("fades before anything else in a beat, and a group fades everything in it", () => {
    const scene = fixture();
    scene.hide = ["arteries_of_heart"];
    scene.beats[0].actions.unshift({ do: "fade", structures: ["left_coronary_artery"], opacity: 1 });
    scene.beats[1].actions.push({ do: "fade", structures: ["cardiac_veins"], opacity: 0 });
    const [first, second] = walkScene(scene);
    expect(first.hidden.has("left_coronary_artery")).toBe(false);
    expect(first.hidden.has("anterior_interventricular_artery")).toBe(true);
    expect(second.hidden.has("great_cardiac_vein")).toBe(true);
  });
});

describe("ghosting, notes and reversed pulses", () => {
  it("ghosts everything the beat does not act on, keeps hidden things hidden and a structure's own fade, until unghost", () => {
    const scene = fixture();
    scene.beats[0].actions.push({ do: "ghost", opacity: 0.15 });
    scene.beats[2].actions.push({ do: "unghost" });
    const [first, second, third] = walkScene(scene);
    expect(first.seeThrough.has("left_coronary_artery")).toBe(false);
    expect(first.seeThrough.get("left_ventricle")).toBe(0.15);
    expect(first.seeThrough.has("pulmonary_trunk")).toBe(false);
    // The pulse spreads into both branches, so they stay solid while it runs.
    expect(second.seeThrough.has("anterior_interventricular_artery")).toBe(false);
    expect(second.seeThrough.has("circumflex_artery_of_heart")).toBe(false);
    expect(third.ghost).toBeNull();
    expect(Object.fromEntries(third.seeThrough)).toEqual({ right_ventricle: 0.4 });
  });

  it("shows a note for its own beat only, and keeps what it is on solid", () => {
    const scene = fixture();
    scene.beats[0].actions.push({ do: "ghost", opacity: 0.15 }, { do: "note", text: "left ventricle", structure: "left_ventricle" });
    const [first, second] = walkScene(scene);
    expect(first.notes).toEqual([{ text: "left ventricle", at: null, structure: "left_ventricle" }]);
    expect(first.seeThrough.has("left_ventricle")).toBe(false);
    expect(second.notes).toEqual([]);
    expect(second.seeThrough.get("left_ventricle")).toBe(0.15);
  });

  it("runs a reversed pulse from the far ends back to the start", () => {
    const route = pulseRoute(centerlines, { piece: "coronary_sinus.0", at: 0 }, null);
    const tail = 0.01;
    const early = pulseStretches(route, tail, tail, true);
    const late = pulseStretches(route, route.length, tail, true);
    // Early on, only stretches far from the start are lit; at the end, the start itself.
    const reach = (lit: typeof early) => Math.min(...lit.map((stretch) => route.segments.find((s) => s.pieceId === stretch.pieceId)!.startsAt + stretch.from - route.segments.find((s) => s.pieceId === stretch.pieceId)!.from));
    expect(reach(early)).toBeGreaterThan(route.length - 2 * tail);
    expect(late.some((stretch) => stretch.pieceId === "coronary_sinus.0" && stretch.from === 0)).toBe(true);
  });
});

describe("playing a scene", () => {
  const session = parseSession(sample);
  const sceneIndex = session.parts.findIndex((part) => part.kind === "scene");
  const opened = () => {
    const player = new PlayerStore(() => 0);
    player.start(session);
    player.goTo(sceneIndex);
    return player;
  };

  it("opens on the first beat, playing", () => {
    expect(currentBeat(opened().getState())).toMatchObject({ beat: 0, paused: false });
  });

  it("steps through the beats and stays inside the scene", () => {
    const player = opened();
    player.setBeat(1);
    expect(currentBeat(player.getState())?.beat).toBe(1);
    player.setBeat(99);
    expect(currentBeat(player.getState())?.beat).toBe(2);
    player.setBeat(-3);
    expect(currentBeat(player.getState())?.beat).toBe(0);
  });

  it("pauses, and replays from the start", () => {
    const player = opened();
    player.setBeat(2);
    player.setPaused(true);
    expect(currentBeat(player.getState())).toMatchObject({ beat: 2, paused: true });
    player.replay();
    expect(currentBeat(player.getState())).toMatchObject({ beat: 0, paused: false });
  });

  it("walks a code animation's steps the same way", () => {
    const player = new PlayerStore(() => 0);
    player.start(session);
    const index = session.parts.findIndex((part) => part.kind === "code_animation");
    const steps = (session.parts[index] as CodeAnimation).steps.length;
    player.goTo(index);
    expect(currentBeat(player.getState())).toBeNull();
    expect(currentStep(player.getState())).toMatchObject({ step: 0, paused: false });
    player.setBeat(99);
    player.setPaused(true);
    expect(currentStep(player.getState())).toMatchObject({ step: steps - 1, paused: true });
    // Its place is its own: the scene before it is still on its first beat.
    player.goTo(sceneIndex);
    expect(currentStep(player.getState())).toBeNull();
    expect(currentBeat(player.getState())).toMatchObject({ beat: 0, paused: false });
    player.goTo(index);
    expect(currentStep(player.getState())).toMatchObject({ step: steps - 1, paused: true });
    player.replay();
    expect(currentStep(player.getState())).toMatchObject({ step: 0, paused: false });
  });

  it("remembers each scene's beat when the student leaves and comes back", () => {
    const player = opened();
    player.setBeat(2);
    player.next();
    expect(currentBeat(player.getState())).toBeNull();
    player.back();
    expect(currentBeat(player.getState())?.beat).toBe(2);
  });

  it("ignores beat controls on a part that is not a scene", () => {
    const player = opened();
    player.goTo(0);
    const before = player.getState();
    player.setBeat(1);
    player.setPaused(true);
    player.replay();
    expect(player.getState()).toBe(before);
  });
});
