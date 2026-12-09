import { centerlines, type Stretch } from "../centerlines.ts";
import { COMPARE_COLOR, CORRECT_COLOR, DAMAGE_COLOR, LOST_COLOR, OXYGEN_POOR_GLOW, OXYGEN_RICH_GLOW, PULSE_COLOR, PULSE_POOR_COLOR, PULSE_RICH_COLOR, pulseColorOn, WRONG_COLOR } from "../viewer/colors.ts";
import type { SceneController } from "../viewer/controller.ts";
import type { VisibilityStore } from "../visibility/store.ts";
import { getStructure, structuresUnder } from "../registry.ts";
import { AnimationRun, animationStatus, type AnimationHost } from "./animation.ts";
import type { CodeAnimation, Place, Region, TintRole, View } from "./format.ts";
import { currentBeat, currentPart, currentStep, type PlayerStore } from "./player.ts";
import { pulseRoute, pulseStretches, type PulseRoute } from "./pulse.ts";
import { walkScene, type BeatState } from "./scene.ts";

/** Paint layers the stage owns. */
const LAYERS = { lost: "session:lost", pulse: "session:pulse", answer: "session:answer", miss: "session:miss", damage: "session:damage" } as const;

/** Half the length of the mark drawn at a damage point or a wrong click, in metres. */
const DAMAGE_HALF = 0.0012;
const MISS_HALF = 0.003;

/** A pulse crosses its whole route in about this long, then pauses and starts again. */
const PULSE_SECONDS = 3.2;
const PULSE_PAUSE_SECONDS = 0.7;
/** The lit part of a pulse, as a share of its route, and its shortest length in metres. */
const PULSE_TAIL_SHARE = 0.16;
const PULSE_TAIL_MIN = 0.008;

const asStretch = (region: Region): Stretch => ({ pieceId: region.piece, from: region.from, to: region.to });

/** The structures a part's `hide` list covers: each id is a structure, or a group standing for everything in it. */
const hiddenBy = (ids: readonly string[]): string[] => ids.flatMap((id) => (getStructure(id) ? [id] : structuresUnder(id).map((structure) => structure.id)));

interface RunningPulse {
  route: PulseRoute;
  head: number;
  tail: number;
  pause: number;
  reverse: boolean;
  color: number;
  /** Each pulse paints its own layer, since a layer has one color. */
  layer: string;
}

function startPulse(from: Place, to: Place | null, { reverse = false, color = PULSE_COLOR, index = 0 } = {}): RunningPulse {
  const route = pulseRoute(centerlines, from, to);
  const layer = index === 0 ? LAYERS.pulse : `${LAYERS.pulse}:${index}`;
  return { route, head: 0, tail: Math.max(PULSE_TAIL_MIN, route.length * PULSE_TAIL_SHARE), pause: 0, reverse, color, layer };
}

/** The structures that stretches of vessel belong to: those a pulse runs along, or a blockage can cut off. */
const structuresOn = (stretches: readonly Stretch[]): string[] => [
  ...new Set(stretches.map((stretch) => centerlines.structureOf(stretch.pieceId)).filter((id): id is string => typeof id === "string")),
];

/** A pulse's color: the blood's, when the scene tints the vessel it starts on as carrying it. */
const PULSE_BY_ROLE: Partial<Record<TintRole, number>> = { oxygen_rich: PULSE_RICH_COLOR, oxygen_poor: PULSE_POOR_COLOR };

/** The color of each tint role other than `focus`, which is the highlight. */
const ROLE_COLORS: Record<Exclude<TintRole, "focus">, number> = { compare: COMPARE_COLOR, oxygen_poor: OXYGEN_POOR_GLOW, oxygen_rich: OXYGEN_RICH_GLOW };

const sameView = (a: View | null, b: View) => a !== null && a.side === b.side && a.look_at.join() === b.look_at.join();

