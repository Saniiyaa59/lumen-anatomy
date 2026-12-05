import { describe, expect, it } from "vitest";
import sceneFixture from "../../../assets/fixtures/parts/scene_lad_blockage.json";
import sample from "../../../assets/fixtures/sessions/coronary_arteries.json";
import { parseSession, type Scene } from "./format.ts";
import { currentBeat, PlayerStore } from "./player.ts";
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
