import type { KeyValueStorage } from "./history.ts";

/** How a session is run, picked on the start screen (backend/app/agent.py MODE_NOTES and PLAN_SIZES). */
export type SessionMode = "teach" | "quiz" | "exam";
export type SessionLength = "short" | "standard" | "long";

export interface SessionOptions {
  mode: SessionMode;
  length: SessionLength;
}

export const DEFAULT_OPTIONS: SessionOptions = { mode: "teach", length: "standard" };

export const MODES: { value: SessionMode; label: string; hint: string }[] = [
  { value: "teach", label: "Teach me", hint: "Shows and explains, with questions to check" },
  { value: "quiz", label: "Quiz me", hint: "Mostly quick questions, short feedback" },
  { value: "exam", label: "Exam practice", hint: "Harder, exam-style questions on patient stories" },
];

export const LENGTHS: { value: SessionLength; label: string }[] = [
  { value: "short", label: "Short" },
  { value: "standard", label: "Standard" },
  { value: "long", label: "Long" },
];

/** How many steps a session has, by mode and length: (fewest, most). Mirrors backend/app/agent.py PLAN_SIZES. */
export const PLAN_SIZES: Record<SessionMode, Record<SessionLength, [number, number]>> = {
  teach: { short: [2, 3], standard: [2, 5], long: [5, 7] },
  quiz: { short: [4, 5], standard: [6, 8], long: [10, 12] },
  exam: { short: [3, 4], standard: [5, 6], long: [8, 10] },
};

/** "2–3 steps" for a mode and length. */
export function stepsLabel(mode: SessionMode, length: SessionLength): string {
  const [fewest, most] = PLAN_SIZES[mode][length];
  return fewest === most ? `${most} steps` : `${fewest}–${most} steps`;
}

const STORAGE_KEY = "lumen.options.v1";

function browserStorage(): KeyValueStorage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** The options the student picked last time, or the defaults. */
export function loadOptions(storage: KeyValueStorage | null = browserStorage()): SessionOptions {
  try {
    const kept = JSON.parse(storage?.getItem(STORAGE_KEY) ?? "null") as Partial<SessionOptions> | null;
    return {
      mode: MODES.some((m) => m.value === kept?.mode) ? (kept!.mode as SessionMode) : DEFAULT_OPTIONS.mode,
      length: LENGTHS.some((l) => l.value === kept?.length) ? (kept!.length as SessionLength) : DEFAULT_OPTIONS.length,
    };
  } catch {
    return DEFAULT_OPTIONS;
  }
}

export function saveOptions(options: SessionOptions, storage: KeyValueStorage | null = browserStorage()): void {
  try {
    storage?.setItem(STORAGE_KEY, JSON.stringify(options));
  } catch {
    // Not kept; the picker still works for this page.
  }
}