/**
 * Shows the current part of a session on the 3D model.
 *
 * It follows the player: when the part changes it moves the camera, hides and
 * highlights what the part asks for and starts any animation; as the student
 * drags the slider or answers a case it repaints the vessels. It also takes the
 * clicks a part needs, so they don't change the selection.
 *
 * Hiding goes through the same store as the structures panel, so the panel's
 * eyes always show what is hidden and the student can bring something back.
 * When the session reaches its summary or is closed, the heart is reset:
 * everything shown, nothing painted, the camera back where it started.
 */
export class Stage {
  private readonly controller: SceneController;
  private readonly player: PlayerStore;
  private readonly visibility: VisibilityStore;
  private readonly unsubscribe: () => void;
  /** The part currently staged, to tell a new part from a change within one. */
  private stagedPart: string | null = null;
  /** Pulses running now: a pulse part's one, or every pulse of the scene's beat. */
  private pulses: RunningPulse[] = [];
  /** What each beat of the scene on screen shows, worked out when the scene opens. */
  private sceneStates: BeatState[] = [];
  /** The beat staged, to tell a new beat from a change within one; and where the camera was sent for it. */
  private stagedBeat: number | null = null;
  private stagedView: View | null = null;
  /** The code animation playing, or the one that failed; null for any other part. */
  private animation: AnimationRun | null = null;
  /** How many times the student has asked for a replay that this animation has answered. */
  private animationReplays = 0;
  private readonly unsubscribeAnimation: () => void;

  constructor(controller: SceneController, player: PlayerStore, visibility: VisibilityStore) {
    this.controller = controller;
    this.player = player;
    this.visibility = visibility;
    this.unsubscribe = player.subscribe(this.sync);
    this.unsubscribeAnimation = animationStatus.subscribe(this.onAnimationStatus);
    controller.onPlaceClick = this.onPlaceClick;
    controller.onFrame = this.onFrame;
    // A session may already be playing when the model finishes loading.
    void controller.ready.then(this.sync, () => undefined);
  }

  dispose(): void {
    this.unsubscribe();
    this.unsubscribeAnimation();
    this.controller.onPlaceClick = null;
    this.controller.onFrame = null;
    this.clearMarks();
  }

  /** Aim the camera again at what the part on screen is showing. Does nothing outside a part. */
  reframe(): void {
    const part = currentPart(this.player.getState());
    const view = part?.kind === "scene" ? (this.stagedView ?? part.view) : part?.view;
    if (view) this.controller.frame(view.look_at, view.side);
  }

