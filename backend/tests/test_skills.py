"""The skill library: what is kept, what is checked before it is, and the agent saving and reusing skills (no Claude).

The agent's replies are scripted and the trial is a stand-in, as in tests/test_agent.py;
the tests marked `needs_node` run the guide's own example through the real trial.
"""

import shutil

import pytest

from app import trial
from app.agent import Agent, AgentError, Brief, PlannedPart
from app.animation_guide import RAW_GUIDE, SKILL_EXAMPLE, SKILL_EXAMPLE_USE, SKILLS_GUIDE, guide
from app.config import Settings, settings
from app.llm import Usage
from app.session_schemas import CodeAnimation, SkillCode
from app.skills import MAX_SKILL_CHARS, Skill, SkillLibrary, called, check_new_skill, describe, example_code, get_library, listing, needed, rough_cost, written_inside
from app.trial import try_animation
from scripts import skills as command
from tests.test_agent import ANIMATION_CODE, ANIMATION_ITEM, Scripted, animation_draft, articles, call, region, reply

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (trial.FRONTEND / "node_modules" / "vite").is_dir(),
    reason="needs Node and `npm install` in frontend/",
)

BEAT = SKILL_EXAMPLE["code"]
# An animation that calls the guide's example skill.
CALLS = "const beat = skills.beatChambers(['right_atrium', 'right_ventricle']);\nreturn { enter(step) { lumen.label(step ? 'right_ventricle' : 'right_atrium'); }, update(t, dt) { beat.update(t, dt); } };"
LEFT_ITEM = PlannedPart("p4-left", "Watch: blood through the left side", "code_animation", "Follow the blood from the lungs to the body.")
THREW = 'The code failed 0.0 s into step 1: skills.beatChambers: lumen.scale: "no_such_thing" is not a structure or a group on this model'


def beat(**fields):
    return Skill(**{**SKILL_EXAMPLE, "made_for": ANIMATION_ITEM.title, "made_at": "2026-12-07T10:00:00", "uses": 1, **fields})


class Trials:
    """Stands in for running code in Node: answers with what it is told to find, and remembers the code and the skills it was given."""

    def __init__(self, *found):
        self.found = list(found)  # what each trial in turn reports; once these run out, nothing
        self.ran = []

    def __call__(self, code, seconds, tried_region, notes=None, skills=()):
        self.ran.append((code, [skill["name"] for skill in skills]))
        return self.found.pop(0) if self.found else []


def builder(library, trials=None, *hand_ins):
    """An agent with skills on, whose replies to the animation task are these hand-ins in turn."""
    llm = Scripted(submit_code_animation=[reply(step) if not isinstance(step, list) else reply(*step) for step in hand_ins])
    return Agent(llm, region, articles, Usage(), trial=trials or Trials(), skills=library), llm


def hand_in(code=CALLS, **more):
    return call("submit_code_animation", **animation_draft(code), **more)


def reads(name):
    """A call of read_skill. `call` cannot make one: its own first argument is called `name` too."""
    asked = call("read_skill")
    asked.input = {"name": name}
    return asked


def events(library, kind=None):
    return [line for line in library.events() if kind is None or line["event"] == kind]


# The store


def test_the_library_keeps_skills_in_a_file_and_counts_what_happens_to_them(tmp_path):
    library = SkillLibrary(tmp_path / "skills")
    assert library.all() == [] and library.events() == []

    library.add(beat())
    library.add(beat(name="flowThrough", uses=0))
    with pytest.raises(ValueError, match="already a skill called beatChambers"):
        library.add(beat())
    # Another reader of the same folder sees the same skills: nothing is held in memory.
    again = SkillLibrary(tmp_path / "skills")
    assert [skill.name for skill in again.all()] == ["beatChambers", "flowThrough"]
    assert again.get("beatChambers") == beat() and again.get("nothing") is None

    library.count(["beatChambers", "not_on_file"], "uses")
    library.count(["flowThrough"], "failures")
    assert [(skill.uses, skill.failures) for skill in again.all()] == [(2, 0), (0, 1)]

    library.change("flowThrough", status="retired")
    assert [skill.name for skill in again.active()] == ["beatChambers"]
    library.remove("flowThrough")
    assert [skill.name for skill in again.all()] == ["beatChambers"]
    for missing in (lambda: library.remove("flowThrough"), lambda: library.change("flowThrough", status="active")):
        with pytest.raises(KeyError):
            missing()


