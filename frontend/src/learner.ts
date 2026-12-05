import type { KeyValueStorage } from "./session/history.ts";

const STORAGE_KEY = "lumen.learner.v1";

function browserStorage(): KeyValueStorage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

function makeId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
}

/**
 * This browser's learner id: made up once and kept, so the tutor can remember the
 * student's mistakes from one session to the next (backend/app/learners.py). It
 * names no one. Null when the browser can't keep it, and then nothing is remembered.
 */
export function learnerId(storage: KeyValueStorage | null = browserStorage()): string | null {
  if (!storage) return null;
  try {
    const kept = storage.getItem(STORAGE_KEY);
    if (kept && /^[A-Za-z0-9_-]{8,64}$/.test(kept)) return kept;
    const made = makeId();
    storage.setItem(STORAGE_KEY, made);
    return made;
  } catch {
    return null;
  }
}
