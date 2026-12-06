"""A simulated student: answers each part the tutor sends, right or deliberately wrong.

Each kind of part that asks for an answer has its own answerer, registered in
ANSWERERS by the part's `kind`. A kind with no answerer (a demonstration, a
pulse, a scene, a slider) is just read and passed. When the skill library adds
new kinds of part, a new answerer is one function and one line in ANSWERERS.

The student knows the right answer, because it is in the part the backend sends
(the browser grades answers itself). It answers wrong on purpose so the
evaluation can see what the tutor does after a mistake.
"""

from dataclasses import dataclass, field
from typing import Any, Callable

from app.region import Region

SECONDS = 6.0  # how long each answer is said to have taken; the tutor doesn't use it to decide anything


@dataclass
class Student:
    """How the simulated student answers.

    `profile` is one of PROFILES: "right" answers everything right first time;
    "slips" gets every other question or case wrong once before answering it
    right, starting with the first, so the tutor sees mistakes early and late.
    """

    profile: str = "right"
    asked: int = field(default=0, init=False)  # questions and cases seen so far

    def wrong_first(self) -> bool:
        """Whether to get the next question or case wrong once. Call once per question or case."""
        self.asked += 1
        return self.profile == "slips" and self.asked % 2 == 1

    def answers_for(self, part: dict[str, Any], region: Region) -> list[dict[str, Any]]:
        """The answers to send for this part, in order: empty when it asks for none."""
        answerer = ANSWERERS.get(part.get("kind", ""))
        if answerer is None:
            return []
        return answerer(part, region, self.wrong_first())


PROFILES = ("right", "slips")


def answer_choice(part: dict[str, Any], region: Region, wrong_first: bool) -> list[dict[str, Any]]:
    """A multiple-choice question: optionally one wrong pick, then the right one."""
    options = part["options"]
    right = next(index for index, option in enumerate(options) if option["correct"])
    picks = [index for index in range(len(options)) if index != right][:1] if wrong_first else []
    picks.append(right)
    return [
        {"part_id": part["id"], "attempt": attempt, "choice": choice, "correct": choice == right, "seconds": SECONDS}
        for attempt, choice in enumerate(picks, start=1)
    ]


def answer_click(part: dict[str, Any], region: Region, wrong_first: bool) -> list[dict[str, Any]]:
    """A click case: optionally one wrong click (on a near miss if the case has one), then a click on the answer."""
    clicks = []
    if wrong_first:
        misses = part["feedback"]["near_misses"]
        clicks.append(_click_on(misses[0], region) if misses else _click_elsewhere(part, region))
    clicks.append(_click_on(part["answer"], region))
    return [
        {"part_id": part["id"], "attempt": attempt, **click, "correct": attempt == len(clicks), "seconds": SECONDS}
        for attempt, click in enumerate(clicks, start=1)
    ]


def _click_on(target: dict[str, Any], region: Region) -> dict[str, Any]:
    """A click in the middle of the first stretch of vessel a target names, or on its first structure."""
    if target["regions"]:
        stretch = target["regions"][0]
        at = (stretch["from"] + stretch["to"]) / 2
        point = region.path(stretch["piece"]).point_at(at)
        return {"structure_id": region.vessel_of(stretch["piece"]), "point": [float(x) for x in point], "piece": stretch["piece"], "at": at}
    return {"structure_id": target["structures"][0], "point": [0.0, 0.0, 0.0], "piece": None, "at": None}


def _click_elsewhere(part: dict[str, Any], region: Region) -> dict[str, Any]:
    """A click on a structure that is not part of the answer, for a case with no near misses."""
    answer = part["answer"]
    taken = set(answer["structures"]) | {region.vessel_of(stretch["piece"]) for stretch in answer["regions"]}
    other = next(structure_id for structure_id in ("left_ventricle", "right_ventricle", "right_atrium") if structure_id not in taken)
    return {"structure_id": other, "point": [0.0, 0.0, 0.0], "piece": None, "at": None}


ANSWERERS: dict[str, Callable[[dict[str, Any], Region, bool], list[dict[str, Any]]]] = {
    "multiple_choice": answer_choice,
    "click_case": answer_click,
}