def test_the_log_is_one_line_per_event_and_each_reads_as_a_sentence(tmp_path):
    library = SkillLibrary(tmp_path)
    library.record("build_started", part="p1", title="Left side", library=[])
    library.record("hand_in", part="p1", number=1, accepted=False, called=["beatChambers"], new=["beatChambers"], problems=["part.code: it threw"])
    library.record("skill_failed", part="p1", skill="beatChambers", where="in the animation", error="it threw")
    library.record("skill_saved", part="p1", skill="beatChambers", inputs="(chambers)", description="Makes chambers beat.", status="active")
    library.record("skill_dropped", part="p1", skill="flowThrough", why="it failed twice")
    library.record("build_finished", part="p1", title="Left side", ok=True, hand_ins=2, seconds=41, output_tokens=12345, cost=0.5, code_chars=2100, reused=[], saved=["beatChambers"], library_after=["beatChambers"])
    library.record("build_finished", part="p2", title="Right side", ok=False, hand_ins=4, error="it never passed")

    lines = library.events()
    assert [line["event"] for line in lines] == ["build_started", "hand_in", "skill_failed", "skill_saved", "skill_dropped", "build_finished", "build_finished"]
    assert all(len(line["at"]) == 19 for line in lines)
    assert [describe(line) for line in lines] == [
        'began "Left side". Skills on file: none',
        "hand-in 1 sent back. Called: beatChambers. New: beatChambers\n      - part.code: it threw",
        "beatChambers FAILED in the animation: it threw",
        "SAVED beatChambers(chambers): Makes chambers beat.",
        "DROPPED flowThrough, not saved: it failed twice",
        'finished "Left side" in 2 hand-ins, 41 s, 12,345 tokens out, about $0.50, 2,100 characters of code. REUSED: none. ADDED: beatChambers. Skills on file now: beatChambers',
        'gave up on "Right side" after 4 hand-ins: it never passed',
    ]


def test_a_rough_cost_is_worked_out_from_the_tokens_of_each_request():
    # 10,000 in, half of it from the cache, and 20,000 out.
    assert rough_cost([{"input_tokens": 10_000, "cached_share": 0.5, "output_tokens": 20_000}]) == pytest.approx(0.02 + 0.001 + 0.40)
    assert rough_cost([]) == 0


# Reading code


def test_the_skills_code_calls_are_found_by_name_and_through_one_another():
    code = "const a = skills.flowThrough(x); // skills.notThis\n/* skills.norThis */ skills.beatChambers(y); skills.flowThrough(z); myskills.other(); this.skills.own();"
    assert called(code) == ["flowThrough", "beatChambers"]
    sources = {"flowThrough": "function (s) { return skills.pathAlong(s); }", "pathAlong": "function (s) { return s; }", "beatChambers": BEAT}
    assert needed("skills.flowThrough(a); skills.missing(b);", sources) == (["flowThrough", "pathAlong"], ["missing"])
    # Two that call each other end.
    assert needed("skills.a()", {"a": "() => skills.b()", "b": "() => skills.a()"}) == (["a", "b"], [])


def test_a_structure_written_inside_a_skill_is_found_and_one_in_a_comment_is_not():
    code = 'function (stops) { // such as "right_atrium"\n  lumen.tint("left_ventricle", 1); lumen.centerline(`right_coronary_artery.0`); return lumen.center(stops[0]); }'
    assert written_inside(code, region) == ["left_ventricle", "right_coronary_artery.0"]
    assert written_inside(BEAT, region) == []


# What is checked before a skill is kept


def test_the_example_in_the_guide_is_a_skill_that_passes_and_the_guide_holds_it():
    skill, problems = check_new_skill(SKILL_EXAMPLE, "part.new_skills[0]", region, [])
    assert problems == [] and skill == Skill(**SKILL_EXAMPLE)
    assert skill.signature() == "skills.beatChambers(chambers, { period = 1.6, amount = 0.08 })"
    assert BEAT in SKILLS_GUIDE and SKILL_EXAMPLE_USE in SKILLS_GUIDE and "### Saving a skill" in SKILLS_GUIDE
    assert "at most 500 characters" in SKILLS_GUIDE and "__" not in SKILLS_GUIDE  # every limit that is checked is stated
    assert guide(skills=True) == SKILLS_GUIDE and "skills" not in RAW_GUIDE
    # It is the guide without `kit` with skills added: the agent builds its own helpers.
    assert "kit." not in SKILLS_GUIDE and "## `kit`" not in SKILLS_GUIDE
    assert [line for line in SKILLS_GUIDE.splitlines() if line.startswith("## ") and line != "## `skills`"] == [line for line in RAW_GUIDE.splitlines() if line.startswith("## ")]