  /** Bring the model in line with the player's state. */
  private readonly sync = () => {
    const state = this.player.getState();
    const part = currentPart(state);
    const key = part ? `${state.session!.session_id}/${part.id}` : null;
    if (key !== this.stagedPart) {
      this.stagedPart = key;
      this.clearMarks();
      if (!part) {
        // The summary, or the session was closed: put the heart back as it starts.
        this.visibility.showAll();
        this.controller.resetView();
      } else if (part.kind === "scene") {
        this.sceneStates = walkScene(part);
      } else {
        // Hide first: what is hidden decides which side the structures can be seen from.
        this.visibility.setHidden(hiddenBy(part.hide));
        if (part.kind === "pulse") {
          // The vessels the pulse runs along keep their own colors and the rest fades, as in a
          // demonstration; the pulse is the pale color of their blood, as in a scene.
          const pulse = startPulse(part.from, part.to, { color: pulseColorOn(getStructure(centerlines.structureOf(part.from.piece) ?? "")) });
          this.pulses = [pulse];
          this.controller.setSpotlight(structuresOn(pulse.route.segments));
        } else if (part.kind === "damage_slider") {
          // The vessel the blockage sits on, and every branch it could cut off.
          this.controller.setSpotlight(structuresOn(centerlines.beyond(part.track.piece, part.track.from)));
        } else {
          this.controller.setSpotlight(part.kind === "demonstration" || part.kind === "multiple_choice" ? part.highlight : []);
        }
        this.controller.frame(part.view.look_at, part.view.side);
      }
    }
    const scene = currentBeat(state);
    if (scene && scene.beat !== this.stagedBeat) this.stageBeat(scene.beat);
    const animated = currentStep(state);
    // Not started yet only if the model was still loading; this runs again once it is ready.
    if (animated && !this.animation) this.startAnimation(animated.animation, animated.step);
    else if (animated) this.animation?.setStep(animated.step);
    if (part?.kind === "damage_slider") {
      const at = this.player.damageAt() ?? part.start_at;
      this.controller.paint(centerlines.beyond(part.track.piece, at), LOST_COLOR, LAYERS.lost);
      this.controller.paint([centerlines.stretch(part.track.piece, at - DAMAGE_HALF, at + DAMAGE_HALF)], DAMAGE_COLOR, LAYERS.damage);
    }
    if (part?.kind === "click_case") {
      const outcome = state.outcomes[part.id];
      const shown = outcome?.correct || outcome?.revealed;
      this.controller.paint(shown ? part.answer.regions.map(asStretch) : [], CORRECT_COLOR, LAYERS.answer);
      this.controller.setSpotlight(shown ? part.answer.structures : []);
      // An answer can be whole structures (a chamber) instead of stretches; they turn green too.
      this.controller.setTints(new Map(shown ? part.answer.structures.map((id) => [id, CORRECT_COLOR] as const) : []));
      const miss = !shown && outcome?.lastClick?.piece != null && outcome.lastClick.at != null ? outcome.lastClick : null;
      this.controller.paint(
        miss ? [centerlines.stretch(miss.piece!, miss.at! - MISS_HALF, miss.at! + MISS_HALF)] : [],
        WRONG_COLOR,
        LAYERS.miss,
      );
    }
  };

  /**
   * Put one beat of a scene on the model: what is hidden, see-through, tinted and
   * labelled, the camera (moved only when the beat's view differs from the one
   * shown), and the beat's own pulses and blockage.
   */
  private stageBeat(beat: number): void {
    const shows = this.sceneStates[beat];
    if (!shows) return;
    this.stagedBeat = beat;
    // Hide first: what is hidden decides which side the structures can be seen from.
    this.visibility.setHidden([...shows.hidden]);
    this.controller.setSeeThrough(shows.seeThrough);
    // A tint glows over the whole vessel, paint included, which would wash out the grey of
    // what a blockage cuts off. So the blocked vessel goes untinted for the beat.
    const blocked = shows.block ? centerlines.structureOf(shows.block.piece) : null;
    const tinted = [...shows.tinted].filter(([id]) => id !== blocked);
    this.controller.setHighlighted(tinted.filter(([, role]) => role === "focus").map(([id]) => id));
    this.controller.setTints(new Map(tinted.flatMap(([id, role]) => (role === "focus" ? [] : [[id, ROLE_COLORS[role]] as const]))));
    this.controller.setLabelled(shows.labelled);
    this.controller.setNotes(shows.notes);
    if (!sameView(this.stagedView, shows.view)) {
      this.stagedView = shows.view;
      this.controller.frame(shows.view.look_at, shows.view.side);
    }
    this.clearPulses();
    this.pulses = shows.pulses.map((pulse, index) => {
      const role = shows.tinted.get(centerlines.structureOf(pulse.from.piece) ?? "");
      return startPulse(pulse.from, pulse.to, { reverse: pulse.reverse, color: (role && PULSE_BY_ROLE[role]) ?? PULSE_COLOR, index });
    });
    const block = shows.block;
    this.controller.paint(block ? centerlines.beyond(block.piece, block.at) : [], LOST_COLOR, LAYERS.lost);
    this.controller.paint(block ? [centerlines.stretch(block.piece, block.at - DAMAGE_HALF, block.at + DAMAGE_HALF)] : [], DAMAGE_COLOR, LAYERS.damage);
  }

