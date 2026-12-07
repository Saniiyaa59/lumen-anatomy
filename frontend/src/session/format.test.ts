import { describe, expect, it } from "vitest";
import sample from "../../../assets/fixtures/sessions/coronary_arteries.json";
import { centerlines } from "../centerlines.ts";
import sceneFixture from "../../../assets/fixtures/parts/scene_lad_blockage.json";
import { askOptions, atlasTitle, checkPart, checkSession, MAX_CODE_CHARS, MAX_STEPS, MIN_STEPS, parseSession, PART_KINDS } from "./format.ts";

/** A copy of the sample with one change made to it. */
function broken(change: (session: any) => void): unknown {
  const copy = structuredClone(sample);
  change(copy);
  return copy;
}

const problemsWith = (change: (session: any) => void) => checkSession(broken(change));

describe("the sample session", () => {
  it("fits the format", () => {
    expect(checkSession(sample)).toEqual([]);
    expect(parseSession(sample).parts).toHaveLength(7);
  });

  it("has one part of every kind, so the player can be built against it", () => {
    expect(sample.parts.map((part) => part.kind).sort()).toEqual([...PART_KINDS].sort());
  });

  describe("a code animation", () => {
    const changed = (change: (part: any) => void) => {
      const part = structuredClone(sample.parts.find((part) => part.kind === "code_animation")) as any;
      change(part);
      return checkPart(part);
    };

    it("needs its code, no longer than the most allowed", () => {
      expect(changed(() => undefined)).toEqual([]);
      expect(changed((part) => delete part.code)).toEqual([expect.stringContaining("part.code")]);
      expect(changed((part) => (part.code = ""))).toEqual([expect.stringContaining("part.code")]);
      expect(changed((part) => (part.code = "x".repeat(MAX_CODE_CHARS + 1)))).toEqual([expect.stringContaining("the most allowed is")]);
      expect(changed((part) => (part.view.look_at = ["spleen"]))).toEqual([expect.stringContaining('"spleen" is not a structure')]);
    });

    it("needs two to twelve steps, and may open with nothing to read", () => {
      expect(changed((part) => (part.statements = []))).toEqual([]);
      expect(changed((part) => delete part.steps)).toEqual([expect.stringContaining("part.steps")]);
      expect(changed((part) => (part.steps = part.steps.slice(0, 1)))).toEqual([`part.steps: must have ${MIN_STEPS} to ${MAX_STEPS} steps`]);
      expect(changed((part) => (part.steps = Array.from({ length: MAX_STEPS + 1 }, () => part.steps[0])))).toEqual([
        `part.steps: must have ${MIN_STEPS} to ${MAX_STEPS} steps`,
      ]);
      expect(changed((part) => (part.steps = Array.from({ length: MAX_STEPS }, () => part.steps[0])))).toEqual([]);
    });

    it("needs each step to have a short title, something to read with a source, and a time to play", () => {
      expect(changed((part) => (part.steps[1].title = ""))).toEqual([expect.stringContaining("part.steps[1].title")]);
      expect(changed((part) => (part.steps[1].title = "x".repeat(61)))).toEqual(["part.steps[1].title: is 61 characters long; the most allowed is 60"]);
      expect(changed((part) => (part.steps[2].statements = []))).toEqual(["part.steps[2].statements: must have 1 to 4 statements"]);
      expect(changed((part) => (part.steps[2].statements = Array.from({ length: 5 }, () => part.steps[2].statements[0])))).toEqual([
        "part.steps[2].statements: must have 1 to 4 statements",
      ]);
      expect(changed((part) => (part.steps[0].statements[0].source = { type: "guess" }))).toEqual([expect.stringContaining("part.steps[0].statements[0].source")]);
      expect(changed((part) => (part.steps[3].seconds = 1))).toEqual(["part.steps[3].seconds: must be 2 to 30"]);
      expect(changed((part) => (part.steps[3].seconds = 31))).toEqual(["part.steps[3].seconds: must be 2 to 30"]);
      expect(changed((part) => delete part.steps[3].seconds)).toEqual([expect.stringContaining("part.steps[3].seconds")]);
    });
  });

  it("puts the case's answer exactly before the first septal branch", () => {
    const answer = sample.parts.find((part) => part.kind === "click_case")!.answer!.regions[0];
    const firstSeptal = Math.min(
      ...centerlines
        .pieces("septal_branches_of_anterior_interventricular_artery")
        .filter((piece) => piece.attach?.piece === answer.piece)
        .map((piece) => piece.attach!.at),
    );
    expect(answer.to).toBeCloseTo(firstSeptal, 3);
  });
});

