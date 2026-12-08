"""The critic: the written record of a trial run, the verdict on it, and what the agent does with a verdict (no Claude).

The critic's replies are scripted, as the agent's are in tests/test_agent.py. The tests
marked `needs_node` run the sample session's animation through the real trial.
"""

import shutil

import numpy as np
import pytest

from app import trial
from app.agent import MAX_HAND_INS, Agent, AgentError, Brief
from app.config import settings
from app.critic import GIVE_VERDICT_TOOL, Critic, Problem, Review, quoted_in, read_verdict
from app.llm import LLMError, Usage
from app.session_schemas import CodeAnimation
from app.sessions import load_sample
from app.skills import SkillLibrary, describe
from app.critic import SYSTEM
from app.trace import colour, flow, heading, locate, surrounded_by, write_trace
from app.trial import TrialResult, run_trial
from tests.test_agent import ANIMATION_CODE, ANIMATION_ITEM, Scripted, animation_draft, articles, call, region, reply, says
from tests.test_skills import CALLS, LEFT_ITEM, Trials, beat, events, hand_in
from app.animation_guide import SKILL_EXAMPLE

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (trial.FRONTEND / "node_modules" / "vite").is_dir(),
    reason="needs Node and `npm install` in frontend/",
)

NAMED = {"oxygenRich": "#ff5a64", "oxygenPoor": "#6f8cff", "highlight": "#10ccec", "lost": "#5a6068"}


def sample_animation() -> CodeAnimation:
    return next(part for part in load_sample().parts if isinstance(part, CodeAnimation))


# The record