@pytest.mark.parametrize(
    "change, said",
    [
        ({"name": "beat_chambers"}, "name: must be a camelCase name"),
        ({"name": "lumen"}, "name: must be a camelCase name"),
        ({"name": "flowThrough"}, "name: there is already a skill called flowThrough"),
        ({"description": ""}, "description: one or two sentences"),
        ({"description": "x" * 501}, "description: one or two sentences, at most 500 characters"),
        ({"inputs": "chambers"}, "inputs: the argument list as it is called, in brackets"),
        ({"code": "const period = 1; lumen.scale([], period);"}, "code: must be one function expression"),
        ({"code": "function () { return 1; } //" + "x" * MAX_SKILL_CHARS}, "characters ("),
        ({"code": "function (ids) { return fetch('/x'); }"}, "code: uses fetch, which a skill may not"),
        ({"code": 'function (amount) { lumen.scale("left_ventricle", amount); }'}, "code: names left_ventricle inside it. A skill takes its structures as inputs"),
        ({"code": 'function (id) { lumen.note("The ventricle squeezes", id); }'}, "code: writes a caption of its own with lumen.note"),
        ({"examples": ['["left_ventricle"]']}, "examples: give 2 to 3 different argument lists"),
        ({"examples": ['["left_ventricle"]', '["left_ventricle"]']}, "examples: give 2 to 3 different argument lists"),
        ({"examples": ['["left_ventricle"]', "window.location"]}, "examples[1]: an argument list of at most"),
    ],
)
def test_a_skill_that_breaks_a_rule_is_refused_with_the_reason(change, said):
    skill, problems = check_new_skill({**SKILL_EXAMPLE, **change}, "part.new_skills[0]", region, ["flowThrough"])
    assert skill is None
    assert len(problems) == 1 and problems[0].startswith("part.new_skills[0].") and said in problems[0], problems


def test_a_caption_passed_in_is_allowed_and_something_that_is_no_skill_is_refused():
    passed = {**SKILL_EXAMPLE, "code": "function (id, caption) { lumen.note(caption, id); }"}
    assert check_new_skill(passed, "s", region, [])[1] == []
    assert check_new_skill("beatChambers", "s", region, []) == (None, ["s: must be an object with name, description, inputs, code and examples"])


def test_the_agent_is_shown_each_skill_as_one_line_and_told_when_there_are_none():
    assert "None yet: this is the first animation written with skills" in listing([])
    shown = listing([beat(), beat(name="flowThrough", inputs="(stops)", description="Sends dots along the stops.", uses=3)])
    assert "- `skills.beatChambers(chambers, { period = 1.6, amount = 0.08 })`: Makes chambers beat" in shown and "(used in 1 animation)" in shown
    assert "- `skills.flowThrough(stops)`: Sends dots along the stops. (used in 3 animations)" in shown
    assert BEAT not in shown  # the code is read with read_skill, when it is wanted


@needs_node
def test_the_guides_example_runs_in_an_animation_and_alone_on_each_of_its_examples():
    skill = Skill(**SKILL_EXAMPLE)
    carried = [{"name": skill.name, "code": skill.code}]
    assert try_animation(SKILL_EXAMPLE_USE, [5, 5], region, skills=carried) == []
    for example in skill.examples:
        assert try_animation(example_code(skill, example), [3], region, skills=carried) == []
    # What goes wrong inside a skill is reported with its name, which is how a failure is counted against it.
    assert try_animation(example_code(skill, '["no_such_thing"]'), [3], region, skills=carried) == [THREW]
    # Without the skill's code the animation that calls it cannot run.
    assert "beatChambers" in try_animation(SKILL_EXAMPLE_USE, [5, 5], region)[0]


# The agent, saving and reusing


def test_skills_are_a_setting_that_is_off_by_default_and_turns_kit_off(monkeypatch, tmp_path):
    assert Settings(_env_file=None).animation_skills is False
    monkeypatch.setenv("ANIMATION_SKILLS", "true")
    assert Settings(_env_file=None).animation_skills is True

    plain = Agent(Scripted(), region, articles, Usage())
    assert plain.skills is None and "## `skills`" not in plain.animation_guide
    monkeypatch.setattr(settings, "animation_skills", True)
    monkeypatch.setattr(settings, "skills_dir", tmp_path / "from-the-settings")
    get_library.cache_clear()
    on = Agent(Scripted(), region, articles, Usage(), animation_kit=True)
    assert on.skills is get_library() and on.skills.directory == tmp_path / "from-the-settings"
    assert on.animation_kit is False and on.animation_guide == SKILLS_GUIDE
    # A call can still say otherwise, as the evaluation's other arms do.
    assert Agent(Scripted(), region, articles, Usage(), skills=False).skills is None