describe("checkSession", () => {
  it("rejects something that is not a session at all", () => {
    expect(checkSession("hello")).toEqual(["session: must be an object"]);
  });

  it("rejects another format version", () => {
    expect(problemsWith((s) => (s.format = "lumen.session/9"))).toEqual(['session.format: must be "lumen.session/0.1"']);
  });

  it("rejects a session for a region the viewer has not loaded", () => {
    expect(problemsWith((s) => (s.region = "arm"))[0]).toContain('must be "heart"');
  });

  it("names a structure that does not exist", () => {
    expect(problemsWith((s) => s.parts[0].highlight.push("spleen"))).toEqual([
      'session.parts[0].highlight[2]: "spleen" is not a structure in this region',
    ]);
  });

  it("lets a part hide a whole group, but not something that is neither a structure nor a group", () => {
    expect(problemsWith((s) => (s.parts[0].hide = ["cardiac_veins", "left_atrium"]))).toEqual([]);
    expect(problemsWith((s) => (s.parts[0].hide = ["spleen"]))).toEqual([
      'session.parts[0].hide[0]: "spleen" is not a structure or a group in this region',
    ]);
  });

  it("names a centre-line piece that does not exist", () => {
    expect(problemsWith((s) => (s.parts[1].from.piece = "left_coronary_artery.7"))).toEqual([
      'session.parts[1].from.piece: "left_coronary_artery.7" is not a centre-line piece in this region',
    ]);
  });

  it("rejects a stretch that runs past the end of its piece", () => {
    const problems = problemsWith((s) => (s.parts[5].answer.regions[0].to = 0.5));
    expect(problems).toHaveLength(1);
    expect(problems[0]).toContain("session.parts[5].answer.regions[0]: from 0 to 0.5 is not a stretch of the piece");
  });

  it("rejects a stretch written backwards", () => {
    expect(problemsWith((s) => Object.assign(s.parts[5].answer.regions[0], { from: 0.04, to: 0.01 }))[0]).toContain("is not a stretch of the piece");
  });

  it("rejects a pulse that would have to run back toward the trunk", () => {
    const problems = problemsWith((s) => {
      s.parts[1].from = { piece: "anterior_interventricular_artery.0", at: 0.05 };
      s.parts[1].to = { piece: "left_coronary_artery.0", at: 0.01 };
    });
    expect(problems).toEqual(["session.parts[1].to: is not further along the vessel than the start, so a pulse can't run there"]);
  });

  it("accepts a pulse that ends on a branch beyond its start", () => {
    expect(problemsWith((s) => (s.parts[1].to = { piece: "circumflex_artery_of_heart.0", at: 0.05 }))).toEqual([]);
  });

  it("rejects a slider that starts off its track", () => {
    expect(problemsWith((s) => (s.parts[4].start_at = 0.2))).toEqual([
      "session.parts[4].start_at: 0.2 is outside the track (0 to 0.1145)",
    ]);
  });

  it("rejects a case with no correct place", () => {
    expect(problemsWith((s) => (s.parts[5].answer.regions = []))).toEqual([
      "session.parts[5].answer: must name at least one stretch of vessel or one structure",
    ]);
  });

  it("rejects a near miss that overlaps the correct answer", () => {
    expect(problemsWith((s) => (s.parts[5].feedback.near_misses[1].regions[0].from = 0.03))).toEqual([
      "session.parts[5].feedback.near_misses[1]: overlaps the correct answer",
    ]);
  });

  it("rejects text with no source, or a source of an unknown kind", () => {
    expect(problemsWith((s) => delete s.parts[0].statements[0].source)).toEqual([
      "session.parts[0].statements[0].source: must be an object",
    ]);
    expect(problemsWith((s) => (s.parts[0].statements[0].source = { type: "memory" }))).toEqual([
      'session.parts[0].statements[0].source.type: must be "notes", "atlas", "web", "model" or "tutor"',
    ]);
  });

  it("checks a notes source has a file and a real page number", () => {
    expect(problemsWith((s) => (s.parts[0].statements[0].source = { type: "notes", file: "lecture_07.pdf", page: 12 }))).toEqual([]);
    expect(problemsWith((s) => (s.parts[0].statements[0].source = { type: "tutor" }))).toEqual([]);
    expect(problemsWith((s) => (s.parts[0].statements[0].source = { type: "notes", file: "lecture_07.pdf", page: 0 }))).toEqual([
      "session.parts[0].statements[0].source.page: must be a page number, 1 or more",
    ]);
  });

  it("rejects a part of an unknown kind", () => {
    expect(problemsWith((s) => (s.parts[0].kind = "quiz"))[0]).toContain("session.parts[0].kind: must be one of demonstration");
  });

  it("rejects a plan item that points to no part, or names the wrong kind", () => {
    expect(problemsWith((s) => (s.plan[0].part_id = "intro"))).toEqual(['session.plan[0].part_id: "intro" is not the id of a part']);
    expect(problemsWith((s) => (s.plan[0].kind = "pulse"))).toEqual([
      'session.plan[0].kind: must be "demonstration", the kind of part "origins"',
    ]);
  });

  it("rejects two parts with the same id", () => {
    expect(problemsWith((s) => (s.parts[1].id = "origins"))).toContain('session.parts[1].id: "origins" is used by more than one part');
  });

  it("lists every problem, not only the first", () => {
    const problems = problemsWith((s) => {
      s.parts[0].title = "";
      s.parts[0].view.side = "front";
      s.parts[5].question = "";
    });
    expect(problems).toHaveLength(3);
  });
});