def test_a_point_is_placed_on_the_vessel_whose_centre_line_it_is_at_and_far_away_is_nowhere():
    path = region.path("anterior_interventricular_artery.0")
    middle = path.points[len(path.points) // 2]
    place = locate(region, [middle])[0]
    assert (place.structure, place.piece) == ("anterior_interventricular_artery", "anterior_interventricular_artery.0")
    assert place.along == pytest.approx(path.along[len(path.points) // 2], abs=0.002)
    # Left out, the next nearest thing is given: how a vessel's end is said to be "at" something else.
    assert locate(region, [middle], exclude="anterior_interventricular_artery")[0].structure != "anterior_interventricular_artery"
    assert locate(region, [np.array(middle) + [1.0, 0, 0]])[0].structure is None


def test_a_point_in_the_middle_of_a_chamber_is_placed_in_that_chamber():
    for chamber in ("left_ventricle", "right_atrium"):
        low, high = region.shapes.meshes[chamber].bounds
        place = locate(region, [(low + high) / 2])[0]
        assert (place.structure, place.unsure) == (chamber, False)
        assert surrounded_by(region, np.array([(low + high) / 2]))[0][0] == chamber


def test_a_wide_vessel_reaches_as_far_as_it_is_wide_beside_its_line_and_not_past_its_open_end():
    # The aorta's centre line begins beside the mitral valve, and the aorta is 15 mm wide there: a dot that far
    # below the line's first point is in the ventricle, though a dot that far to the side of the line is in the aorta.
    path = region.path("ascending_aorta.0")
    first, onward = np.array(path.points[0]), np.array(path.points[1]) - np.array(path.points[0])
    back = -onward / np.linalg.norm(onward)
    assert locate(region, [first + back * 0.003])[0].structure == "ascending_aorta"  # a few millimetres past the end is still the vessel
    assert locate(region, [first + back * 0.012])[0].structure != "ascending_aorta"
    middle = len(path.points) // 2
    along = np.array(path.points[middle + 1]) - np.array(path.points[middle - 1])
    aside = np.cross(along, [1.0, 0.0, 0.0])
    assert locate(region, [np.array(path.points[middle]) + 0.012 * aside / np.linalg.norm(aside)])[0].structure == "ascending_aorta"


def test_a_dot_no_chamber_surrounds_is_where_structures_meet_and_makes_no_crossing():
    # Followed dots that sit still, half of them in the left ventricle and half somewhere no chamber surrounds.
    low, high = region.shapes.meshes["left_ventricle"].bounds
    inside, outside = (low + high) / 2, np.array([high[0] + 0.004, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2])
    assert locate(region, [outside])[0].unsure
    found = flow(region, [[list(inside), list(outside), list(inside), list(outside)]])
    assert found.where == {"left_ventricle": 2, "?": 2} and not found.crossings


def test_a_set_whose_dots_have_two_colours_is_told_as_one_set_for_each():
    part = sample_animation()
    lad, rca = region.path("anterior_interventricular_artery.0").points, region.path("right_coronary_artery.0").points
    red = [[list(point) for point in lad[:40:4]]]
    blue = [[list(point) for point in rca[:40:4]]]
    dots = {"count": 20, "drawn": 20, "color": "#ff5a64", "radius": 0.0012, "times": [0.1 * n for n in range(10)], "tracks": red + blue, "trackColors": ["#ff5a64", "#6f8cff"]}
    shown = {"tinted": [], "labelled": [], "framed": [], "noted": [], "dots": True}
    result = TrialResult([], [dict(shown) for _ in part.steps], trace=[{"played": 6, "dots": [dots]} for _ in part.steps], colors=NAMED)
    first = write_trace(part, result, region).split("\n\nStep ")[1]
    assert "  Dots, set 1, its oxygenRich dots: up to 10 drawn at once, oxygenRich (#ff5a64), radius 1.2 mm.\n    Where they are: Anterior interventricular artery 100%." in first
    assert "  Dots, set 1, its oxygenPoor dots: up to 10 drawn at once, oxygenPoor (#6f8cff), radius 1.2 mm.\n    Where they are: Right coronary artery 100%." in first
    # Dots that were drawn and never followed are said to be unknown, not to be of no size.
    unknown = {**dots, "tracks": [[None] * 10], "trackColors": ["#ff5a64"]}
    result = TrialResult([], [dict(shown) for _ in part.steps], trace=[{"played": 6, "dots": [unknown]} for _ in part.steps], colors=NAMED)
    assert "  Dots, set 1: up to 20 drawn at once, oxygenRich (#ff5a64). None of them could be followed" in write_trace(part, result, region)


def test_a_colour_is_called_by_its_name_or_by_its_hue():
    assert colour("#FF5A64", NAMED) == "oxygenRich (#ff5a64)"
    # A named colour drawn darker, as a skill may draw its dots, still reads as that colour.
    assert colour("#b33d44", NAMED) == "red (#b33d44, the hue of oxygenRich, darker)"
    assert colour("#00ff00", NAMED) == "green (#00ff00)"
    assert colour("#5a6068", NAMED) == "lost (#5a6068)" and colour("#808080", NAMED) == "grey (#808080)"


def test_a_direction_is_said_in_the_bodys_own_words():
    assert heading(np.array([0.0, 0.01, 0.0])) == "upward"
    assert heading(np.array([-0.01, 0.0, 0.009])) == "toward the patient's right and toward the front"
    assert heading(np.zeros(3)) == "nowhere"


@needs_node
def test_the_trial_gives_a_trace_only_when_asked():
    part = sample_animation()
    seconds = [step.seconds for step in part.steps]
    assert run_trial(part.code, seconds, region).trace is None
    traced = run_trial(part.code, seconds, region, trace=True)
    assert traced.problems == [] and len(traced.trace) == len(part.steps) and traced.colors["oxygenPoor"] == "#6f8cff"
    with pytest.raises(ValueError, match="not asked for a trace"):
        write_trace(part, run_trial(part.code, seconds, region), region)


@needs_node
def test_the_record_says_what_each_step_of_the_sample_animation_did():
    part = sample_animation()
    record = write_trace(part, run_trial(part.code, [step.seconds for step in part.steps], region, trace=True), region, "Follow the blood through the right heart.")
    assert record.startswith(f'Animation: "{part.title}"\nWhat it is meant to teach: Follow the blood through the right heart.')
    steps = record.split("\n\nStep ")
    assert len(steps) == len(part.steps) + 1
    first = steps[1]
    # What the student reads, then what was measured: the colours by name, the camera, and which way the dots went.
    assert first.startswith(f'1 of {len(part.steps)}: "{part.steps[0].title}"') and f"    - {part.steps[0].statements[0].text}" in first
    assert "  Tinted oxygenPoor (#6f8cff): Right atrium, Right ventricle" in first
    assert "  Camera: the camera frames Superior vena cava" in first and "  Labelled by name: Inferior vena cava (thoracic part), Superior vena cava." in first
    assert "the hue of oxygenPoor, darker" in first and "Where they are: " in first
    assert "from Superior vena cava into Right atrium (" in first
    assert "Along Inferior vena cava (thoracic part) (inferior_vena_cava_thoracic_part.0): upward, toward its end at Right atrium" in first
    assert "Along Superior vena cava (superior_vena_cava.0): downward, toward its end in Right atrium" in first
    # Beats are counted in the seconds that were played, not the seconds the step is given.
    assert "  Changes size: Right atrium, between " in first and "in the 8 s that were played." in first
    # Blood is never shown going back from the ventricle to the atrium in the right order of things.
    assert "from Right ventricle into Right atrium" not in record
    assert "from Right atrium into Right ventricle (" in record


# The verdict

RECORD = (
    'Animation: "Blood through the left side"\n\nStep 1 of 2: "Out to the body" (plays 6 s)\n  Dots, set 1: up to 200 drawn at once, oxygenPoor (#6f8cff), radius 1.2 mm.\n'
    "    They cross: from Ascending aorta into Left ventricle (22 crossings, 0 the other way)."
)
BACKWARD = {"step": 1, "problem": "The blood runs from the aorta back into the ventricle.", "evidence": "from Ascending aorta into Left ventricle (22 crossings, 0 the other way)", "fix": "Dots leaving the ventricle for the aorta."}


def test_a_quote_counts_only_if_it_is_in_the_record():
    assert quoted_in("They cross: from Ascending aorta into Left ventricle (22 crossings, 0 the other way).", RECORD)
    # Case, spacing, quotation marks and a full stop do not matter; words left out with "..." may be.
    assert quoted_in('“up to 200 drawn  at once, OXYGENPOOR”', RECORD) and quoted_in("Dots, set 1: ... radius 1.2 mm", RECORD)
    assert not quoted_in("from Left ventricle into Ascending aorta", RECORD)
    assert not quoted_in("radius 1.2 mm ... Dots, set 1", RECORD)  # the pieces in another order
    assert not quoted_in("", RECORD) and not quoted_in("Step 1", RECORD)  # too short to show anything


def test_a_verdict_keeps_only_the_problems_that_quote_the_record():
    made_up = {"step": 2, "problem": "The valve never opens.", "evidence": "The mitral valve stays shut throughout.", "fix": "Open it."}
    review = read_verdict({"summary": "Backward.", "passed": False, "problems": [BACKWARD, made_up]}, RECORD, steps=2)
    assert (review.passed, review.said_passed) == (False, False)
    assert review.problems == [Problem(1, BACKWARD["problem"], BACKWARD["evidence"], BACKWARD["fix"])]
    assert review.unfounded == ["The valve never opens. (it quoted: The mitral valve stays shut throughout.)"]
    assert review.problems[0].said().startswith("step 1: The blood runs from the aorta back into the ventricle. The record of the trial run says: ")

    # "Wrong" with nothing to show for it is a pass, and the critic's own word is kept beside it.
    review = read_verdict({"summary": "Bad.", "passed": False, "problems": [made_up]}, RECORD, steps=2)
    assert (review.passed, review.said_passed, review.problems) == (True, False, [])
    # A step the animation does not have is taken as the whole animation.
    assert read_verdict({"summary": "", "passed": False, "problems": [{**BACKWARD, "step": 7}]}, RECORD, steps=2).problems[0].step == 0
    # No verdict at all.
    assert read_verdict({"summary": "fine"}, RECORD, 2) is None and read_verdict({"passed": "yes"}, RECORD, 2) is None and read_verdict("passed", RECORD, 2) is None


def test_a_duplicate_counts_only_between_a_new_skill_and_one_on_file():
    raw = {"summary": "", "passed": True, "problems": [], "duplicate_skills": [{"new": "flowAlong", "same_as": "streamDots", "why": "same"}, {"new": "flowAlong", "same_as": "nothing"}, {"new": "streamDots", "same_as": "streamDots"}]}
    assert read_verdict(raw, RECORD, 2, new=["flowAlong"], on_file=["streamDots"]).duplicates == {"flowAlong": "streamDots"}
    assert read_verdict(raw, RECORD, 2).duplicates == {}


def traced(code, seconds, tried_region, skills=(), trace=False):
    """Stands in for the trial: one step that tinted the atrium and drew nothing."""
    shown = {"tinted": ["right_atrium"], "labelled": [], "framed": [], "noted": [], "dots": False}
    return TrialResult([], [dict(shown) for _ in seconds], trace=[{"played": 6, "tints": {"right_atrium": "#6f8cff"}} for _ in seconds], colors=NAMED)


def verdict(passed=True, *problems, **more):
    return reply(call("give_verdict", summary="It shows the right side.", passed=passed, problems=list(problems), **more))


def test_the_critic_is_given_the_record_and_nothing_else_and_its_request_is_counted():
    part = sample_animation()
    llm, usage = Scripted(give_verdict=[verdict()]), Usage()
    review = Critic(llm, trial=traced).judge(part, region, "Follow the blood.", usage=usage)
    assert review.passed and review.summary == "It shows the right side." and (review.input_tokens, review.output_tokens) == (1000, 200)
    assert usage.calls == 1 and usage.output_tokens == 200
    (stage, messages), tools = llm.asked[0], llm.tools[0]
    assert stage == "give_verdict" and tools == [GIVE_VERDICT_TOOL] and len(messages) == 1
    asked = messages[0]["content"]
    assert asked.startswith(f'The record of the trial run:\n\nAnimation: "{part.title}"') and f"    - {part.steps[0].statements[0].text}" in asked
    assert "What it is meant to teach: Follow the blood." in asked and "Tinted oxygenPoor (#6f8cff): Right atrium." in asked
    assert review.trace in asked and part.code not in asked and "lumen." not in asked


def test_a_critic_that_cannot_judge_says_so():
    part = sample_animation()
    # No Node: nothing to read.
    assert Critic(Scripted(), trial=lambda *args, **kwargs: None).judge(part, region) is None
    # Claude could not be asked.
    assert Critic(Scripted(give_verdict=[LLMError("down")]), trial=traced).judge(part, region) is None
    # It answered in prose, was asked once more, and did so again.
    llm = Scripted(give_verdict=[reply(says("Looks fine.")), reply(says("Really."))])
    assert Critic(llm, trial=traced).judge(part, region) is None and llm.asked[1][1][-1] == {"role": "user", "content": "Answer by calling give_verdict."}
    # Asked once more, it gives one.
    assert Critic(Scripted(give_verdict=[reply(says("Looks fine.")), verdict()]), trial=traced).judge(part, region).passed


def test_the_critic_is_told_that_moving_blood_needs_dots():
    # All three copies with every dot left out passed on 2026-12-08: tints and labels still matched the notes.
    assert "No blood shown where the step is about blood moving" in SYSTEM and "Tints, labels and captions show where something is." in SYSTEM


# What the agent does with a verdict


class Reader(Critic):
    """Stands in for the critic: gives these reviews in turn (None for "could not judge"), and remembers what it was asked to read."""

    def __init__(self, *reviews):
        self.reviews = list(reviews)
        self.read_parts = []

    def judge(self, part, tried_region, intent="", new_skills=(), on_file=(), usage=None):
        self.read_parts.append((part.code, intent, [skill.name for skill in new_skills], [skill.name for skill in on_file]))
        return self.reviews.pop(0)


def wrong(**more):
    return Review(False, "Backward.", [Problem(1, BACKWARD["problem"], BACKWARD["evidence"], BACKWARD["fix"])], said_passed=False, seconds=2.0, input_tokens=4000, output_tokens=600, **more)


def right(**more):
    return Review(True, "It shows it.", [], **more)


def build(reader, *hand_ins, library=None, item=ANIMATION_ITEM):
    llm = Scripted(submit_code_animation=[reply(step) for step in hand_ins])
    agent = Agent(llm, region, articles, Usage(), trial=Trials(), skills=library or False, critic=reader)
    return agent, llm


PLAIN = call("submit_code_animation", **animation_draft())


def test_the_critic_is_off_unless_asked_for_and_can_be_one_made_from_the_settings(monkeypatch):
    llm = Scripted()
    assert Agent(llm, region, articles, Usage()).critic is None
    monkeypatch.setattr(settings, "animation_critic", True)
    assert Agent(llm, region, articles, Usage()).critic.llm is llm  # the agent's own line to Claude, unless CRITIC_MODEL names another
    assert Agent(llm, region, articles, Usage(), critic=False).critic is None


def test_with_the_critic_off_nothing_is_read_and_nothing_is_written_down(tmp_path):
    """Off is off: no request to Claude for a reading, no record of one in the agent, the timings or the skills log."""
    library = SkillLibrary(tmp_path)
    llm = Scripted(submit_code_animation=[reply(hand_in(new_skills=[NEW]))])
    agent = Agent(llm, region, articles, Usage(), trial=Trials(), skills=library)  # the setting, which is off
    part = agent.build(Brief(request="x"), LEFT_ITEM)
    assert isinstance(part, CodeAnimation) and agent.critic is None
    assert len(llm.asked) == 1  # the hand-in itself, and no reading after it
    assert agent.critiques == [] and agent._critiques == {}
    assert not [timing for timing in agent.usage.snapshot()["timings"] if "critic" in timing["stage"] or "critic" in timing["did"]]
    assert [line["event"] for line in events(library)] == ["build_started", "hand_in", "skill_saved", "build_finished"]
    assert [skill.name for skill in library.all()] == ["beatChambers"]  # and a skill is saved as it was before there was a critic


def test_an_animation_the_critic_passes_is_accepted_after_one_reading():
    reader = Reader(right())
    agent, llm = build(reader, PLAIN)
    part = agent.build(Brief(request="x"), ANIMATION_ITEM)
    assert isinstance(part, CodeAnimation) and len(llm.asked) == 1
    assert reader.read_parts == [(ANIMATION_CODE, ANIMATION_ITEM.intent, [], [])]
    assert [(read["part"], read["hand_in"], read["outcome"]) for read in agent.critiques] == [("p3-flow", 1, "passed")]
    timing = agent.usage.snapshot()["timings"][-2]
    assert (timing["stage"], timing["did"]) == ("critic p3-flow", "critic: passed")


def test_an_animation_the_critic_finds_wrong_goes_back_with_its_reasons_once():
    reader = Reader(wrong(), wrong())
    agent, llm = build(reader, PLAIN, PLAIN)
    part = agent.build(Brief(request="x"), ANIMATION_ITEM)
    sent_back = llm.last_results("submit_code_animation")[0]["content"]
    assert sent_back.startswith("Not accepted. Fix these and hand it in again:\n- A second reader was given this animation's notes and a written record")
    assert f'- critic, step 1: {BACKWARD["problem"]} The record of the trial run says: "{BACKWARD["evidence"]}". What it should show: {BACKWARD["fix"]}' in sent_back
    # Still wrong the second time: it has been sent back as often as it may be, so it is shown as it is and that is written down.
    assert isinstance(part, CodeAnimation) and len(llm.asked) == 2
    assert [(read["hand_in"], read["outcome"], read["passed"]) for read in agent.critiques] == [(1, "sent back", False), (2, "shown anyway", False)]
    assert agent.critiques[0]["problems"][0]["evidence"] == BACKWARD["evidence"] and agent.critiques[0]["input_tokens"] == 4000


def test_how_often_the_critic_may_send_one_back_is_a_setting(monkeypatch):
    monkeypatch.setattr(settings, "critic_send_backs", 0)
    agent, llm = build(Reader(wrong()), PLAIN)
    assert agent.build(Brief(request="x"), ANIMATION_ITEM) and len(llm.asked) == 1 and agent.critiques[0]["outcome"] == "shown anyway"

    monkeypatch.setattr(settings, "critic_send_backs", 2)
    agent, llm = build(Reader(wrong(), wrong(), right()), PLAIN, PLAIN, PLAIN)
    assert agent.build(Brief(request="x"), ANIMATION_ITEM) and [read["outcome"] for read in agent.critiques] == ["sent back", "sent back", "passed"]


def test_the_critic_never_costs_a_part_its_last_hand_in(monkeypatch):
    monkeypatch.setattr(settings, "critic_send_backs", 10)
    broken = call("submit_code_animation", **{**animation_draft(), "steps": []})
    # Three hand-ins lost to other checks, and the critic finds the fourth wrong: sent back, the part would be given up on.
    reader = Reader(wrong())
    agent, llm = build(reader, *[broken] * (MAX_HAND_INS - 1), PLAIN)
    assert isinstance(agent.build(Brief(request="x"), ANIMATION_ITEM), CodeAnimation)
    assert [(read["hand_in"], read["outcome"]) for read in agent.critiques] == [(MAX_HAND_INS, "shown anyway")]
    # What fails the other checks is never read by the critic at all.
    agent, llm = build(Reader(), *[broken] * MAX_HAND_INS)
    with pytest.raises(AgentError):
        agent.build(Brief(request="x"), ANIMATION_ITEM)
    assert agent.critiques == []


def test_a_critic_that_could_not_judge_lets_the_part_through():
    agent, llm = build(Reader(None), PLAIN)
    assert isinstance(agent.build(Brief(request="x"), ANIMATION_ITEM), CodeAnimation) and len(llm.asked) == 1
    assert agent.critiques == [{"part": "p3-flow", "title": ANIMATION_ITEM.title, "hand_in": 1, "outcome": "could not judge"}]


def test_a_fix_for_the_students_browser_is_read_too():
    part = build(Reader(right()), PLAIN)[0].build(Brief(request="x"), ANIMATION_ITEM)
    reader = Reader(wrong(), right())
    agent, llm = build(reader, PLAIN, PLAIN)
    assert isinstance(agent.repair(Brief(request="x"), part, "TypeError: x is undefined"), CodeAnimation)
    assert [read["outcome"] for read in agent.critiques] == ["sent back", "passed"] and len(llm.asked) == 2


# Skills and the critic

NEW = {**SKILL_EXAMPLE}


def test_a_new_skill_is_kept_only_from_an_animation_the_critic_passed(tmp_path):
    for name, reviews, kept, why in (
        ("passed", [right()], ["beatChambers"], None),
        ("failed", [wrong(), wrong()], [], "the critic did not pass the animation it came with"),
        ("unread", [None], [], "the critic could not read the animation it came with"),
    ):
        library = SkillLibrary(tmp_path / name)
        reader = Reader(*reviews)
        agent, _ = build(reader, *[hand_in(new_skills=[NEW])] * len(reviews), library=library)
        part = agent.build(Brief(request="x"), LEFT_ITEM)
        # The animation is shown either way, carrying the skill's code.
        assert [skill.name for skill in part.skills] == ["beatChambers"]
        assert [skill.name for skill in library.all()] == kept
        assert [line["why"] for line in events(library, "skill_dropped")] == ([why] if why else [])
        assert reader.read_parts[0][2:] == (["beatChambers"], [])  # the new skill goes to the critic; nothing is on file to compare it with
        finished = events(library, "build_finished")[0]
        assert finished["saved"] == kept and finished["ok"]


def test_what_the_critic_said_is_in_the_skills_log_and_its_cost_in_the_builds(tmp_path):
    library = SkillLibrary(tmp_path)
    agent, _ = build(Reader(wrong(), right(unfounded=["It is ugly. (it quoted: nothing)"])), hand_in(new_skills=[NEW]), hand_in(new_skills=[NEW]), library=library)
    agent.build(Brief(request="x"), LEFT_ITEM)
    assert [line["event"] for line in events(library)] == ["build_started", "critic", "hand_in", "critic", "hand_in", "skill_saved", "build_finished"]
    first, second = events(library, "critic")
    assert describe(first) == f'the critic read "{LEFT_ITEM.title}" (hand-in 1): SENT BACK. Backward.\n      - step 1: {BACKWARD["problem"]}'
    assert describe(second) == f'the critic read "{LEFT_ITEM.title}" (hand-in 2): PASSED. It shows it.\n      - dropped, not in the record: It is ugly. (it quoted: nothing)'
    sent_back = events(library, "hand_in")[0]
    assert not sent_back["accepted"] and sent_back["problems"][1].startswith("critic, step 1: ")
    # The critic's requests are part of what the animation cost: 4,000 tokens in and 600 out for the first reading.
    assert events(library, "build_finished")[0]["requests"] == 4
    assert library.get("beatChambers").strikes == 0  # being sent back by the critic is held against no skill


def test_a_new_skill_the_critic_finds_does_the_job_of_one_on_file_is_not_kept(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat(name="pulseChambers"))
    reader = Reader(right(duplicates={"beatChambers": "pulseChambers"}))
    agent, _ = build(reader, hand_in(new_skills=[NEW]), library=library)
    part = agent.build(Brief(request="x"), LEFT_ITEM)
    assert reader.read_parts[0][2:] == (["beatChambers"], ["pulseChambers"])
    assert [skill.name for skill in library.all()] == ["pulseChambers"] and [skill.name for skill in part.skills] == ["beatChambers"]
    assert [line["why"] for line in events(library, "skill_dropped")] == ["the critic found it does the same job as pulseChambers, which is already kept"]


def test_the_critic_is_told_of_skills_only_when_there_is_something_to_compare():
    part = sample_animation()
    llm = Scripted(give_verdict=[verdict(), verdict(duplicate_skills=[{"new": "beatChambers", "same_as": "pulseChambers", "why": "both beat chambers"}])])
    critic = Critic(llm, trial=traced)
    critic.judge(part, region, new_skills=[beat()])
    assert "New functions handed in" not in llm.asked[0][1][0]["content"]
    review = critic.judge(part, region, new_skills=[beat()], on_file=[beat(name="pulseChambers")])
    asked = llm.asked[1][1][0]["content"]
    assert "\n\nNew functions handed in with this animation:\n  - skills.beatChambers(" in asked and "\n\nFunctions already kept:\n  - skills.pulseChambers(" in asked
    assert review.duplicates == {"beatChambers": "pulseChambers"}