def test_a_new_skill_is_tried_on_its_examples_and_saved_with_the_animation_that_used_it(tmp_path):
    library, trials = SkillLibrary(tmp_path), Trials()
    agent, llm = builder(library, trials, hand_in(new_skills=[SKILL_EXAMPLE]))
    part = agent.build(Brief(request="x"), ANIMATION_ITEM)

    # The part carries the code of the skill it calls, so it plays wherever it is opened.
    assert isinstance(part, CodeAnimation) and part.code == CALLS
    assert [(skill.name, skill.code) for skill in part.skills] == [("beatChambers", BEAT)]
    # The animation was run with the skill, then the skill alone on each of its examples.
    assert [names for _, names in trials.ran] == [["beatChambers"]] * 3
    assert trials.ran[0][0] == CALLS
    assert [code.splitlines()[0] for code, _ in trials.ran[1:]] == [f"const made = skills.beatChambers({example});" for example in SKILL_EXAMPLE["examples"]]

    saved = library.get("beatChambers")
    assert (saved.status, saved.uses, saved.failures, saved.made_for, saved.code) == ("active", 1, 0, ANIMATION_ITEM.title, BEAT)
    # It was told how skills work and that there were none, and offered the tools for them.
    task = llm.asked[0][1][0]["content"]
    assert "## `skills`" in task and "None yet: this is the first animation written with skills" in task and "## `kit`" not in task
    assert "read_skill" in [tool["name"] for tool in llm.tools[0]] and "new_skills" in llm.tools[0][-1]["input_schema"]["properties"]

    assert [line["event"] for line in events(library)] == ["build_started", "hand_in", "skill_saved", "build_finished"]
    started, handed, kept, finished = events(library)
    assert (started["title"], started["library"]) == (ANIMATION_ITEM.title, [])
    assert (handed["number"], handed["accepted"], handed["called"], handed["new"]) == (1, True, ["beatChambers"], ["beatChambers"])
    assert (kept["skill"], kept["status"], kept["examples"]) == ("beatChambers", "active", SKILL_EXAMPLE["examples"])
    assert (finished["ok"], finished["hand_ins"], finished["reused"], finished["saved"]) == (True, 1, [], ["beatChambers"])
    assert (finished["library_before"], finished["library_after"]) == ([], ["beatChambers"])
    assert (finished["requests"], finished["output_tokens"], finished["code_chars"], finished["skill_chars"]) == (1, 200, len(CALLS), len(BEAT))
    assert finished["cost"] > 0


def test_a_later_animation_reads_a_saved_skill_calls_it_and_carries_its_code(tmp_path):
    library, trials = SkillLibrary(tmp_path), Trials()
    library.add(beat())
    agent, llm = builder(library, trials, reads("skills.beatChambers"), hand_in())
    part = agent.build(Brief(request="x"), LEFT_ITEM)

    assert [(skill.name, skill.code) for skill in part.skills] == [("beatChambers", BEAT)]
    assert trials.ran == [(CALLS, ["beatChambers"])]  # nothing new, so no examples to run
    assert "- `skills.beatChambers(chambers, { period = 1.6, amount = 0.08 })`" in llm.asked[0][1][0]["content"]
    read = llm.asked[1][1][-1]["content"][0]["content"]
    assert '"code": "function (chambers, options = {})' in read and '"written_for": "Watch: blood through the right side"' in read

    assert library.get("beatChambers").uses == 2 and [skill.name for skill in library.all()] == ["beatChambers"]
    assert [line["event"] for line in events(library)] == ["build_started", "skill_read", "hand_in", "build_finished"]
    finished = events(library, "build_finished")[0]
    assert (finished["reused"], finished["saved"], finished["library_before"], finished["library_after"]) == (["beatChambers"], [], ["beatChambers"], ["beatChambers"])
    assert finished["requests"] == 2
    assert 'REUSED: beatChambers. ADDED: none.' in describe(finished)


def test_reading_a_skill_that_is_not_there_is_answered_not_raised(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat(status="retired"))
    agent, llm = builder(library, None, [reads("flowThrough"), reads("beatChambers")], hand_in(ANIMATION_CODE))
    agent.build(Brief(request="x"), LEFT_ITEM)
    answers = llm.asked[1][1][-1]["content"]
    assert [answer.get("is_error") for answer in answers] == [True, True]
    assert "'flowThrough' is not one of your skills. They are: none yet." in answers[0]["content"]
    assert events(library, "skill_read") == []


