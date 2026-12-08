"""The two animation guides, the setting that picks one, and the evaluation that compares them and the skills arm (no Claude, no Node)."""

import json

import pytest

from app.agent import Agent, Brief
from app.animation_guide import EXAMPLE, GUIDE, KIT_SECTION, RAW_EXAMPLE, RAW_GUIDE, SKILL_EXAMPLE, guide
from app.config import Settings
from app.llm import LLMError, Usage
from app.skills import SkillLibrary
from evaluation import animations
from tests.test_agent import ANIMATION_CODE, ANIMATION_ITEM, Scripted, Trials, animation_draft, articles, call, region, reply
from tests.test_skills import BEAT, CALLS, beat, hand_in
from tests.test_skills import Trials as SkillTrials  # a stand-in for the trial that is handed skills too

KIT_CODE = "const r = kit.route(['right_atrium', 'right_ventricle']); // kit.stream(r) is not called\nreturn { enter(step) { lumen.label(step ? 'right_ventricle' : 'right_atrium'); }, update() { kit.heartbeat(1); } };"


def test_the_guide_with_kit_teaches_it_and_the_raw_guide_never_mentions_it():
    assert guide() == GUIDE and guide(kit=False) == RAW_GUIDE
    assert KIT_SECTION in GUIDE and EXAMPLE in GUIDE and "kit.route(stops)" in GUIDE
    assert RAW_EXAMPLE in RAW_GUIDE and EXAMPLE not in RAW_GUIDE
    assert "kit" not in RAW_GUIDE
    # Both are whole guides: the same sections, in the same order, around what differs.
    headings = [line for line in RAW_GUIDE.splitlines() if line.startswith("## ")]
    assert [line for line in GUIDE.splitlines() if line.startswith("## ") and line != "## `kit`"] == headings


def test_the_setting_teaches_kit_unless_turned_off(monkeypatch):
    assert Settings(_env_file=None).animation_kit is True
    monkeypatch.setenv("ANIMATION_KIT", "false")
    assert Settings(_env_file=None).animation_kit is False


def test_an_agent_told_not_to_use_kit_gets_the_raw_guide_and_messages_without_it():
    for kit, guide_text in ((True, GUIDE), (False, RAW_GUIDE)):
        llm = Scripted(submit_code_animation=[reply(call("submit_code_animation", **animation_draft(code="const page = window; return {};"))), reply(call("submit_code_animation", **animation_draft()))])
        agent = Agent(llm, region, articles, Usage(), trial=Trials(), animation_kit=kit)
        agent.build(Brief(request="x"), ANIMATION_ITEM)
        task = llm.asked[0][1][0]["content"]
        assert task.endswith(guide_text)
        refused = json.dumps(llm.last_results("submit_code_animation"))
        assert "uses window" in refused and ("`kit`" in refused) is kit


def test_kit_calls_are_counted_from_the_code_and_not_its_comments():
    assert animations.uses_kit(KIT_CODE) == 2
    assert animations.uses_kit(ANIMATION_CODE) == 0
    assert animations.uses_kit("const mykit = 1; toolkit.route(); /* kit.route */") == 0


def test_builds_are_interleaved_so_both_arms_see_the_same_conditions():
    topics = [{"id": "a"}, {"id": "b"}]
    order = [(topic["id"], arm, repeat) for topic, arm, repeat in animations.jobs(topics, ["kit", "raw"], 2)]
    assert order[:4] == [("a", "kit", 1), ("a", "raw", 1), ("b", "kit", 1), ("b", "raw", 1)]
    assert len(order) == 8 and order[-1] == ("b", "raw", 2)


def test_every_topic_names_what_to_animate_and_why():
    topics = animations.load_topics()
    assert len({topic["id"] for topic in topics}) == len(topics) >= 6
    assert all(topic["title"] and topic["intent"] and topic["tests"] for topic in topics)
    assert animations.PILOT_TOPIC in {topic["id"] for topic in topics}


