import { describe, expect, it } from "vitest";
import { DEFAULT_OPTIONS, loadOptions, saveOptions } from "./options.ts";

function memory(): { getItem(key: string): string | null; setItem(key: string, value: string): void } {
  const kept = new Map<string, string>();
  return { getItem: (key) => kept.get(key) ?? null, setItem: (key, value) => void kept.set(key, value) };
}

describe("session options", () => {
  it("start as a standard teach session", () => {
    expect(loadOptions(memory())).toEqual(DEFAULT_OPTIONS);
    expect(loadOptions(null)).toEqual({ mode: "teach", length: "standard" });
  });

  it("are kept for next time", () => {
    const storage = memory();
    saveOptions({ mode: "exam", length: "long" }, storage);
    expect(loadOptions(storage)).toEqual({ mode: "exam", length: "long" });
  });

  it("fall back to the defaults for anything not recognised", () => {
    const storage = memory();
    storage.setItem("lumen.options.v1", JSON.stringify({ mode: "cram", length: "short" }));
    expect(loadOptions(storage)).toEqual({ mode: "teach", length: "short" });
    storage.setItem("lumen.options.v1", "not json");
    expect(loadOptions(storage)).toEqual(DEFAULT_OPTIONS);
  });
});