def test_calling_a_skill_that_does_not_exist_or_handing_one_in_unused_is_sent_back(tmp_path):
    library = SkillLibrary(tmp_path)
    unused = hand_in(ANIMATION_CODE, new_skills=[SKILL_EXAMPLE])
    agent, llm = builder(library, None, hand_in(), unused, hand_in(new_skills=[SKILL_EXAMPLE]))
    agent.build(Brief(request="x"), ANIMATION_ITEM)

    first, second = [[*message["content"]][0]["content"] for _, messages in llm.asked[1:] for message in messages[-1:]]
    assert "part.code: calls skills.beatChambers, and there is no such skill. Your skills are: none yet." in first
    assert "part.new_skills[0]: the animation's code never calls skills.beatChambers" in second
    handed = events(library, "hand_in")
    assert [(line["accepted"], line["new"]) for line in handed] == [(False, []), (False, ["beatChambers"]), (True, ["beatChambers"])]
    assert "there is no such skill" in handed[0]["problems"][0]
    assert events(library, "build_finished")[0]["hand_ins"] == 3 and library.get("beatChambers").uses == 1


def test_a_skill_that_breaks_a_rule_is_sent_back_with_the_animation_and_nothing_is_saved(tmp_path):
    library = SkillLibrary(tmp_path)
    inside = {**SKILL_EXAMPLE, "code": BEAT.replace("lumen.scale(chambers,", 'lumen.scale("left_ventricle",')}
    agent, llm = builder(library, None, *[hand_in(new_skills=[inside])] * 4)
    with pytest.raises(AgentError):
        agent.build(Brief(request="x"), ANIMATION_ITEM)
    sent_back = llm.last_results("submit_code_animation")[0]["content"]
    assert "part.new_skills[0].code: names left_ventricle inside it" in sent_back
    assert "there is no such skill" not in sent_back  # said once, where it is wrong
    assert library.all() == []
    finished = events(library, "build_finished")[0]
    assert (finished["ok"], finished["hand_ins"], finished["saved"], finished["library_after"]) == (False, 4, [], [])
    assert describe(finished).startswith('gave up on "Watch: blood through the right side" after 4 hand-ins')


def test_a_saved_skill_that_throws_in_a_trial_has_the_failure_counted_against_it(tmp_path):
    library, trials = SkillLibrary(tmp_path), Trials([THREW])
    library.add(beat())
    agent, llm = builder(library, trials, hand_in(), hand_in())
    agent.build(Brief(request="x"), LEFT_ITEM)

    assert f"part.code: {THREW}" in llm.last_results("submit_code_animation")[0]["content"]
    assert (library.get("beatChambers").failures, library.get("beatChambers").uses) == (1, 2)
    failed = events(library, "skill_failed")
    assert [(line["skill"], line["where"], line["on_file"]) for line in failed] == [("beatChambers", "in the animation", True)]
    assert describe(failed[0]).startswith("beatChambers FAILED in the animation: part.code: The code failed 0.0 s into step 1")


def test_a_new_skill_that_fails_an_example_is_sent_back_once_then_left_out(tmp_path):
    library = SkillLibrary(tmp_path)
    # Each hand-in: the animation runs, the first example throws, the second runs.
    trials = Trials([], [THREW], [], [], [THREW], [])
    agent, llm = builder(library, trials, *[hand_in(new_skills=[SKILL_EXAMPLE])] * 2)
    part = agent.build(Brief(request="x"), ANIMATION_ITEM)

    sent_back = llm.last_results("submit_code_animation")[0]["content"]
    assert f'part.new_skills[0].examples[0], skills.beatChambers(["left_ventricle"]): {THREW}' in sent_back
    assert "The animation itself ran. Fix the skills above so they work on these inputs too" in sent_back
    # The second time the animation is let through with the skill's code in it, and the skill is not kept for others.
    assert [skill.name for skill in part.skills] == ["beatChambers"] and library.all() == []
    assert [line["event"] for line in events(library)] == ["build_started", "hand_in", "skill_failed", "skill_failed", "skill_dropped", "hand_in", "build_finished"]
    assert {line["where"] for line in events(library, "skill_failed")} == {"on one of its examples"}
    assert "failed on its examples a second time" in events(library, "skill_dropped")[0]["why"]
    assert events(library, "build_finished")[0]["saved"] == []


def test_a_skill_that_could_not_be_tried_is_kept_as_an_untried_animation_is(tmp_path):
    library = SkillLibrary(tmp_path)
    agent, _ = builder(library, Trials(None, None, None), hand_in(new_skills=[SKILL_EXAMPLE]))  # no Node on this machine
    agent.build(Brief(request="x"), ANIMATION_ITEM)
    assert [skill.name for skill in library.active()] == ["beatChambers"]