def test_nothing_is_built_without_allow_spend(tmp_path, capsys):
    def never(kit, usage):
        raise AssertionError("no agent should be made")

    assert animations.main(["--pilot"], make_agent=never, runs_dir=tmp_path) == 1
    assert "4 animations to build" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def test_a_pilot_builds_both_arms_records_each_build_and_reports_them(tmp_path):
    # The first kit build fails its trial once; every other build passes on the first hand-in.
    drafts = [animation_draft(code=KIT_CODE), animation_draft(code=KIT_CODE), animation_draft(), animation_draft(code=KIT_CODE), animation_draft()]
    llm = Scripted(submit_code_animation=[reply(call("submit_code_animation", **draft)) for draft in drafts])
    trials = Trials(["The code failed on entering step 2: kit.route: \"right_atrum\" is not a structure on this model"])
    told = []

    def make_agent(kit, usage):
        told.append(kit)
        return Agent(llm, region, articles, usage, trial=trials, animation_kit=kit)

    retried = []

    def retrial(part):
        retried.append(part["id"])
        return {"problems": [], "unshown": [{"step": 1}]}

    assert animations.main(["--pilot", "--allow-spend"], make_agent=make_agent, retrial=retrial, runs_dir=tmp_path) == 0
    (folder,) = tmp_path.iterdir()
    builds = [json.loads(line) for line in (folder / "builds.jsonl").read_text().splitlines()]
    assert [(b["topic"], b["arm"], b["repeat"]) for b in builds] == [("left-heart", "kit", 1), ("left-heart", "raw", 1), ("left-heart", "kit", 2), ("left-heart", "raw", 2)]
    assert told == [True, True, False, True, False]  # the first is made only to read the model's name
    first = builds[0]
    assert (first["ok"], first["hand_ins"], first["first_try"], first["code_sent_back"], first["kit_calls"]) == (True, 2, False, 1, 2)
    assert all(b["ok"] and b["first_try"] and b["hand_ins"] == 1 for b in builds[1:])
    assert [b["kit_calls"] for b in builds[1:]] == [0, 2, 0]
    assert first["cost"] > 0 and first["output_tokens"] == 400 and first["unshown_steps"] == 1 and first["retrial_problems"] == []
    assert retried == ["p1-animation"] * 4
    assert sorted(path.name for path in folder.glob("left-heart-*.json")) == ["left-heart-kit-1.json", "left-heart-kit-2.json", "left-heart-raw-1.json", "left-heart-raw-2.json"]
    assert json.loads((folder / "left-heart-raw-1.json").read_text())["parts"][0]["code"] == ANIMATION_CODE
    meta = json.loads((folder / "meta.json").read_text())
    assert (meta["topics"], meta["arms"], meta["repeats"]) == (["left-heart"], ["kit", "raw"], 2)

    written = (folder / "report.md").read_text()
    assert "| | kit | raw |" in written
    assert "| Passed the trial on the first hand-in | 1/2 | 2/2 |" in written
    assert "| Hand-ins sent back for the code (all) | 1 | 0 |" in written
    assert "| Finished builds that call `kit` | 2/2 | 0/2 |" in written
    assert "| left-heart | 2/2 done, 1 first try" in written
    # The report can be written again from the files alone.
    (folder / "report.md").unlink()
    assert animations.main(["--report", str(folder)]) == 0
    assert (folder / "report.md").read_text() == written


