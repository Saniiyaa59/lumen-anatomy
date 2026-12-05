import { describe, expect, it } from "vitest";
import { learnerId } from "./learner.ts";

function memoryStorage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  return { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => void values.set(key, value) };
}

describe("learnerId", () => {
  it("is made once and then kept", () => {
    const storage = memoryStorage();
    const first = learnerId(storage);
    expect(first).toMatch(/^[A-Za-z0-9_-]{8,64}$/);
    expect(learnerId(storage)).toBe(first);
  });

  it("replaces a kept value the backend would refuse", () => {
    const storage = memoryStorage({ "lumen.learner.v1": "not ok!" });
    expect(learnerId(storage)).not.toBe("not ok!");
  });

  it("is null when the browser can't keep it", () => {
    expect(learnerId(null)).toBeNull();
    const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => {} };
    expect(learnerId(broken)).toBeNull();
  });
});