  /** Compile a code animation and let it set the model up. If the code is wrong, the reason goes to the session column. */
  private startAnimation(part: CodeAnimation, step: number): void {
    this.stopAnimation();
    this.animationReplays = animationStatus.getState().replays;
    const layer = this.controller.addLayer();
    if (!layer) return;
    const { controller } = this;
    const hidden = hiddenBy(part.hide);
    const host: AnimationHost = {
      structureIds: controller.structureIds,
      removeLayer: (group) => controller.removeLayer(group),
      boundsOf: (id) => controller.boundsOf(id),
      setTints: (colors) => controller.setTints(colors),
      setSeeThrough: (opacities) => controller.setSeeThrough(opacities),
      setScales: (scales) => controller.setScales(scales),
      setLabelled: (ids) => controller.setLabelled(ids),
      setNotes: (notes) => controller.setNotes(notes),
      frame: (ids, side) => controller.frame(ids, side),
      setHidden: (ids) => this.visibility.setHidden([...hidden, ...ids]),
    };
    this.animation = new AnimationRun(part.code, host, layer, (message) => animationStatus.setError(message), part.steps.length, step, part.skills ?? []);
  }

  /** Stop the code animation, which puts the model back as its part opened it. */
  private stopAnimation(): void {
    this.animation?.dispose();
    this.animation = null;
  }

  /** The student asked for the animation's code to be run again, after it stopped on an error. */
  private readonly onAnimationStatus = () => {
    const animated = currentStep(this.player.getState());
    if (animated && animationStatus.getState().replays !== this.animationReplays) this.startAnimation(animated.animation, animated.step);
  };

  /** Stop the running pulses and wipe their paint. */
  private clearPulses(): void {
    this.pulses.forEach((pulse) => this.controller.clearPaint(pulse.layer));
    this.pulses = [];
  }

  /** Remove the paint, tint and animation of the part that was showing. */
  private clearMarks(): void {
    this.stopAnimation();
    this.animationReplays = 0;
    animationStatus.reset();
    this.clearPulses();
    this.sceneStates = [];
    this.stagedBeat = null;
    this.stagedView = null;
    Object.values(LAYERS).forEach((layer) => this.controller.clearPaint(layer));
    this.controller.setHighlighted([]);
    this.controller.setSpotlight([]);
    this.controller.setTints(new Map());
    this.controller.setLabelled([]);
    this.controller.setNotes([]);
    this.controller.setSeeThrough(new Map());
  }

  /** Clicks a part needs: an answer to a case, or a new place for the damage point. */
  private readonly onPlaceClick: NonNullable<SceneController["onPlaceClick"]> = (structureId, place) => {
    const part = currentPart(this.player.getState());
    if (part?.kind === "click_case") return this.player.answer(structureId, place);
    if (part?.kind === "damage_slider" && place.vessel?.pieceId === part.track.piece) {
      this.player.setDamage(place.vessel.along);
      return true;
    }
    return false;
  };

  /** Move each pulse along its route and paint it, in its own color. */
  private readonly onFrame = (deltaSeconds: number) => {
    this.animation?.frame(deltaSeconds);
    for (const pulse of this.pulses) {
      if (pulse.route.length === 0) continue;
      if (pulse.pause > 0) {
        pulse.pause -= deltaSeconds;
        if (pulse.pause <= 0) pulse.head = 0;
        continue;
      }
      pulse.head += (pulse.route.length / PULSE_SECONDS) * deltaSeconds;
      this.controller.paint(pulseStretches(pulse.route, pulse.head, pulse.tail, pulse.reverse), pulse.color, pulse.layer);
      if (pulse.head > pulse.route.length + pulse.tail) pulse.pause = PULSE_PAUSE_SECONDS;
    }
  };
}
