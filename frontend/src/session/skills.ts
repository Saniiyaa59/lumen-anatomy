import * as THREE from "three";
import type { AnimationApi } from "./animation.ts";
import { SKILL_NAME, type SkillSource } from "./format.ts";

export type { SkillSource };

/*
 * `skills`: functions the agent wrote for one animation and saved for the next
 * (backend/app/skills.py), handed to an animation's code next to `lumen` and `THREE`.
 *
 * A code_animation part carries the code of every skill its own code calls, so the
 * part plays the same wherever it is opened. Each is one JavaScript function
 * expression. It is compiled here the way the animation's code is: it sees `lumen`,
 * `THREE` and `skills` (the other skills, so one can call another), and the names
 * that reach the page are hidden from it. Like the animation's code this is not a
 * sandbox; see the note at the top of ./animation.ts.
 *
 * An error thrown inside a skill, or inside a function it returned (the `enter` and
 * `update` an animation calls later), is given the skill's name, as `lumen`'s errors
 * start with `lumen.` and `kit`'s with `kit.`. The trial run reports it that way, and
 * the backend counts it against the skill.
 */

export type Skills = Readonly<Record<string, (...args: unknown[]) => unknown>>;

type AnyFunction = (this: unknown, ...args: unknown[]) => unknown;

function named(name: string, error: unknown): Error {
  const message = error instanceof Error ? error.message : String(error);
  // Thrown again on its way out through the same skill: it already says where it came from.
  return new Error(message.startsWith(`skills.${name}: `) ? message : `skills.${name}: ${message}`);
}

/** A function that does what `run` does, and names the skill in whatever it throws. */
function guarded(name: string, run: AnyFunction): AnyFunction {
  return function (this: unknown, ...args: unknown[]) {
    try {
      return run.apply(this, args);
    } catch (error) {
      throw named(name, error);
    }
  };
}

/** What a skill returned, with the functions it holds guarded: they run later, when the skill itself is long done. */
function watched(name: string, made: unknown): unknown {
  if (typeof made === "function") return guarded(name, made as AnyFunction);
  if (made === null || typeof made !== "object" || Object.getPrototypeOf(made) !== Object.prototype || Object.isFrozen(made)) return made;
  const hooks = made as Record<string, unknown>;
  // In place, so that a hook which reads its siblings through `this` still finds them.
  for (const [key, value] of Object.entries(hooks)) {
    if (typeof value === "function") hooks[key] = guarded(name, value as AnyFunction);
  }
  return hooks;
}

/**
 * Compile the skills a part carries into the `skills` object its code is given.
 * Throws if one is not a function expression. `blocked` is the names hidden from the
 * code, the same as the animation's own.
 */
export function makeSkills(sources: readonly SkillSource[], lumen: AnimationApi, blocked: readonly string[]): Skills {
  const skills: Record<string, (...args: unknown[]) => unknown> = {};
  for (const { name, code } of sources) {
    if (!SKILL_NAME.test(name)) throw new Error(`skills: "${name}" is not a name a skill can have`);
    let made: unknown;
    try {
      // The other skills are looked up when one is called, not now, so the order they come in does not matter.
      made = new Function("lumen", "THREE", "skills", ...blocked, `"use strict";\nreturn (\n${code}\n);`)(lumen, THREE, skills);
    } catch (error) {
      throw named(name, error);
    }
    if (typeof made !== "function") throw new Error(`skills.${name}: the code must be one function expression`);
    const run = made as (...args: unknown[]) => unknown;
    skills[name] = (...args) => {
      try {
        return watched(name, run(...args));
      } catch (error) {
        throw named(name, error);
      }
    };
  }
  return Object.freeze(skills);
}
