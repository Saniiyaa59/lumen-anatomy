"""The two animation guides, the setting that picks one, and the evaluation that compares them (no Claude, no Node)."""

import json

from app.agent import Agent, Brief
from app.animation_guide import EXAMPLE, GUIDE, KIT_SECTION, RAW_EXAMPLE, RAW_GUIDE, guide
from app.config import Settings
from app.llm import Usage
from evaluation import animations
from tests.test_agent import ANIMATION_CODE, ANIMATION_ITEM, Scripted, Trials, animation_draft, articles, call, region, reply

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