def test_a_skill_is_offered_to_the_next_animation_as_soon_as_it_is_saved_with_no_one_approving_it(tmp_path):
    library = SkillLibrary(tmp_path)
    builder(library, None, hand_in(new_skills=[SKILL_EXAMPLE]))[0].build(Brief(request="x"), ANIMATION_ITEM)
    assert library.get("beatChambers").status == "active"
    later, llm = builder(library, None, hand_in())
    later.build(Brief(request="x"), LEFT_ITEM)
    assert "- `skills.beatChambers(" in llm.asked[0][1][0]["content"]


def test_a_retired_skill_is_not_shown_cannot_be_called_and_keeps_its_name(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat(status="retired"))
    agent, llm = builder(library, None, hand_in(), hand_in(new_skills=[SKILL_EXAMPLE]), hand_in(ANIMATION_CODE))
    agent.build(Brief(request="x"), LEFT_ITEM)
    assert "None yet" in llm.asked[0][1][0]["content"]
    assert "there is no such skill" in llm.asked[1][1][-1]["content"][0]["content"]
    assert "there is already a skill called beatChambers" in llm.asked[2][1][-1]["content"][0]["content"]


def test_a_repair_is_shown_the_skills_the_code_calls_and_saves_nothing(tmp_path):
    library, trials = SkillLibrary(tmp_path), Trials()
    library.add(beat())
    agent, _ = builder(library, trials, hand_in())
    part = agent.build(Brief(request="x"), LEFT_ITEM)

    # The fix works around the skill with one of its own, which the part then carries; it is not kept for others.
    llm = Scripted(submit_code_animation=[reply(hand_in(CALLS.replace("beatChambers", "beatAgain"), new_skills=[{**SKILL_EXAMPLE, "name": "beatAgain"}]))])
    fixer = Agent(llm, region, articles, Usage(), trial=trials, skills=library)
    fixed = fixer.repair(Brief(request="x"), part, "skills.beatChambers: lumen.scale: scale must be a number")
    task = llm.asked[0][1][0]["content"]
    assert f"`skills.beatChambers`, which it calls:\n\n```js\n{BEAT}\n```" in task
    assert "- `skills.beatChambers(" in task and "This is a repair: no skill is saved or changed by it" in task
    assert [skill.name for skill in fixed.skills] == ["beatAgain"]
    assert [skill.name for skill in library.all()] == ["beatChambers"] and library.get("beatChambers").uses == 2
    # The repair itself writes nothing; what stopped in the browser is written down before it (below).
    assert [line["event"] for line in events(library)] == ["build_started", "hand_in", "build_finished", "browser_error", "skill_failed", "skill_strike"]


# Failing after it was saved: failures, strikes, and retiring with nobody's say-so

WITHOUT = hand_in(ANIMATION_CODE)  # an animation that calls no skill


def test_a_throw_the_agent_cured_by_calling_the_skill_differently_is_a_failure_and_no_strike(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat())
    builder(library, Trials([THREW]), hand_in(), hand_in())[0].build(Brief(request="x"), LEFT_ITEM)
    kept = library.get("beatChambers")
    assert (kept.failures, kept.strikes, kept.status) == (1, 0, "active") and events(library, "skill_strike") == []


def test_a_skill_the_agent_gave_up_calling_gets_a_strike_and_two_retire_it(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat())
    builder(library, Trials([THREW]), hand_in(), WITHOUT)[0].build(Brief(request="x"), LEFT_ITEM)
    kept = library.get("beatChambers")
    assert (kept.failures, kept.strikes, kept.status) == (1, 1, "active")
    strike = events(library, "skill_strike")[0]
    assert (strike["skill"], strike["strikes"], strike["retire_after"]) == ("beatChambers", 1, 2)
    assert describe(strike) == "strike 1 of 2 against beatChambers: it threw in a trial, and the animation was finished without it"
    assert events(library, "build_finished")[0]["library_after"] == ["beatChambers"]

    builder(library, Trials([THREW]), hand_in(), WITHOUT)[0].build(Brief(request="x"), ANIMATION_ITEM)
    kept = library.get("beatChambers")
    assert (kept.failures, kept.strikes, kept.status) == (2, 2, "retired") and library.active() == []
    assert [line["event"] for line in events(library)[-4:]] == ["hand_in", "skill_strike", "skill_retired", "build_finished"]
    assert describe(events(library, "skill_retired")[0]) == "RETIRED beatChambers after 2 strikes: no longer offered or callable"
    assert events(library, "build_finished")[-1]["library_after"] == []
    # The next animation is not offered it, and cannot call it.
    later, llm = builder(library, None, hand_in(), WITHOUT)
    later.build(Brief(request="x"), LEFT_ITEM)
    assert "None yet" in llm.asked[0][1][0]["content"] and "there is no such skill" in llm.asked[1][1][-1]["content"][0]["content"]