describe("parseSession", () => {
  it("throws with every problem listed", () => {
    const bad = broken((s) => {
      s.request = "";
      s.parts[0].hide = ["spleen"];
    });
    expect(() => parseSession(bad)).toThrow(/does not fit the format[\s\S]*session\.request[\s\S]*spleen/);
  });
});

describe("a multiple-choice question", () => {
  const at = sample.parts.findIndex((part) => part.kind === "multiple_choice");
  const path = `session.parts[${at}]`;
  const withQuestion = (change: (question: any) => void) => problemsWith((s) => change(s.parts[at]));

  it("may have no story, but needs a question", () => {
    expect(withQuestion((q) => (q.story = "A man has chest pain."))).toEqual([]);
    expect(withQuestion((q) => (q.question = ""))).toEqual([`${path}.question: must be a non-empty string`]);
  });

  it("needs exactly one right option", () => {
    expect(withQuestion((q) => (q.options[1].correct = true))).toEqual([`${path}.options: exactly one option must be correct, not 2`]);
    expect(withQuestion((q) => (q.options[0].correct = false))).toEqual([`${path}.options: exactly one option must be correct, not 0`]);
  });

  it("needs two to five options, each different, each with sourced feedback", () => {
    expect(withQuestion((q) => (q.options = q.options.slice(0, 1)))).toContain(`${path}.options: must have 2 to 5 options`);
    expect(withQuestion((q) => (q.options[2].text = "right coronary ARTERY"))).toEqual([`${path}.options[2].text: is the same as another option's`]);
    expect(withQuestion((q) => delete q.options[1].feedback.source)).toEqual([`${path}.options[1].feedback.source: must be an object`]);
  });

  it("may highlight only real structures", () => {
    expect(withQuestion((q) => (q.highlight = ["spleen"]))).toEqual([`${path}.highlight[0]: "spleen" is not a structure in this region`]);
  });
});

describe("the name shown for an atlas source", () => {
  it("is the title of the page it links to, not the atlas entry's name", () => {
    expect(atlasTitle({ article: "Left ventricle", url: "https://en.wikipedia.org/wiki/Ventricle_(heart)" })).toBe("Ventricle (heart)");
    expect(atlasTitle({ article: "x", url: "https://en.wikipedia.org/wiki/Sinoatrial_node#Blood_supply" })).toBe("Sinoatrial node");
    expect(atlasTitle({ article: "x", url: "https://en.wikipedia.org/wiki/M%C3%BCller%27s_muscle" })).toBe("Müller's muscle");
  });

  it("falls back to the entry's name with no link, or a link that is not a Wikipedia article", () => {
    expect(atlasTitle({ article: "Left ventricle", url: null })).toBe("Left ventricle");
    expect(atlasTitle({ article: "Left ventricle", url: "https://example.org/heart" })).toBe("Left ventricle");
  });
});

