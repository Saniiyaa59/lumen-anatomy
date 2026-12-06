import type { LearnerMemory, RememberedMiss } from "../api.ts";

/** What the start screen says about the student's latest mistakes, and the request to go over them. */
export interface LastTime {
  /** One sentence on the mistake that matters most, e.g. "Yesterday you mixed up “Circumflex artery” and “Right coronary artery”." */
  line: string;
  /** Other mistakes from the same session, not named in the line. */
  more: number;
  /** What to ask the tutor to go over them all. */
  request: string;
}

const DAY = 86400;

/** "Earlier today", "Yesterday" or "3 days ago", from a time in seconds. Not "last time": a later session may have had no mistakes. */
export function whenSaid(seconds: number, now: number): string {
  const days = Math.floor((now - seconds) / DAY);
  if (days < 1) return "Earlier today";
  if (days === 1) return "Yesterday";
  return `${days} days ago`;
}

/** The place in a click or answer described in words: "Anterior interventricular artery, 0 to 46 mm along it" is on "Anterior interventricular artery". */
const placeOf = (words: string) => words.split(",")[0].trim();

/** A structure's name in the middle of a sentence: "the left ventricle". */
const inSentence = (name: string) => name.charAt(0).toLowerCase() + name.slice(1);

function sentence(miss: RememberedMiss, when: string): string {
  const picked = miss.picked[miss.picked.length - 1] ?? "";
  if (miss.kind === "click_case") {
    const clicked = placeOf(picked);
    const answer = placeOf(miss.right.split(" or ")[0]);
    if (clicked === answer) return `${when}, in “${miss.title}”, you found the right vessel, the ${inSentence(clicked)}, but not the right stretch of it.`;
    return `${when}, in “${miss.title}”, you clicked the ${inSentence(clicked)} when the answer was on the ${inSentence(answer)}.`;
  }
  return `${when} you mixed up “${picked}” and “${miss.right}”, in “${miss.title}”.`;
}

/**
 * What to remind the student of, from what the backend remembers: the newest session that had
 * mistakes, and in it the first one they never got right (or, if they got them all in the end,
 * the newest). Null when there is nothing to remind them of.
 */
export function lastTime(memory: LearnerMemory | null, now: number = Date.now() / 1000): LastTime | null {
  const newest = memory?.misses[0];
  if (!memory || !newest) return null;
  const inThatSession = memory.misses.filter((miss) => miss.session_id === newest.session_id && miss.picked.length > 0);
  const chosen = inThatSession.find((miss) => !miss.solved) ?? inThatSession[0];
  if (!chosen) return null;
  const titles = [...new Set(inThatSession.map((miss) => miss.title))];
  return {
    line: sentence(chosen, whenSaid(chosen.when, now)),
    more: inThatSession.length - 1,
    request: `Go over what I got wrong last time: ${titles.join("; ")}`,
  };
}