def test_an_animation_given_up_on_strikes_a_skill_only_if_it_was_still_throwing(tmp_path):
    still, cured = SkillLibrary(tmp_path / "still"), SkillLibrary(tmp_path / "cured")
    for library in (still, cured):
        library.add(beat())
    with pytest.raises(AgentError):
        builder(still, Trials(*[[THREW]] * 4), *[hand_in()] * 4)[0].build(Brief(request="x"), LEFT_ITEM)
    assert (still.get("beatChambers").failures, still.get("beatChambers").strikes) == (4, 1)
    assert "given up on with it still throwing" in events(still, "skill_strike")[0]["why"]

    # It threw once; what the build failed on in the end was something else, so the skill is not blamed for that.
    nothing = hand_in(CALLS.replace("beatChambers", "noSuchSkill"))
    with pytest.raises(AgentError):
        builder(cured, Trials([THREW]), hand_in(), nothing, nothing, nothing)[0].build(Brief(request="x"), LEFT_ITEM)
    assert (cured.get("beatChambers").failures, cured.get("beatChambers").strikes) == (1, 0)


def test_a_saved_skill_that_throws_in_a_students_browser_gets_a_strike_and_the_second_retires_it(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat())
    part = builder(library, None, hand_in())[0].build(Brief(request="x"), LEFT_ITEM)
    error = "skills.beatChambers: Cannot read properties of undefined (reading 'x')"

    def repair():
        llm = Scripted(submit_code_animation=[reply(WITHOUT)])
        Agent(llm, region, articles, Usage(), trial=Trials(), skills=library).repair(Brief(request="x"), part, error)
        return llm.asked[0][1][0]["content"]

    task = repair()
    kept = library.get("beatChambers")
    assert (kept.failures, kept.strikes, kept.status) == (1, 1, "active")
    assert "- `skills.beatChambers(" in task and "can no longer be called" not in task
    stopped, failed, strike = events(library)[-3:]
    assert (stopped["event"], stopped["part"], stopped["blamed"], stopped["called"]) == ("browser_error", part.id, "beatChambers", ["beatChambers"])
    assert (failed["event"], failed["where"], failed["on_file"]) == ("skill_failed", "in a student's browser", True)
    assert describe(strike) == "strike 1 of 2 against beatChambers: it threw in a student's browser, after passing its trial"
    assert describe(stopped) == f"\"{part.title}\" stopped in a student's browser: {error}\n      Thrown inside beatChambers."

    # A second student's browser: the skill is retired before the agent is asked for the fix, and told so.
    task = repair()
    kept = library.get("beatChambers")
    assert (kept.failures, kept.strikes, kept.status) == (2, 2, "retired")
    assert "- `skills.beatChambers(" not in task and "`skills.beatChambers` has failed too often and can no longer be called" in task
    assert f"`skills.beatChambers`, which it calls:\n\n```js\n{BEAT}\n```" in task  # still shown: the animation carries it
    assert [line["event"] for line in events(library)[-4:]] == ["browser_error", "skill_failed", "skill_strike", "skill_retired"]
    # A third: there is no active skill left to blame.
    repair()
    assert (library.get("beatChambers").failures, library.get("beatChambers").strikes) == (2, 2)
    assert events(library)[-1]["on_file"] is False


def test_a_browser_error_that_names_no_saved_skill_is_held_against_the_animation_alone(tmp_path):
    library = SkillLibrary(tmp_path)
    library.add(beat())
    part = builder(library, None, hand_in())[0].build(Brief(request="x"), LEFT_ITEM)

    def stopped_with(error, stopped=part):
        Agent(Scripted(submit_code_animation=[reply(WITHOUT)]), region, articles, Usage(), trial=Trials(), skills=library).repair(Brief(request="x"), stopped, error)
        return events(library)

    # Thrown by the animation's own code: no skill is named.
    lines = stopped_with('lumen.tint: "spleen" is not a structure or a group on this model')
    assert (lines[-1]["event"], lines[-1]["blamed"]) == ("browser_error", None)
    assert describe(lines[-1]).endswith("No saved skill is named in it, so none is blamed.")
    # A skill is named that the animation does not carry.
    assert stopped_with("skills.flowThrough: it threw")[-1]["event"] == "browser_error"
    # The animation carries a skill by that name which is not the one on file: its own, never saved.
    own = part.model_copy(update={"skills": [SkillCode(name="beatChambers", code="function () { return {}; }")]})
    lines = stopped_with("skills.beatChambers: it threw", own)
    assert [(line["event"], line.get("blamed"), line.get("on_file")) for line in lines[-2:]] == [("browser_error", None, None), ("skill_failed", None, False)]

    kept = library.get("beatChambers")
    assert (kept.failures, kept.strikes, kept.status) == (0, 0, "active") and events(library, "skill_strike") == []