describe("a scene", () => {
  /** The sample scene with one change made to it, and what the check finds. */
  const sceneProblems = (change: (scene: any) => void = () => {}) => {
    const copy = structuredClone(sceneFixture);
    change(copy);
    return checkPart(copy);
  };

  it("fits the format, the same scene the backend tests", () => {
    expect(sceneProblems()).toEqual([]);
  });

  it("needs two to eight beats, each doing something, for at most 90 s", () => {
    expect(sceneProblems((s) => s.beats.splice(1))).toEqual(["part.beats: must have 2 to 8 beats"]);
    expect(sceneProblems((s) => (s.beats[1].actions = []))).toEqual(["part.beats[1]: a beat must move the camera, do something or say something"]);
    expect(sceneProblems((s) => (s.beats[0].seconds = 0.5))).toEqual(["part.beats[0].seconds: must be 1 to 20"]);
    expect(sceneProblems((s) => s.beats.push(...Array(5).fill({ ...s.beats[1], seconds: 20 })))).toEqual(["part.beats: last 115 s; a scene may last at most 90 s"]);
  });

  it("checks every action against the model", () => {
    expect(
      sceneProblems((s) => {
        s.beats[0].actions[0].structures = ["cardiac_veins"];
        s.beats[0].actions[0].role = "loud";
        s.beats[1].actions[0].from.piece = "left_coronary_artery.9";
        s.beats[2].actions[3].opacity = 2;
        s.beats[2].actions.push({ do: "block", at: { piece: "anterior_interventricular_artery.0", at: 0.05 } });
        s.beats[2].actions.push({ do: "spin" });
      }),
    ).toEqual([
      'part.beats[0].actions[0].structures[0]: "cardiac_veins" is not a structure in this region',
      "part.beats[0].actions[0].role: must be one of focus, compare, oxygen_poor, oxygen_rich",
      'part.beats[1].actions[0].from.piece: "left_coronary_artery.9" is not a centre-line piece in this region',
      "part.beats[2].actions: may have at most 6 actions",
      "part.beats[2].actions[3].opacity: must be 0 to 1",
      "part.beats[2].actions[6].do: must be one of tint, untint, fade, label, unlabel, ghost, unghost, note, pulse, block",
      "part.beats[2].actions: a beat may have one blockage, not 2",
    ]);
  });

  it("checks ghosting, notes and a reversed pulse", () => {
    expect(
      sceneProblems((s) => {
        s.beats[0].actions.push({ do: "ghost", opacity: 0.9 });
        s.beats[1].actions.push({ do: "note", text: "x".repeat(33), structure: "left_ventricle" });
        s.beats[1].actions.push({ do: "note", text: "here" });
        s.beats[1].actions[0].reverse = "yes";
      }),
    ).toEqual([
      "part.beats[0].actions[2].opacity: must be 0.05 to 0.6",
      "part.beats[1].actions[0].reverse: must be true or false",
      "part.beats[1].actions[1].text: must be at most 32 characters",
      "part.beats[1].actions[2]: must be pinned to `at` (a place on a vessel) or to `structure`, exactly one of them",
    ]);
    expect(sceneProblems((s) => s.beats[0].actions.push({ do: "note", text: "here", structure: "spleen" }))).toEqual([
      'part.beats[0].actions[2].structure: "spleen" is not a structure in this region',
    ]);
    expect(sceneProblems((s) => s.beats[0].actions.push({ do: "ghost", opacity: 0.2 }, { do: "unghost" }))).toEqual([]);
  });

  it("lets a fade name a group", () => {
    expect(sceneProblems((s) => (s.beats[2].actions[3].structures = ["cardiac_veins"]))).toEqual([]);
  });
});

describe("askOptions", () => {
  it("shows at most three answers and leaves Other to the app", () => {
    expect(askOptions({ text: "What does your exam cover?", options: ["Coronary arteries", "Valves", "Chambers"] })).toEqual(["Coronary arteries", "Valves", "Chambers"]);
    expect(askOptions({ text: "?", options: ["a", "b", "c", "d"] })).toEqual(["a", "b", "c"]);
    expect(askOptions({ text: "?", options: ["a", "Other", "b"] })).toEqual(["a", "b"]);
    expect(askOptions({ text: "?", options: [] })).toEqual([]);
  });
});