def test_a_build_given_up_on_is_recorded_and_reported(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    line = {
        "topic": "valves-beat", "arm": "raw", "repeat": 1, "ok": False, "error": "given up: part.code: TypeError", "seconds": 90.0, "claude_calls": 6,
        "input_tokens": 1, "output_tokens": 1, "cache_read_tokens": 0, "cache_write_tokens": 0, "cost": 0.5, "hand_ins": 3, "first_try": False,
        "sent_back": 3, "code_sent_back": 3, "code_chars": None, "steps": None, "kit_calls": None, "retrial_problems": None, "unshown_steps": None, "timings": [],
    }  # fmt: skip
    (folder / "builds.jsonl").write_text(json.dumps(line) + "\n")
    written = animations.report(folder)
    assert "| Finished | 0/1 |" in written and "| Code characters (median, finished) | - |" in written
    assert "- valves-beat (raw, repeat 1): given up: part.code: TypeError" in written


# The skills arm


class ThrowsOnce:
    """Stands in for the trial: reports a problem the first time it is given code with a marker in it, and nothing otherwise."""

    def __init__(self, marker, problem):
        self.marker, self.problem, self.thrown = marker, problem, False

    def __call__(self, code, seconds, tried_region, notes=None, skills=()):
        if self.marker in code and not self.thrown:
            self.thrown = True
            return [self.problem]
        return []


def skilled(llm, trials):
    """An agent maker for all three arms, as default_maker makes them."""
    return lambda kit, usage, skills=False: Agent(llm, region, articles, usage, trial=trials, animation_kit=kit, skills=skills)


def test_the_held_back_topics_are_none_of_the_others():
    held_back = animations.load_topics(key="held_back")
    others = animations.load_topics() + animations.load_topics(key="training")
    assert len({topic["id"] for topic in held_back}) == len(held_back) == 6
    assert all(topic["title"] and topic["intent"] and topic["tests"] for topic in held_back)
    for field in ("id", "title", "intent"):
        assert not {topic[field] for topic in held_back} & {topic[field] for topic in others}


def test_held_back_builds_those_topics_and_no_others(tmp_path, capsys):
    def never(*told):
        raise AssertionError("no agent should be made")

    # Without --allow-spend it says what it would build, and builds nothing.
    assert animations.main(["--held-back", "--arms", "raw", "--repeats", "1"], make_agent=never, runs_dir=tmp_path) == 1
    assert "6 animations to build" in capsys.readouterr().out


def test_the_training_topics_are_other_animations_than_the_ones_tested():
    training, tested = animations.load_topics(key="training"), animations.load_topics()
    assert len({topic["id"] for topic in training}) == len(training) >= 6
    assert all(topic["title"] and topic["intent"] and topic["tests"] for topic in training)
    assert not {topic["id"] for topic in training} & {topic["id"] for topic in tested}
    assert not {topic["title"] for topic in training} & {topic["title"] for topic in tested}
    assert not {topic["intent"] for topic in training} & {topic["intent"] for topic in tested}


def test_skill_calls_are_counted_like_kit_calls():
    assert animations.uses_skills(CALLS) == 1 and animations.uses_kit(CALLS) == 0
    assert animations.uses_skills("myskills.a(); // skills.b()\nskills.c(1); skills.c(2);") == 2


def test_the_skills_arm_is_named_to_be_built_and_says_what_its_training_costs(tmp_path, capsys):
    def never(*told):
        raise AssertionError("no agent should be made")

    assert animations.main(["--pilot"], make_agent=never, runs_dir=tmp_path) == 1
    assert "training" not in capsys.readouterr().out  # the two guides alone, as before
    assert animations.main(["--pilot", "--arms", "raw", "skills"], make_agent=never, runs_dir=tmp_path) == 1
    said = capsys.readouterr().out
    assert "4 animations to build" in said and "2 training animations for the skills arm before them, about $2 at $1.00 each" in said
    assert animations.main(["--arms", "kit", "raw", "skills", "--repeats", "2"], make_agent=never, runs_dir=tmp_path) == 1
    said = capsys.readouterr().out
    assert "36 animations to build" in said and f"{len(animations.load_topics(key='training'))} training animations" in said
    assert animations.main(["--train-only"], make_agent=never, runs_dir=tmp_path) == 1
    said = capsys.readouterr().out
    assert said.startswith(f"{len(animations.load_topics(key='training'))} training animations for the skills arm, about") and "to build (" not in said
    # With a library handed in there is nothing to train.
    SkillLibrary(tmp_path / "trained").add(beat())
    assert animations.main(["--pilot", "--arms", "skills", "--library", str(tmp_path / "trained")], make_agent=never, runs_dir=tmp_path) == 1
    assert "training" not in capsys.readouterr().out
    for wrong in (["--arms", "skills", "--library", str(tmp_path / "nothing")], ["--train-only", "--library", str(tmp_path / "trained")]):
        with pytest.raises(SystemExit):
            animations.main(wrong, make_agent=never, runs_dir=tmp_path)
    assert [path.name for path in tmp_path.iterdir()] == ["trained"]


def test_the_skills_arm_trains_a_library_then_tests_each_build_on_a_copy_of_it(tmp_path):
    second = {**SKILL_EXAMPLE, "name": "squeezeAll"}
    with_second = CALLS.replace("return {", "const all = skills.squeezeAll(['left_atrium']);\nreturn {")
    hand_ins = [
        hand_in(new_skills=[SKILL_EXAMPLE]),  # training 1 saves beatChambers
        hand_in(),  # training 2 calls it
        call("submit_code_animation", **animation_draft()),  # raw, repeat 1
        hand_in(with_second, new_skills=[second]),  # skills, repeat 1: calls it and saves another, in its own copy
        call("submit_code_animation", **animation_draft()),  # raw, repeat 2
        hand_in("// second\n" + CALLS),  # skills, repeat 2: sent back once, the skill threw
        hand_in(),
    ]
    llm = Scripted(submit_code_animation=[reply(step) for step in hand_ins])
    threw = 'The code failed 0.0 s into step 1: skills.beatChambers: lumen.scale: "no_such_thing" is not a structure or a group on this model'
    retried = []

    def retrial(part):
        retried.append([skill["name"] for skill in part.get("skills", [])])
        return {"problems": [], "unshown": []}

    assert animations.main(["--pilot", "--arms", "raw", "skills", "--allow-spend"], make_agent=skilled(llm, ThrowsOnce("// second", threw)), retrial=retrial, runs_dir=tmp_path) == 0
    (folder,) = tmp_path.iterdir()
    builds = [json.loads(line) for line in (folder / "builds.jsonl").read_text().splitlines()]
    first, later = (topic["id"] for topic in animations.load_topics(key="training")[:2])
    assert [(b["topic"], b["arm"], b["phase"]) for b in builds] == [
        (first, "skills", "train"), (later, "skills", "train"),
        ("left-heart", "raw", "test"), ("left-heart", "skills", "test"), ("left-heart", "raw", "test"), ("left-heart", "skills", "test"),
    ]  # fmt: skip
    train_1, train_2, raw_1, skills_1, raw_2, skills_2 = builds
    assert (train_1["skills_on_file"], train_1["skills_reused"], train_1["skills_added"]) == ([], [], ["beatChambers"])
    assert (train_2["skills_on_file"], train_2["skills_reused"], train_2["skills_added"]) == (["beatChambers"], ["beatChambers"], [])
    assert train_1["new_skill_chars"] == len(BEAT) and train_2["new_skill_chars"] == 0
    assert "skills_on_file" not in raw_1 and "skills_on_file" not in raw_2
    assert (skills_1["skills_reused"], skills_1["skills_added"], skills_1["skill_calls"], skills_1["new_skill_chars"]) == (["beatChambers"], ["squeezeAll"], 2, len(BEAT))
    # The second test build began from the trained library, not from what the first one left.
    assert skills_2["skills_on_file"] == ["beatChambers"] and skills_2["skills_added"] == []
    assert (skills_2["hand_ins"], skills_2["first_try"], skills_2["skills_failed"], skills_2["skills_reused"]) == (2, False, ["beatChambers"], ["beatChambers"])
    assert skills_1["skills_failed"] == []

    assert [skill.name for skill in SkillLibrary(folder / "library").all()] == ["beatChambers"]
    assert [skill.name for skill in SkillLibrary(folder / "copies" / "left-heart-1").all()] == ["beatChambers", "squeezeAll"]
    assert [skill.name for skill in SkillLibrary(folder / "copies" / "left-heart-2").all()] == ["beatChambers"]
    # Every finished animation is kept as a session with the skills it calls, and tried again with them.
    assert {path.name for path in folder.glob("*.json")} == {
        "meta.json", f"train-{first}.json", f"train-{later}.json",
        "left-heart-raw-1.json", "left-heart-raw-2.json", "left-heart-skills-1.json", "left-heart-skills-2.json",
    }  # fmt: skip
    assert [skill["name"] for skill in json.loads((folder / "left-heart-skills-1.json").read_text())["parts"][0]["skills"]] == ["beatChambers", "squeezeAll"]
    assert retried == [["beatChambers"], ["beatChambers"], [], ["beatChambers", "squeezeAll"], [], ["beatChambers"]]
    meta = json.loads((folder / "meta.json").read_text())
    assert (meta["arms"], meta["training"], meta["library_from"]) == (["raw", "skills"], [first, later], None)

    # Every request and its reply are kept whole, each with the build it was for.
    kept = [json.loads(line) for line in (folder / "claude.jsonl").read_text().splitlines()]
    assert [(k["topic"], k["arm"], k["repeat"], k["phase"]) for k in kept] == [
        (first, "skills", 1, "train"), (later, "skills", 1, "train"), ("left-heart", "raw", 1, "test"), ("left-heart", "skills", 1, "test"),
        ("left-heart", "raw", 2, "test"), ("left-heart", "skills", 2, "test"), ("left-heart", "skills", 2, "test"),
    ]  # fmt: skip
    asked, answered = kept[0]["request"], kept[0]["response"]
    assert "## `skills`" in asked["messages"][0]["content"] and asked["system"] and [tool["name"] for tool in asked["tools"]][-1] == "submit_code_animation"
    assert answered["stop_reason"] == "tool_use" and answered["usage"]["output_tokens"] == 200
    assert answered["content"][0]["input"]["new_skills"][0]["name"] == "beatChambers" and answered["content"][0]["input"]["code"] == CALLS
    # The second request of a build carries the first reply and what it was told back, as it was sent.
    again = kept[-1]["request"]["messages"]
    assert len(again) == 3 and again[1]["role"] == "assistant" and "skills.beatChambers" in json.dumps(again[2])
    assert len(kept[-2]["request"]["messages"]) == 1  # written down before the agent added to the conversation

    written = (folder / "report.md").read_text()
    assert "| | raw | skills |" in written and "| Builds | 2 | 2 |" in written  # the training builds are not compared with anything
    assert "| Passed the trial on the first hand-in | 2/2 | 1/2 |" in written
    assert "## The skills arm" in written and "Trained on 2 animations" in written
    assert f"| 1 | {first} | yes | 1 |" in written and f"| 0 | - | beatChambers |\n| 2 | {later} | yes | 1 |" in written
    assert f"| `skills.beatChambers{SKILL_EXAMPLE['inputs']}` | {animations.load_topics(key='training')[0]['title']} | {len(BEAT)} | 2 | 2/2 | 1 |" in written
    assert "| Finished builds that call a saved skill | 2/2 |" in written
    assert "| Hand-ins sent back because a saved skill threw (all) | 1 |" in written
    assert "| Builds that saved a new skill | 1/2 |" in written
    assert "| left-heart | 1 | 1 | beatChambers | squeezeAll |" in written and "saved earlier in the test |" not in written
    (folder / "report.md").unlink()
    assert animations.main(["--report", str(folder)]) == 0
    assert (folder / "report.md").read_text() == written


def test_the_skills_arm_can_be_tested_with_a_library_trained_before(tmp_path):
    SkillLibrary(tmp_path / "trained").add(beat())
    llm = Scripted(submit_code_animation=[reply(hand_in())])
    runs = tmp_path / "runs"
    assert animations.main(["--arms", "skills", "--topics", "valves-beat", "--repeats", "1", "--library", str(tmp_path / "trained"), "--allow-spend"], make_agent=skilled(llm, SkillTrials()), runs_dir=runs) == 0
    (folder,) = runs.iterdir()
    (build,) = [json.loads(line) for line in (folder / "builds.jsonl").read_text().splitlines()]
    assert (build["phase"], build["skills_on_file"], build["skills_reused"]) == ("test", ["beatChambers"], ["beatChambers"])
    assert json.loads((folder / "meta.json").read_text())["training"] == []
    # The library it was given is left as it was: the count of uses went up in the build's copy only.
    assert SkillLibrary(tmp_path / "trained").get("beatChambers").uses == SkillLibrary(folder / "library").get("beatChambers").uses == 1
    assert SkillLibrary(folder / "copies" / "valves-beat-1").get("beatChambers").uses == 2
    written = (folder / "report.md").read_text()
    assert "Not trained in this run" in written and "| Finished builds that call a saved skill | 1/1 |" in written


def test_training_alone_fills_a_library_and_reports_it(tmp_path):
    llm = Scripted(submit_code_animation=[reply(hand_in(new_skills=[SKILL_EXAMPLE])), reply(hand_in())])
    assert animations.main(["--train-only", "--pilot", "--allow-spend"], make_agent=skilled(llm, SkillTrials()), runs_dir=tmp_path) == 0
    (folder,) = tmp_path.iterdir()
    assert [json.loads(line)["phase"] for line in (folder / "builds.jsonl").read_text().splitlines()] == ["train", "train"]
    assert SkillLibrary(folder / "library").get("beatChambers").uses == 2
    written = (folder / "report.md").read_text()
    assert "## By arm" not in written and "Trained on 2 animations" in written and "`skills.beatChambers" in written


def test_a_request_that_fails_is_written_down_too(tmp_path):
    class Fails:
        model = "claude-test"

        def ask(self, **asked):
            raise LLMError("The Claude API could not be reached.")

    recorded = animations.Recorded(Fails(), tmp_path / "claude.jsonl", {"topic": "left-heart", "arm": "raw", "repeat": 1, "phase": "test"})
    assert recorded.model == "claude-test"  # everything else is the wrapped one's
    with pytest.raises(LLMError):
        recorded.ask(system="s", messages=[{"role": "user", "content": "build it"}], tools=None)
    (kept,) = [json.loads(line) for line in (tmp_path / "claude.jsonl").read_text().splitlines()]
    assert kept["error"] == "LLMError: The Claude API could not be reached." and kept["request"]["messages"][0]["content"] == "build it" and "response" not in kept


def test_with_grow_the_library_is_carried_through_a_repeat_and_begun_again_for_the_next(tmp_path):
    SkillLibrary(tmp_path / "trained").add(beat())
    second = {**SKILL_EXAMPLE, "name": "squeezeAll"}
    with_second = CALLS.replace("return {", "const all = skills.squeezeAll(['left_atrium']);\nreturn {")
    hand_ins = [
        hand_in(with_second, new_skills=[second]),  # repeat 1, left-heart: saves squeezeAll
        hand_in(with_second),  # repeat 1, right-heart: calls what the build before it saved
        hand_in(),  # repeat 2, right-heart first this time: the trained library again
        hand_in(),  # repeat 2, left-heart
    ]
    llm = Scripted(submit_code_animation=[reply(step) for step in hand_ins])
    asked = ["--arms", "skills", "--topics", "left-heart", "right-heart", "--repeats", "2", "--library", str(tmp_path / "trained"), "--grow", "--allow-spend"]
    runs = tmp_path / "runs"
    assert animations.main(asked, make_agent=skilled(llm, SkillTrials()), runs_dir=runs) == 0
    (folder,) = runs.iterdir()
    builds = [json.loads(line) for line in (folder / "builds.jsonl").read_text().splitlines()]
    assert [(b["topic"], b["repeat"], b["skills_on_file"], b["skills_reused"], b["skills_added"]) for b in builds] == [
        ("left-heart", 1, ["beatChambers"], ["beatChambers"], ["squeezeAll"]),
        ("right-heart", 1, ["beatChambers", "squeezeAll"], ["beatChambers", "squeezeAll"], []),
        ("right-heart", 2, ["beatChambers"], ["beatChambers"], []),
        ("left-heart", 2, ["beatChambers"], ["beatChambers"], []),
    ]  # fmt: skip
    assert sorted(path.name for path in (folder / "copies").iterdir()) == ["repeat-1", "repeat-2"]
    assert [skill.name for skill in SkillLibrary(folder / "copies" / "repeat-1").all()] == ["beatChambers", "squeezeAll"]
    assert [skill.name for skill in SkillLibrary(folder / "library").all()] == ["beatChambers"]  # the trained library is never added to
    assert json.loads((folder / "meta.json").read_text())["grow"] is True
    written = (folder / "report.md").read_text()
    assert "The library grew through the test" in written and "Each repeat began again from the library above" in written and "| Finished builds that call a skill saved earlier in the test | 1/4 |" in written
    assert "| right-heart | 1 | 2 | beatChambers, *squeezeAll* | - |" in written and "| right-heart | 2 | 1 | beatChambers | - |" in written


def test_turn_about_takes_every_second_repeat_last_to_first():
    topics = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    order = [(topic["id"], arm, repeat) for topic, arm, repeat in animations.jobs(topics, ["raw", "skills"], 3, turn_about=True)]
    assert [topic for topic, arm, repeat in order if arm == "raw"] == ["a", "b", "c", "c", "b", "a", "a", "b", "c"]
    assert order[6:8] == [("c", "raw", 2), ("c", "skills", 2)]  # both arms take a topic together, whichever way round


def test_started_empty_the_skills_arm_is_not_trained_and_has_only_what_the_test_saves(tmp_path, capsys):
    def never(*told):
        raise AssertionError("no agent should be made")

    asked = ["--arms", "raw", "skills", "--topics", "left-heart", "right-heart", "--repeats", "2", "--start-empty", "--grow"]
    assert animations.main(asked, make_agent=never, runs_dir=tmp_path / "runs") == 1
    said = capsys.readouterr().out
    assert "8 animations to build" in said and "training" not in said
    for wrong in (["--start-empty", "--train-only"], ["--arms", "skills", "--start-empty", "--library", str(tmp_path)]):
        with pytest.raises(SystemExit):
            animations.main(wrong, make_agent=never, runs_dir=tmp_path / "runs")

    plain = call("submit_code_animation", **animation_draft())
    hand_ins = [
        plain, hand_in(new_skills=[SKILL_EXAMPLE]),  # repeat 1, left-heart: raw, then skills with nothing on file, which saves one
        plain, hand_in(),  # repeat 1, right-heart: skills calls it
        plain, hand_in(new_skills=[SKILL_EXAMPLE]),  # repeat 2, right-heart first: nothing on file again
        plain, hand_in(),  # repeat 2, left-heart
    ]  # fmt: skip
    llm = Scripted(submit_code_animation=[reply(step) for step in hand_ins])
    assert animations.main([*asked, "--allow-spend"], make_agent=skilled(llm, SkillTrials()), runs_dir=tmp_path / "runs") == 0
    (folder,) = (tmp_path / "runs").iterdir()
    builds = [json.loads(line) for line in (folder / "builds.jsonl").read_text().splitlines()]
    assert all(b["phase"] == "test" for b in builds)
    assert [(b["topic"], b["repeat"], b["skills_on_file"], b["skills_reused"], b["skills_added"]) for b in builds if b["arm"] == "skills"] == [
        ("left-heart", 1, [], [], ["beatChambers"]),
        ("right-heart", 1, ["beatChambers"], ["beatChambers"], []),
        ("right-heart", 2, [], [], ["beatChambers"]),
        ("left-heart", 2, ["beatChambers"], ["beatChambers"], []),
    ]  # fmt: skip
    assert SkillLibrary(folder / "library").all() == []
    meta = json.loads((folder / "meta.json").read_text())
    assert (meta["training"], meta["library_from"], meta["grow"], meta["start_empty"]) == ([], None, True, True)
    written = (folder / "report.md").read_text()
    assert "began the test with no skills at all" in written and "Each repeat began again from no skills" in written
    assert "it began with none" in written and "while it was trained" not in written
    assert "The library the test builds began with" not in written and "Trained on" not in written
    assert "| Finished builds that call a skill saved earlier in the test | 2/4 |" in written
    assert "| right-heart | 1 | 1 | *beatChambers* | - |" in written and "| left-heart | 1 | 0 | - | beatChambers |" in written