def test_how_many_strikes_retire_a_skill_is_a_setting_and_none_can_be_asked_for(tmp_path, monkeypatch):
    assert Settings(_env_file=None).skill_retire_after == 2
    library = SkillLibrary(tmp_path)
    library.add(beat())
    assert library.strike("nothing", "x") is None
    monkeypatch.setattr(settings, "skill_retire_after", 0)
    for _ in range(3):
        library.strike("beatChambers", "x")
    assert (library.get("beatChambers").strikes, library.get("beatChambers").status) == (3, "active")
    assert describe(events(library, "skill_strike")[-1]) == "strike 3 against beatChambers: x"
    monkeypatch.setattr(settings, "skill_retire_after", 4)
    assert library.strike("beatChambers", "x").status == "retired"
    assert library.strike("beatChambers", "x") is None  # a retired skill is past blaming


def test_with_skills_off_an_animation_carries_none_and_new_ones_are_ignored():
    trials = Trials()
    llm = Scripted(submit_code_animation=[reply(hand_in(ANIMATION_CODE, new_skills=[SKILL_EXAMPLE]))])
    part = Agent(llm, region, articles, Usage(), trial=trials, skills=False).build(Brief(request="x"), ANIMATION_ITEM)
    assert part.skills == [] and trials.ran == [(ANIMATION_CODE, [])]
    # Written without the field, as every part was before there were skills; one that calls some is written with them.
    assert "skills" not in part.model_dump() and CodeAnimation.model_validate(part.model_dump()) == part
    carrying = part.model_copy(update={"skills": [SkillCode(name="beatChambers", code=BEAT)]})
    assert carrying.model_dump(mode="json")["skills"] == [{"name": "beatChambers", "code": BEAT}]
    assert CodeAnimation.model_validate(carrying.model_dump(mode="json")) == carrying
    assert "read_skill" not in [tool["name"] for tool in llm.tools[0]] and "new_skills" not in llm.tools[0][-1]["input_schema"]["properties"]


# The command that reads it back


def test_the_command_shows_the_library_the_log_and_a_line_per_animation(tmp_path, capsys):
    def said(*args):
        assert command.main(["--dir", str(tmp_path), *args]) == 0
        return capsys.readouterr().out

    assert "No skills on file yet" in said() and "Nothing has happened yet" in said("log") and "No animation has been finished" in said("summary")

    library = SkillLibrary(tmp_path)
    builder(library, None, hand_in(new_skills=[SKILL_EXAMPLE]))[0].build(Brief(request="x"), ANIMATION_ITEM)
    builder(library, None, hand_in())[0].build(Brief(request="x"), LEFT_ITEM)
    capsys.readouterr()

    listed = said("list")
    assert "1 skill in" in listed and "skills.beatChambers(chambers, { period = 1.6, amount = 0.08 })" in listed and "used in 2 animations, failed 0 times, 0 strikes" in listed
    shown = said("show", "beatChambers")
    assert BEAT in shown and 'skills.beatChambers(["left_ventricle"])' in shown

    told = said("log")
    assert 'began "Watch: blood through the right side". Skills on file: none' in told and "SAVED beatChambers" in told
    assert 'began "Watch: blood through the left side". Skills on file: beatChambers' in told and "REUSED: beatChambers. ADDED: none." in told
    last = said("log", "--last", "1")
    assert "blood through the left side" in last and "blood through the right side" not in last

    table = said("summary").splitlines()
    assert table[1].split()[:5] == ["1", "0", "0", "1", "1"] and table[1].endswith("Watch: blood through the right side")
    assert "added:  beatChambers" in table[2]
    assert table[3].split()[:5] == ["2", "1", "1", "0", "1"] and "reused: beatChambers" in table[4]

    assert "Retired beatChambers." in said("retire", "beatChambers") and library.active() == []
    assert "[retired]" in said("list")
    assert "Removed beatChambers." in said("remove", "beatChambers") and library.all() == []
    assert command.main(["--dir", str(tmp_path), "show", "beatChambers"]) == 1 and command.main(["--dir", str(tmp_path), "remove", "beatChambers"]) == 1
    assert [line["event"] for line in library.events()[-2:]] == ["retired", "removed"]

    # Emptying it asks to be told twice, and keeps what there was beside it.
    assert command.main(["--dir", str(tmp_path), "reset"]) == 1 and library.events()
    said("reset", "--yes")
    assert library.all() == [] and library.events() == []
    assert len(list(tmp_path.glob("log-*.jsonl"))) == 1 and len(list(tmp_path.glob("library-*.json"))) == 1
