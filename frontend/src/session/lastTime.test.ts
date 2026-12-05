import { describe, expect, it } from "vitest";
import type { LearnerMemory, RememberedMiss } from "../api.ts";
import { lastTime, whenSaid } from "./lastTime.ts";

const NOW = 1_000_000;
const DAY = 86400;

function miss(fields: Partial<RememberedMiss>): RememberedMiss {
  return {
    when: NOW - DAY,
    session_id: "s2",
    part_id: "name-the-artery",
    request: "Coronary arteries",
    title: "Name the artery",
    question: "Which artery is highlighted?",
    picked: ["Circumflex artery"],
    right: "Right coronary artery",
    solved: false,
    kind: "multiple_choice",
    ...fields,
  };
}

const memory = (misses: RememberedMiss[]): LearnerMemory => ({ sessions: 2, misses, topics: [] });

describe("lastTime", () => {
  it("names the two answers a question's mistake mixed up", () => {
    expect(lastTime(memory([miss({})]), NOW)).toEqual({
      line: "Yesterday you mixed up “Circumflex artery” and “Right coronary artery”, in “Name the artery”.",
      more: 0,
      request: "Go over what I got wrong last time: Name the artery",
    });
  });

  it("uses the last wrong pick", () => {
    expect(lastTime(memory([miss({ picked: ["Left anterior descending artery", "Circumflex artery"] })]), NOW)?.line).toContain("“Circumflex artery” and");
  });

  it("puts a wrong click on the case in words", () => {
    const click = miss({
      kind: "click_case",
      title: "Case: find the blockage",
      picked: ["Left ventricle"],
      right: "Anterior interventricular artery, 0 to 46 mm along it",
    });
    expect(lastTime(memory([click]), NOW)?.line).toBe(
      "Yesterday, in “Case: find the blockage”, you clicked the left ventricle when the answer was on the anterior interventricular artery.",
    );
  });

  it("says when the click was on the right vessel but too far along", () => {
    const click = miss({
      kind: "click_case",
      title: "Case: find the blockage",
      picked: ["Anterior interventricular artery, about 80 mm along it"],
      right: "Anterior interventricular artery, 0 to 46 mm along it",
    });
    expect(lastTime(memory([click]), NOW)?.line).toContain("you found the right vessel, the anterior interventricular artery, but not the right stretch of it.");
  });

  it("prefers a mistake never put right, from the newest session only, and counts the rest", () => {
    const misses = [
      miss({ part_id: "q2", title: "Which wall", picked: ["Septum"], right: "Lateral wall", solved: true }),
      miss({}),
      miss({ session_id: "s1", title: "Older one" }),
    ];
    const found = lastTime(memory(misses), NOW);
    expect(found?.line).toContain("“Name the artery”");
    expect(found?.more).toBe(1);
    expect(found?.request).toBe("Go over what I got wrong last time: Which wall; Name the artery");
  });

  it("is null with nothing to remind of", () => {
    expect(lastTime(null, NOW)).toBeNull();
    expect(lastTime(memory([]), NOW)).toBeNull();
  });
});

describe("whenSaid", () => {
  it("says the day in words", () => {
    expect(whenSaid(NOW - 60, NOW)).toBe("Earlier today");
    expect(whenSaid(NOW - DAY, NOW)).toBe("Yesterday");
    expect(whenSaid(NOW - 5 * DAY, NOW)).toBe("5 days ago");
  });
});
