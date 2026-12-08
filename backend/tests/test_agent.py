"""The session agent, driven by scripted replies in place of Claude.

No test here talks to the API. `Scripted` hands back prepared replies, chosen by
which hand-in tool the agent offered, so the order holds even when parts are
built on background threads.
"""

import copy
import json
import threading
from types import SimpleNamespace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import measure, sessions
from app.agent import MAX_HAND_INS, PART_ADAPTER, Agent, AgentError, Brief, ChatAnswer, NoteFact, PlannedPart, StepAsked, Turn, sources_used
from app.agent_tools import LOOKUP_TOOLS, SUBMIT_PART_TOOLS, run_lookup
from app.articles import get_articles
from app.llm import LLMError, Usage
from app.main import app
from app.region import get_region
from app.animation_guide import MAX_AGENT_CODE_CHARS
from app.session_schemas import ClickAnswer, ClickCase, CodeAnimation, Demonstration

region = get_region()
articles = get_articles()
client = TestClient(app)

LAD = "anterior_interventricular_artery"
LCA = "left_coronary_artery"
CIRCUMFLEX = "circumflex_artery_of_heart"
RCA = "right_coronary_artery"

SEPTAL_QUOTE = "Septals originate from the LAD at 90 degrees to the surface of the heart, perforating and supplying the anterior 2/3rds of the interventricular septum."
CIRCUMFLEX_QUOTE = "The LCX supplies the posterolateral left ventricle and the anterolateral papillary muscle."
RCA_QUOTE = "It travels down the right coronary sulcus, towards the crux of the heart."


def lad_source(quote=SEPTAL_QUOTE):
    return {"type": "atlas", "article": "Left anterior descending artery", "quote": quote}


def case_draft():
    """A click case as the agent would hand it in: the sample's case, with evidence in place of finished sources."""
    return {
        "title": "Case: find the blockage",
        "view": {"look_at": [LCA, LAD, CIRCUMFLEX], "side": "left"},
        "hide": ["left_atrium", "pulmonary_trunk", "cardiac_veins"],
        "story": "A man has sudden chest pain. The whole front of the wall between the ventricles has lost its blood supply.",
        "question": "Click where the blockage is.",
        "answer": {"regions": [{"piece": f"{LAD}.0", "from": 0, "to": 0.0465}], "structures": []},
        "feedback": {
            "correct": {"text": "Right. The septal branches supply the front of the septum.", "source": lad_source()},
            "wrong": {"text": "Not there. Find the artery whose branches supply the septum.", "source": lad_source()},
            "near_misses": [
                {
                    "regions": [{"piece": f"{LAD}.0", "from": 0.0465, "to": 0.1145}],
                    "structures": [],
                    "statement": {"text": "Right artery, but a septal branch has already left by here.", "source": {"type": "model"}},
                },
                {
                    "regions": [],
                    "structures": [CIRCUMFLEX],
                    "statement": {"text": "This artery supplies the back and side.", "source": {"type": "atlas", "article": "Circumflex artery of heart", "quote": CIRCUMFLEX_QUOTE}},
                },
            ],
        },
    }


def own(text):
    """A statement the agent wrote from its own knowledge."""
    return {"text": text, "source": {"type": "tutor"}}


# Enough of these with one quoted statement to make a part's notes.
OWN_NOTES = [
    own("It arises from the right aortic sinus, just above the aortic valve."),
    own("It supplies the right atrium, most of the right ventricle and, in most people, the atrioventricular node."),
]
RCA_STATEMENT_DRAFT = {"text": "The right coronary artery runs down the right coronary sulcus.", "source": {"type": "atlas", "article": "Right coronary artery", "quote": RCA_QUOTE}}


def demo_draft(title="Where the right coronary artery runs"):
    return {
        "title": title,
        "view": {"look_at": [RCA], "side": "anterior"},
        "hide": [],
        "highlight": [RCA],
        "statements": [RCA_STATEMENT_DRAFT, *OWN_NOTES],
    }


CHAMBERS = ["left_atrium", "left_ventricle", "right_atrium", "right_ventricle"]
CASE_ITEM = PlannedPart("p2-case", "Case: find the blockage", "click_case", "Place a blockage before the first septal branch.")
DEMO_ITEM = PlannedPart("p1-demo", "Where the right coronary artery runs", "demonstration", "Show its course.")

# Stand-ins for Claude's replies

_ids = iter(range(10_000))


def call(name, **arguments):
    return SimpleNamespace(type="tool_use", id=f"call{next(_ids)}", name=name, input=arguments)


def says(text, citations=None):
    return SimpleNamespace(type="text", text=text, citations=citations)


def reply(*blocks):
    used = SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    return SimpleNamespace(content=list(blocks), stop_reason="tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn", usage=used)


class Scripted:
    """Replays replies. Each is filed under the hand-in tool offered with the request ("notes" when there are no tools)."""

    def __init__(self, **replies):
        self.replies = {name: list(queue) for name, queue in replies.items()}
        self.asked = []  # (hand-in tool, the messages as they were when asked)
        self.tools = []  # the tools offered with each request, in the same order
        self.lock = threading.Lock()

    def ask(self, *, system, messages, tools=None):
        stage = tools[-1]["name"] if tools else "notes"
        with self.lock:
            self.asked.append((stage, copy.copy(messages)))
            self.tools.append(tools or [])
            queue = self.replies.get(stage)
            if not queue:
                raise AssertionError(f"no scripted reply left for {stage}")
            step = queue.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def last_results(self, stage):
        """The tool results the agent sent back the last time it asked at this stage."""
        messages = [m for s, m in self.asked if s == stage][-1]
        return messages[-1]["content"]


def agent_with(**replies):
    llm = Scripted(**replies)
    return Agent(llm, region, articles, Usage()), llm


# The lookup tools


def test_every_lookup_tool_runs_on_the_heart_and_writes_stretches_as_a_session_does():
    described = json.loads(run_lookup("describe", {"id": LAD}, region, articles))
    assert described["name"] == "Anterior interventricular artery"
    branches = json.loads(run_lookup("branches_of", {"piece": f"{LAD}.0"}, region, articles))
    assert branches[0]["at"] == pytest.approx(0.0465, abs=1e-4)
    cut = json.loads(run_lookup("beyond", {"piece": f"{LAD}.0", "at": 0.03}, region, articles))
    assert set(cut["stretches"][0]) == {"piece", "from", "to"}
    path = json.loads(run_lookup("route", {"from_piece": f"{LCA}.0", "from_at": 0, "to_piece": f"{CIRCUMFLEX}.0", "to_at": 0.05}, region, articles))
    assert len(path["segments"]) == 2
    view = json.loads(run_lookup("find_view", {"kind": "click_case", "stretches": [{"piece": f"{LAD}.0", "from": 0, "to": 0.0465}]}, region, articles))
    assert view["side"] == "left" and "left_atrium" in view["added"] and view["visible"] >= 0.9
    assert len(view["sides"]) == 3  # only the best few, to keep the reply short
    found = json.loads(run_lookup("search_articles", {"query": "coronary dominance"}, region, articles))
    assert found[0]["article"] == "Coronary circulation"
    read = json.loads(run_lookup("read_article", {"article": "Left coronary artery"}, region, articles))
    assert "bifurcates" in read["text"]


def test_a_long_article_is_cut_with_a_note_and_a_lookup_that_cannot_run_says_why():
    assert "The article continues" in json.loads(run_lookup("read_article", {"article": "Heart"}, region, articles))["text"]
    with pytest.raises(ValueError, match="not an article"):
        run_lookup("read_article", {"article": "Spleen of the heart"}, region, articles)
    with pytest.raises(ValueError, match="needs 'piece'"):
        run_lookup("branches_of", {}, region, articles)
    with pytest.raises(ValueError, match="not a centre-line piece"):
        run_lookup("branches_of", {"piece": "aorta.9"}, region, articles)
    with pytest.raises(ValueError, match="no tool called"):
        run_lookup("delete_everything", {}, region, articles)


def test_tool_definitions_are_well_formed():
    tools = [*LOOKUP_TOOLS, *SUBMIT_PART_TOOLS.values()]
    assert len({tool["name"] for tool in tools}) == len(tools)
    for tool in tools:
        assert tool["description"] and tool["input_schema"]["type"] == "object"
        json.dumps(tool)  # must be plain data


# Planning


def test_plan_looks_things_up_then_hands_in_a_plan():
    good = {
        "can_show": ["The course of the coronary arteries"],
        "words_only": ["Which wall each artery supplies"],
        "parts": [
            {"title": "Where the arteries run", "kind": "demonstration", "intent": "Show both."},
            {"title": "Case: find the blockage", "kind": "click_case", "intent": "Proximal blockage."},
        ],
    }
    agent, llm = agent_with(
        submit_plan=[
            reply(says("Let me look."), call("describe", id=LAD), call("branches_of", piece=f"{LAD}.0")),
            reply(call("submit_plan", can_show=["x"], words_only=[], parts=[{"title": "Only a demo", "kind": "demonstration", "intent": ""}])),
            reply(call("submit_plan", **good)),
        ]
    )
    brief = Brief(request="Prepare me on the blood supply of the heart")
    agent.plan(brief)

    assert [(p.part_id, p.kind) for p in brief.plan] == [("p1-where-the-arteries-run", "demonstration"), ("p2-case-find-the-blockage", "click_case")]
    assert brief.scope.words_only == ["Which wall each artery supplies"]
    assert agent.usage.calls == 3
    # Both lookups came back in one message, with real data.
    first_results = llm.asked[1][1][-1]["content"]
    assert [r["type"] for r in first_results] == ["tool_result", "tool_result"]
    assert "Septal branches" in first_results[1]["content"]
    # The plan with too few parts was sent back with the reason.
    rejected = llm.asked[2][1][-1]["content"][0]
    assert rejected["is_error"] is True and "between 2 and 5 parts" in rejected["content"]
    # Every request was timed and labelled with what came of it.
    timings = agent.usage.timings
    assert [t["stage"] for t in timings] == ["plan"] * 3
    assert [t["did"] for t in timings] == ["lookups: describe, branches_of", "submit_plan rejected: parts: plan between 2 and 5 parts for this standard teach session", "submit_plan accepted"]
    assert all(t["claude_seconds"] >= 0 and t["here_seconds"] >= 0 for t in timings)
    assert timings[0]["output_tokens"] == 200 and timings[0]["input_tokens"] == 1000
    assert agent.usage.claude_seconds >= 0


def test_the_instructions_list_the_model_and_the_task_carries_the_request_and_notes():
    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", can_show=[], words_only=[], parts=[{"title": "A", "kind": "pulse", "intent": ""}, {"title": "B", "kind": "click_case", "intent": ""}]))])
    assert f"{LAD} | Anterior interventricular artery | tube | {LCA}" in agent.system
    brief = Brief(request="Prepare me on coronary dominance", facts=[NoteFact(1, "The RCA is dominant in most people.", "notes.pdf", 4, "RCA dominant in 70%")])
    agent.plan(brief)
    task = llm.asked[0][1][0]["content"]
    assert "Prepare me on coronary dominance" in task
    assert "1. The RCA is dominant in most people. (page 4)" in task


# Building a part


def test_a_sound_case_is_accepted_and_finished_off_by_code():
    agent, _ = agent_with(submit_click_case=[reply(call("submit_click_case", **case_draft()))])
    part = agent.build(Brief(request="x"), CASE_ITEM)

    assert isinstance(part, ClickCase)
    assert (part.id, part.answer.tolerance) == ("p2-case", 0.002)
    # The agent gave a quote; the link was filled in from the article, not by the agent.
    assert part.feedback.correct.source.model_dump() == {
        "type": "atlas",
        "article": "Left anterior descending artery",
        "url": "https://en.wikipedia.org/wiki/Left_anterior_descending_artery",
    }
    assert part.feedback.near_misses[0].statement.source.type == "model"


def test_a_statement_from_the_tutors_own_knowledge_is_accepted_and_marked_as_such():
    draft = case_draft()
    draft["feedback"]["wrong"] = {"text": "Not there. A blocked artery starves the muscle beyond it of oxygen.", "source": {"type": "tutor"}}
    agent, _ = agent_with(submit_click_case=[reply(call("submit_click_case", **draft))])
    part = agent.build(Brief(request="x"), CASE_ITEM)

    assert part.feedback.wrong.source.model_dump() == {"type": "tutor"}
    # The summary's sources are collected by code, so an unchecked statement can't go unlisted.
    assert {"type": "tutor"} in [source.model_dump() for source in sources_used([part])]
    # The agent is told it may do this, and what it may not use it for.
    assert "tutor: what you know of anatomy" in agent.system and "It may not give a length" in agent.system


def test_a_part_with_a_caption_for_notes_is_sent_back_for_more():
    thin = {**demo_draft(), "statements": [RCA_STATEMENT_DRAFT]}
    long = {**demo_draft(), "statements": [RCA_STATEMENT_DRAFT, *[own(f"Fact number {n} about the artery.") for n in range(6)]]}
    agent, llm = agent_with(submit_demonstration=[reply(call("submit_demonstration", **thin)), reply(call("submit_demonstration", **long)), reply(call("submit_demonstration", **demo_draft()))])
    part = agent.build(Brief(request="x"), DEMO_ITEM)

    assert [statement.source.type for statement in part.statements] == ["atlas", "tutor", "tutor"]
    # The last request holds the whole exchange: what was sent back after each hand-in that failed.
    exchange = [m for stage, m in llm.asked if stage == "submit_demonstration"][-1]
    sent_back = [m["content"][0]["content"] for m in exchange[1:] if m["role"] == "user"]
    assert "part.statements: there are 1; give 3 to 6" in sent_back[0] and "source type tutor" in sent_back[0]
    assert "part.statements: there are 7; give 3 to 6" in sent_back[1]
    # The agent is told what makes notes rich, and that a line of summary is not enough.
    assert "has 3 to 6 statements" in agent.system and "A high-level line" in agent.system
    # A case and a question tell their story in their own fields, so they are not held to this.
    case, _ = agent_with(submit_click_case=[reply(call("submit_click_case", **case_draft()))])
    assert case.build(Brief(request="x"), CASE_ITEM).statements == []


@pytest.mark.parametrize(
    ("spoil", "reason"),
    [
        (lambda d: d["feedback"]["correct"].update(source=lad_source("The septal branches supply most of the septum of the heart.")), "word for word"),
        (lambda d: d["feedback"]["correct"].update(source={"type": "atlas", "article": "Septal arteries", "quote": SEPTAL_QUOTE}), "is not an article"),
        (lambda d: d["feedback"]["correct"].update(source=lad_source("Septals")), "full sentence"),
        (lambda d: d["feedback"]["wrong"].update(source={"type": "notes", "fact": 3}), "no notes fact"),
        (lambda d: d["feedback"]["wrong"].update(source={"type": "memory"}), "atlas, notes, model or tutor"),
        # What the tutor says from its own knowledge is not checked, so it may not carry a length.
        (lambda d: d["feedback"]["wrong"].update(text="Not there. The first septal branch leaves about 46 mm along.", source={"type": "tutor"}), "gives a length"),
        (lambda d: d.update(hide=["spleen"]), '"spleen" is not a structure or a group'),
        (lambda d: d["answer"]["regions"][0].update(piece="lad.0"), "not a centre-line piece"),
        (lambda d: d["feedback"]["near_misses"][0]["regions"][0].update(to=0.6), "is not a stretch of the piece"),
        (lambda d: d.pop("question"), "part.question"),
        (lambda d: d["feedback"]["near_misses"][0]["regions"][0].update({"from": 0.03}), "overlaps the correct answer"),
        # The chambers cover each other, and the subject is never hidden, so no side shows 90% of them.
        (lambda d: (d["answer"].update(regions=[], structures=CHAMBERS), d["feedback"].update(near_misses=[])), "can't be seen well enough from any side"),
        (lambda d: d["answer"]["structures"].append(LAD), "makes a click anywhere on it right"),
    ],
)
def test_a_flawed_case_is_sent_back_with_the_reason_and_the_fix_is_accepted(spoil, reason):
    flawed = case_draft()
    spoil(flawed)
    agent, llm = agent_with(submit_click_case=[reply(call("submit_click_case", **flawed)), reply(call("submit_click_case", **case_draft()))])
    part = agent.build(Brief(request="x"), CASE_ITEM)

    assert isinstance(part, ClickCase)
    sent_back = llm.last_results("submit_click_case")[0]
    assert sent_back["is_error"] is True
    assert reason in sent_back["content"]


def test_a_view_that_hides_the_answer_is_fixed_by_code_without_another_request():
    flawed = case_draft()
    flawed["view"]["side"], flawed["hide"] = "anterior", []
    agent, llm = agent_with(submit_click_case=[reply(call("submit_click_case", **flawed))])
    part = agent.build(Brief(request="x"), CASE_ITEM)

    assert len(llm.asked) == 1
    assert "left_atrium" in part.hide
    stretch = part.answer.regions[0]
    seen = measure.what_hides(region, stretches=[measure.Stretch(piece=stretch.piece, start=stretch.start, to=stretch.to)], look_at=part.view.look_at, hidden=part.hide, sides=[part.view.side])
    assert seen.sides[0].visible >= 0.9


def test_a_part_handed_in_without_a_side_gets_one_and_a_good_side_is_kept():
    no_side = case_draft()
    del no_side["view"]["side"]
    no_side["hide"] = []
    agent, _ = agent_with(submit_click_case=[reply(call("submit_click_case", **no_side)), reply(call("submit_click_case", **case_draft()))])
    chosen = agent.build(Brief(request="x"), CASE_ITEM)
    assert chosen.view.side is not None and chosen.hide

    kept = agent.build(Brief(request="x"), CASE_ITEM)
    assert (kept.view.side, kept.hide) == ("left", ["left_atrium", "pulmonary_trunk", "cardiac_veins"])


def test_a_part_that_keeps_failing_is_given_up_on():
    flawed = case_draft()
    flawed["hide"] = ["spleen"]
    agent, llm = agent_with(submit_click_case=[reply(call("submit_click_case", **flawed)) for _ in range(MAX_HAND_INS)])
    with pytest.raises(AgentError, match="spleen"):
        agent.build(Brief(request="x"), CASE_ITEM)
    assert len(llm.asked) == MAX_HAND_INS


def test_a_demonstration_whose_subject_is_covered_is_opened_up_from_the_side_asked_for():
    covered = demo_draft()
    covered.update(highlight=["left_coronary_leaflet"], view={"look_at": ["left_coronary_leaflet"], "side": "superior"})
    agent, llm = agent_with(submit_demonstration=[reply(call("submit_demonstration", **covered))])
    part = agent.build(Brief(request="x"), DEMO_ITEM)
    assert isinstance(part, Demonstration) and part.highlight == ["left_coronary_leaflet"]
    # The great vessels above the leaflet are hidden; the side asked for still works, so it is kept.
    assert part.view.side == "superior" and "ascending_aorta" in part.hide
    assert len(llm.asked) == 1


def test_a_pulse_and_a_slider_are_checked_too():
    pulse = {
        "title": "How the left coronary artery divides",
        "view": {"look_at": [LCA, LAD, CIRCUMFLEX], "side": "left"},
        "hide": ["left_atrium", "pulmonary_trunk", "cardiac_veins"],
        "from": {"piece": f"{LCA}.0", "at": 0},
        "to": None,
        "statements": [RCA_STATEMENT_DRAFT, *OWN_NOTES],
    }
    backwards = {**pulse, "from": {"piece": f"{LAD}.0", "at": 0.05}, "to": {"piece": f"{LCA}.0", "at": 0.01}}
    slider = {
        "title": "What a blockage cuts off",
        "view": {"look_at": [LAD], "side": "left"},
        "hide": ["left_atrium", "pulmonary_trunk", "cardiac_veins"],
        "track": {"piece": f"{LAD}.0", "from": 0, "to": 0.1145},
        "start_at": 0.08,
        "zones": [{"regions": [{"piece": f"{LAD}.0", "from": 0, "to": 0.0465}], "statement": {"text": "No branch has left yet.", "source": {"type": "model"}}}],
        "statements": [RCA_STATEMENT_DRAFT, *OWN_NOTES],
    }
    agent, llm = agent_with(
        submit_pulse=[reply(call("submit_pulse", **backwards)), reply(call("submit_pulse", **pulse))],
        submit_damage_slider=[reply(call("submit_damage_slider", **{**slider, "start_at": 0.5})), reply(call("submit_damage_slider", **slider))],
    )
    assert agent.build(Brief(request="x"), PlannedPart("p1", "Pulse", "pulse", "")).kind == "pulse"
    assert "pulse can't run there" in llm.last_results("submit_pulse")[0]["content"]
    assert agent.build(Brief(request="x"), PlannedPart("p2", "Slider", "damage_slider", "")).kind == "damage_slider"
    assert "outside the track" in llm.last_results("submit_damage_slider")[0]["content"]


def test_an_agent_that_only_talks_is_asked_to_hand_in_and_then_given_up_on():
    agent, llm = agent_with(submit_demonstration=[reply(says("Here is my part: ...")), reply(call("submit_demonstration", **demo_draft()))])
    assert agent.build(Brief(request="x"), DEMO_ITEM).kind == "demonstration"
    assert llm.asked[1][1][-1] == {"role": "user", "content": "Finish by calling submit_demonstration."}

    chatty, _ = agent_with(submit_demonstration=[reply(says("Thinking...")) for _ in range(40)])
    with pytest.raises(AgentError, match="ran out of turns"):
        chatty.build(Brief(request="x"), DEMO_ITEM)


def test_a_failed_lookup_is_reported_to_the_agent_not_raised():
    agent, llm = agent_with(submit_demonstration=[reply(call("branches_of", piece="aorta.9")), reply(call("submit_demonstration", **demo_draft()))])
    agent.build(Brief(request="x"), DEMO_ITEM)
    result = llm.last_results("submit_demonstration")[0]
    assert result["is_error"] is True and "not a centre-line piece" in result["content"]


# Notes


def test_notes_are_read_into_numbered_facts_with_the_page_each_rests_on():
    cited = lambda page, text: [SimpleNamespace(type="page_location", start_page_number=page, end_page_number=page, cited_text=text)]  # noqa: E731
    agent, llm = agent_with(
        notes=[
            reply(
                says("Here is what the notes say:"),
                says("The LAD is called the widow maker.", cited(3, "LAD = widow maker")),
                says("\n"),
                says("The RCA is dominant in most people.", cited(7, "Right dominance: 70%")),
            )
        ]
    )
    facts = agent.read_notes("Prepare me on coronary disease", "JVBERi0=", "lecture_07.pdf")
    assert [(f.number, f.text, f.page, f.quote) for f in facts] == [
        (1, "The LAD is called the widow maker.", 3, "LAD = widow maker"),
        (2, "The RCA is dominant in most people.", 7, "Right dominance: 70%"),
    ]
    document = llm.asked[0][1][0]["content"][0]
    assert document["type"] == "document" and document["citations"] == {"enabled": True}
    assert document["source"] == {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}


def test_notes_with_nothing_relevant_give_no_facts():
    agent, _ = agent_with(notes=[reply(says("NONE"))])
    assert agent.read_notes("x", "JVBERi0=", "n.pdf") == []


def test_a_statement_can_rest_on_a_notes_fact_and_carries_its_file_and_page():
    draft = demo_draft()
    draft["statements"] = [{"text": "Your notes call the LAD the widow maker.", "source": {"type": "notes", "fact": 1}}, *OWN_NOTES]
    agent, _ = agent_with(submit_demonstration=[reply(call("submit_demonstration", **draft))])
    brief = Brief(request="x", facts=[NoteFact(1, "The LAD is called the widow maker.", "lecture_07.pdf", 3, "LAD = widow maker")])
    part = agent.build(brief, DEMO_ITEM)
    assert part.statements[0].source.model_dump() == {"type": "notes", "file": "lecture_07.pdf", "page": 3}


# Replanning and closing


def wrong_then_right():
    click = {"part_id": "p2-case", "structure_id": LAD, "point": (0, 0, 0), "piece": f"{LAD}.0", "seconds": 5.0}
    return [ClickAnswer(**click, attempt=1, at=0.08, correct=False), ClickAnswer(**click, attempt=2, at=0.02, correct=True)]


def built_case():
    agent, _ = agent_with(submit_click_case=[reply(call("submit_click_case", **case_draft()))])
    return agent.build(Brief(request="x"), CASE_ITEM)


def test_decide_can_carry_on_or_ask_for_one_extra_part():
    case = built_case()
    brief = Brief(request="x", plan=[CASE_ITEM], built=[case])
    agent, llm = agent_with(
        decide_next=[
            reply(call("decide_next", action="continue", reason="A small slip.")),
            reply(call("decide_next", action="insert", reason="They placed it too far along.")),
            reply(call("decide_next", action="insert", reason="They placed it too far along.", part={"title": "Where the septal branches leave", "kind": "demonstration", "intent": "Show the first one."})),
        ]
    )
    assert agent.decide(brief, case, wrong_then_right()) is None

    extra = agent.decide(brief, case, wrong_then_right())
    assert (extra.part_id, extra.kind) == ("extra1-where-the-septal-branches-leave", "demonstration")
    assert "They placed it too far along" in extra.intent
    task = llm.asked[0][1][0]["content"]
    assert "try 1: Anterior interventricular artery (anterior_interventricular_artery.0 at 0.0800 m); wrong" in task
    assert "try 2" in task and "correct" in task


def test_an_extra_part_cannot_be_an_animation():
    case = built_case()
    brief = Brief(request="x", plan=[CASE_ITEM], built=[case])
    animation = {"title": "Blood through the left side", "kind": "code_animation", "intent": "Show the flow."}
    pulse = {"title": "Follow the LAD", "kind": "pulse", "intent": "Show where it runs."}
    agent, llm = agent_with(decide_next=[reply(call("decide_next", action="insert", reason="Missed the course.", part=animation)), reply(call("decide_next", action="insert", reason="Missed the course.", part=pulse))])
    assert agent.decide(brief, case, wrong_then_right()).kind == "pulse"
    sent_back = json.dumps(llm.asked[1][1][-1]["content"])
    assert "can't be a code_animation" in sent_back


def test_summarise_judges_from_the_clicks_and_sources_are_collected_by_code():
    case = built_case()
    brief = Brief(request="x", plan=[CASE_ITEM], built=[case])
    agent, llm = agent_with(submit_summary=[reply(call("submit_summary", solid=["Which artery supplies the septum"], shaky=["How far up a blockage must be"]))])
    assert agent.summarise(brief, wrong_then_right()) == (["Which artery supplies the septum"], ["How far up a blockage must be"])
    assert "Case: find the blockage: correct on try 2" in llm.asked[0][1][0]["content"]

    used = sources_used([case])
    assert [s.type for s in used] == ["atlas", "model", "atlas"]
    assert [getattr(s, "article", None) for s in used] == ["Left anterior descending artery", None, "Circumflex artery of heart"]


# A whole session through the requests


PLAN = {
    "can_show": ["The course of the coronary arteries"],
    "words_only": ["Which wall each artery supplies"],
    "parts": [
        {"title": "Where the right coronary artery runs", "kind": "demonstration", "intent": "Show its course."},
        {"title": "Case: find the blockage", "kind": "click_case", "intent": "Proximal blockage."},
    ],
}


@pytest.fixture
def scripted_sessions(monkeypatch):
    """Switch the session requests to the agent, with scripted replies in place of Claude."""

    def use(**replies):
        llm = Scripted(**replies)
        monkeypatch.setattr(sessions.settings, "session_source", "agent")
        monkeypatch.setattr(sessions, "make_agent", lambda usage: Agent(llm, region, articles, usage))
        return llm

    return use


def click_body(**fields):
    return {"part_id": "p2-case-find-the-blockage", "attempt": 1, "structure_id": LAD, "point": [0, 0, 0], "piece": f"{LAD}.0", "at": 0.02, "correct": True, "seconds": 4.0} | fields


def test_a_session_built_by_the_agent_runs_through_the_requests(scripted_sessions):
    extra = {"title": "Where the septal branches leave", "kind": "demonstration", "intent": "Show the first one."}
    scripted_sessions(
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft())), reply(call("submit_demonstration", **demo_draft("Where the septal branches leave")))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
        decide_next=[reply(call("decide_next", action="insert", reason="Too far along.", part=extra))],
        submit_summary=[reply(call("submit_summary", solid=["The course of the right coronary artery"], shaky=["Placing a blockage"]))],
    )
    start = client.post("/api/sessions", json={"request": "Prepare me on the blood supply of the heart"}).json()
    session_id = start["session_id"]
    assert start["scope"]["words_only"] == ["Which wall each artery supplies"]
    assert [item["kind"] for item in start["plan"]] == ["demonstration", "click_case"]

    first = client.post(f"/api/sessions/{session_id}/next").json()
    assert first["part"]["kind"] == "demonstration" and first["done"] is False
    case = client.post(f"/api/sessions/{session_id}/next").json()["part"]
    assert case["kind"] == "click_case" and case["answer"]["tolerance"] == 0.002

    client.post(f"/api/sessions/{session_id}/answers", json=click_body(attempt=1, at=0.08, correct=False))
    client.post(f"/api/sessions/{session_id}/answers", json=click_body(attempt=2))

    # The wrong click made the agent add a part, and the plan sent back shows it.
    added = client.post(f"/api/sessions/{session_id}/next").json()
    assert added["part"]["title"] == "Where the septal branches leave"
    assert [item["title"] for item in added["plan"]] == ["Where the right coronary artery runs", "Case: find the blockage", "Where the septal branches leave"]
    assert client.post(f"/api/sessions/{session_id}/next").json() == {"part": None, "plan": added["plan"], "done": True}

    summary = client.post(f"/api/sessions/{session_id}/finish").json()
    assert summary["shaky"] == ["Placing a blockage"]
    assert {source["type"] for source in summary["sources"]} == {"atlas", "model", "tutor"}  # the demonstrations carry notes from the tutor's own knowledge

    state = client.get(f"/api/sessions/{session_id}").json()
    assert (state["source"], state["parts_sent"], state["finished"], state["dropped"]) == ("agent", 3, True, [])
    assert state["claude_calls"] == 6 and state["input_tokens"] == 6000 and state["output_tokens"] == 1200


def test_the_next_two_parts_are_built_side_by_side(scripted_sessions):
    three = {**PLAN, "parts": [*PLAN["parts"], {"title": "Where the septal branches leave", "kind": "demonstration", "intent": "Show the first one."}]}
    scripted_sessions(
        submit_plan=[reply(call("submit_plan", **three))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft())), reply(call("submit_demonstration", **demo_draft("Where the septal branches leave")))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    session_id = client.post("/api/sessions", json={"request": "Prepare me"}).json()["session_id"]
    tutor = sessions._sessions[session_id].tutor
    ids = [item.part_id for item in tutor.brief.plan]
    # While the student reads the plan, the first two parts are under way; the third waits.
    assert list(tutor.building) == ids[:2]

    client.post(f"/api/sessions/{session_id}/next")
    # Handing out the first starts the third, so two are under way again.
    assert list(tutor.building) == ids[1:]
    titles = [client.post(f"/api/sessions/{session_id}/next").json()["part"]["title"] for _ in range(2)]
    assert titles == ["Case: find the blockage", "Where the septal branches leave"]


def test_a_case_answered_right_first_time_needs_no_decision(scripted_sessions):
    llm = scripted_sessions(
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    session_id = client.post("/api/sessions", json={"request": "x"}).json()["session_id"]
    client.post(f"/api/sessions/{session_id}/next")
    client.post(f"/api/sessions/{session_id}/next")
    client.post(f"/api/sessions/{session_id}/answers", json=click_body())
    assert client.post(f"/api/sessions/{session_id}/next").json()["done"] is True
    assert "decide_next" not in [stage for stage, _ in llm.asked]


def test_a_part_that_never_passes_is_left_out_and_the_session_goes_on(scripted_sessions):
    bad = demo_draft()
    bad["hide"] = ["spleen"]
    scripted_sessions(
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **bad)) for _ in range(MAX_HAND_INS)],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    session_id = client.post("/api/sessions", json={"request": "x"}).json()["session_id"]
    reply_ = client.post(f"/api/sessions/{session_id}/next").json()
    assert reply_["part"]["kind"] == "click_case"
    assert [item["kind"] for item in reply_["plan"]] == ["click_case"]
    dropped = client.get(f"/api/sessions/{session_id}").json()["dropped"]
    assert len(dropped) == 1 and "spleen" in dropped[0]


def test_notes_are_read_before_planning(scripted_sessions):
    cited = [SimpleNamespace(type="page_location", start_page_number=2, end_page_number=2, cited_text="LAD = widow maker")]
    llm = scripted_sessions(
        notes=[reply(says("The LAD is called the widow maker.", cited))],
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
    )
    response = client.post("/api/sessions", json={"request": "x", "notes": {"filename": "lecture_07.pdf", "data": "JVBERi0xLjcK"}})
    assert response.status_code == 200
    assert [stage for stage, _ in llm.asked][:2] == ["notes", "submit_plan"]
    assert "The LAD is called the widow maker. (page 2)" in llm.asked[1][1][0]["content"]


def test_a_failure_of_claude_at_the_start_is_reported_in_words(scripted_sessions):
    scripted_sessions(submit_plan=[LLMError("The Anthropic API key was not accepted. Check ANTHROPIC_API_KEY in .env.")])
    response = client.post("/api/sessions", json={"request": "x"})
    assert response.status_code == 502
    assert response.json()["detail"] == "The tutor could not do that: The Anthropic API key was not accepted. Check ANTHROPIC_API_KEY in .env."


def test_a_failure_nobody_foresaw_still_reaches_the_browser_with_a_reason(scripted_sessions):
    """A bare 500 cannot be read by the browser, which then reports that the backend can't be reached."""
    scripted_sessions(submit_plan=[RuntimeError("the sky fell")])
    response = client.post("/api/sessions", json={"request": "x"})
    assert response.status_code == 502
    assert response.json()["detail"] == "The tutor could not do that: an unexpected error (RuntimeError: the sky fell)"


def test_a_failure_while_building_a_part_is_reported_and_the_next_try_builds_it(scripted_sessions):
    scripted_sessions(
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[RuntimeError("the sky fell"), reply(call("submit_demonstration", **demo_draft()))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    session_id = client.post("/api/sessions", json={"request": "x"}).json()["session_id"]
    failed = client.post(f"/api/sessions/{session_id}/next")
    assert failed.status_code == 502 and "RuntimeError" in failed.json()["detail"]
    assert client.post(f"/api/sessions/{session_id}/next").json()["part"]["kind"] == "demonstration"


def test_the_app_can_ask_where_sessions_come_from(monkeypatch):
    assert client.get("/api/tutor").json() == {"source": "sample"}
    monkeypatch.setattr(sessions.settings, "session_source", "agent")
    assert client.get("/api/tutor").json() == {"source": "agent"}


def test_the_sample_is_the_default_and_makes_no_calls():
    start = client.post("/api/sessions", json={"request": "x"}).json()
    state = client.get(f"/api/sessions/{start['session_id']}").json()
    assert (state["source"], state["claude_calls"]) == ("sample", 0)


# Asking the student before planning

VALVES_PLAN = {
    "can_show": ["Where each valve sits"],
    "words_only": [],
    "parts": [
        {"title": "The four valves", "kind": "demonstration", "intent": "Show all four."},
        {"title": "The aortic valve's leaflets", "kind": "demonstration", "intent": "Show its three leaflets."},
    ],
}


def ask(question="What does your exam cover?", options=("Coronary arteries", "Valves")):
    return reply(call("ask_student", question=question, options=list(options)))


def test_a_vague_request_gets_a_question_and_the_answer_shapes_the_plan():
    agent, llm = agent_with(submit_plan=[ask(), reply(call("submit_plan", **VALVES_PLAN))])
    brief = Brief(request="teach me about the exam I have tmr")

    question = agent.plan(brief)
    assert question.text == "What does your exam cover?" and question.options == ["Coronary arteries", "Valves"]
    assert brief.plan == []
    assert [tool["name"] for tool in llm.tools[0]][-3:] == ["ask_student", "answer_student", "submit_plan"]

    brief.conversation += [Turn("tutor", question.text), Turn("student", "Valves")]
    assert agent.plan(brief) is None
    # A plan with no case is fine when the topic has no blockage to find.
    assert [item.title for item in brief.plan] == ["The four valves", "The aortic valve's leaflets"]
    task = llm.asked[1][1][0]["content"]
    assert "- You said: What does your exam cover?" in task and "- The student said: Valves" in task


def test_after_two_questions_the_agent_can_only_plan():
    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", **VALVES_PLAN))])
    brief = Brief(request="help", conversation=[Turn("tutor", "Which topic?"), Turn("student", "not sure"), Turn("tutor", "Valves or arteries?"), Turn("student", "either")])
    assert agent.plan(brief) is None
    assert [tool["name"] for tool in llm.tools[0]][-2:] == ["answer_student", "submit_plan"]
    assert "You have asked enough questions" in llm.asked[0][1][0]["content"]


def test_a_question_with_too_many_or_too_few_options_is_sent_back():
    """The app shows the options as buttons and adds "Other" after them, so there are three, or two if only two fit."""
    for options in (["a", "b", "c", "d"], ["a"], []):
        agent, llm = agent_with(submit_plan=[ask(options=options), ask()])
        assert agent.plan(Brief(request="exam")).options == ["Coronary arteries", "Valves"]
        assert "options: give 3 answers" in llm.last_results("submit_plan")[0]["content"]


def test_three_options_are_accepted_and_the_agents_own_other_is_dropped():
    """The app adds "Other" itself, with a box to type in; one from the agent would be there twice."""
    agent, _ = agent_with(submit_plan=[ask(options=["Coronary arteries", "Valves", "Chambers", "Other (please say)"])])
    assert agent.plan(Brief(request="exam")).options == ["Coronary arteries", "Valves", "Chambers"]
    agent, _ = agent_with(submit_plan=[ask(options=["Coronary arteries", "Something else", "Other vessels of the heart"])])
    assert agent.plan(Brief(request="exam")).options == ["Coronary arteries", "Other vessels of the heart"]


def test_the_question_tool_says_how_many_options_to_give():
    from app.agent_tools import ASK_STUDENT_TOOL

    options = ASK_STUDENT_TOOL["input_schema"]["properties"]["options"]
    assert (options["minItems"], options["maxItems"]) == (2, 3)


def test_a_session_can_open_with_a_question_and_plan_after_the_reply(scripted_sessions):
    scripted_sessions(
        submit_plan=[ask(), reply(call("submit_plan", **VALVES_PLAN))],
        # Both parts of the plan are built at once, as soon as it exists.
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft())), reply(call("submit_demonstration", **demo_draft()))],
    )
    opened = client.post("/api/sessions", json={"request": "teach me about the exam I have tmr"}).json()
    session_id = opened["session_id"]
    assert opened["question"] == {"text": "What does your exam cover?", "options": ["Coronary arteries", "Valves"]}
    assert "plan" not in opened

    # Nothing can be fetched until the question is answered.
    assert client.post(f"/api/sessions/{session_id}/next").status_code == 409

    planned = client.post(f"/api/sessions/{session_id}/reply", json={"text": "Valves"}).json()
    assert [item["title"] for item in planned["plan"]] == ["The four valves", "The aortic valve's leaflets"]
    assert client.get(f"/api/sessions/{session_id}").json()["conversation"] == ["tutor: What does your exam cover?", "student: Valves"]
    assert client.post(f"/api/sessions/{session_id}/next").json()["part"]["kind"] == "demonstration"

    # Once there is a plan, a reply is refused.
    assert client.post(f"/api/sessions/{session_id}/reply", json={"text": "more"}).status_code == 409


def test_a_failed_reply_can_be_tried_again_without_repeating_it(scripted_sessions):
    llm = scripted_sessions(submit_plan=[ask(), LLMError("overloaded"), reply(call("submit_plan", **VALVES_PLAN))])
    session_id = client.post("/api/sessions", json={"request": "exam"}).json()["session_id"]
    failed = client.post(f"/api/sessions/{session_id}/reply", json={"text": "Valves"})
    assert failed.status_code == 502 and "overloaded" in failed.json()["detail"]
    assert client.post(f"/api/sessions/{session_id}/reply", json={"text": "Valves"}).status_code == 200
    assert llm.asked[-1][1][0]["content"].count("The student said: Valves") == 1


def test_the_sample_never_asks_and_refuses_a_reply():
    opened = client.post("/api/sessions", json={"request": "exam"}).json()
    assert opened["plan"] and "question" not in opened
    assert client.post(f"/api/sessions/{opened['session_id']}/reply", json={"text": "Valves"}).status_code == 409


# Talking with the student mid-session

RCA_STATEMENT = {"text": "The right coronary artery runs down the right coronary sulcus.", "source": {"type": "atlas", "article": "Right coronary artery", "quote": RCA_QUOTE}}


def answer(**fields):
    return reply(call("answer_student", **({"statements": [RCA_STATEMENT], "point_to": [RCA]} | fields)))


def test_a_question_is_answered_with_checked_sources_and_what_is_selected_is_passed_on():
    agent, llm = agent_with(answer_student=[answer(statements=[{"text": "From memory.", "source": {"type": "atlas", "article": "Right coronary artery", "quote": "not in the article at all, made up"}}]), answer()])
    brief = Brief(request="coronary arteries", plan=[DEMO_ITEM])
    reply_ = agent.chat(brief, "where does this one run?", [RCA], "Where the right coronary artery runs")

    assert [s.text for s in reply_.statements] == [RCA_STATEMENT["text"]]
    assert reply_.statements[0].source.type == "atlas" and reply_.point_to == [RCA] and reply_.new_plan is None
    task = llm.asked[0][1][0]["content"]
    assert "The student says: where does this one run?" in task
    assert f"Right coronary artery ({RCA})" in task and '"Where the right coronary artery runs"' in task
    assert "word for word" in llm.last_results("answer_student")[0]["content"]
    # Recording the exchange is left to the caller.
    assert brief.conversation == []


def test_an_answer_pointing_at_something_not_on_the_model_is_sent_back():
    agent, llm = agent_with(answer_student=[answer(point_to=["spleen"]), answer()])
    agent.chat(Brief(request="x"), "what is this?", [], None)
    assert '"spleen" is not a structure' in llm.last_results("answer_student")[0]["content"]


def test_the_session_takes_a_new_direction_from_the_chat(scripted_sessions):
    llm = scripted_sessions(
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft())), reply(call("submit_demonstration", **demo_draft("The four valves")))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
        answer_student=[
            answer(),
            answer(new_plan=[{"title": "The four valves", "kind": "demonstration", "intent": "Show them."}]),
        ],
    )
    session_id = client.post("/api/sessions", json={"request": "coronary arteries"}).json()["session_id"]
    first = client.post(f"/api/sessions/{session_id}/next").json()["part"]

    asked = client.post(f"/api/sessions/{session_id}/chat", json={"text": "where does it run?", "selected": [RCA], "part_id": first["id"]}).json()
    assert asked["statements"][0]["text"] == RCA_STATEMENT["text"] and asked["point_to"] == [RCA]
    assert asked["plan_changed"] is False and [i["kind"] for i in asked["plan"]] == ["demonstration", "click_case"]

    turned = client.post(f"/api/sessions/{session_id}/chat", json={"text": "can we do valves instead?"}).json()
    assert turned["plan_changed"] is True
    # The part already given stays; everything after it is replaced.
    assert [i["title"] for i in turned["plan"]] == [first["title"], "The four valves"]
    nxt = client.post(f"/api/sessions/{session_id}/next").json()
    assert nxt["part"]["title"] == "The four valves" and nxt["part"]["id"].startswith("c")

    state = client.get(f"/api/sessions/{session_id}").json()
    assert state["conversation"][0] == "student: where does it run?" and state["conversation"][2] == "student: can we do valves instead?"
    # The second question saw the first exchange.
    assert "The student said: where does it run?" in [m for s, m in llm.asked if s == "answer_student"][-1][0]["content"]


def test_chat_is_refused_before_the_plan_and_by_the_sample(scripted_sessions):
    scripted_sessions(submit_plan=[ask()])
    waiting = client.post("/api/sessions", json={"request": "exam"}).json()["session_id"]
    assert client.post(f"/api/sessions/{waiting}/chat", json={"text": "hi"}).status_code == 409


def test_the_sample_refuses_chat_in_words():
    session_id = client.post("/api/sessions", json={"request": "exam"}).json()["session_id"]
    refused = client.post(f"/api/sessions/{session_id}/chat", json={"text": "what is this?"})
    assert refused.status_code == 409 and "switched off" in refused.json()["detail"]


# Exploring: answering instead of planning

def test_a_plain_question_is_answered_and_nothing_is_planned():
    agent, llm = agent_with(submit_plan=[answer(new_plan=[{"title": "x", "kind": "demonstration", "intent": ""}])])
    brief = Brief(request="how does blood flow in the right coronary artery?")
    opened = agent.plan(brief)
    assert [s.text for s in opened.statements] == [RCA_STATEMENT["text"]] and opened.point_to == [RCA]
    # A plan can't ride along with an opening answer.
    assert opened.new_plan is None and brief.plan == []
    assert "If they ask a question" in llm.asked[0][1][0]["content"]


def test_a_question_opens_an_exploring_session_that_can_turn_into_a_guided_one(scripted_sessions):
    scripted_sessions(
        submit_plan=[answer()],
        answer_student=[answer(point_to=[]), answer(new_plan=[{"title": "Where the right coronary artery runs", "kind": "demonstration", "intent": "Show it."}])],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
    )
    opened = client.post("/api/sessions", json={"request": "how does blood flow in the right coronary artery?"}).json()
    session_id = opened["session_id"]
    assert opened["plan"] == [] and opened["answer"]["point_to"] == [RCA]
    assert opened["answer"]["statements"][0]["text"] == RCA_STATEMENT["text"]

    explored = client.post(f"/api/sessions/{session_id}/chat", json={"text": "and this one?", "selected": [LAD, CIRCUMFLEX]}).json()
    assert explored["plan"] == [] and explored["plan_changed"] is False

    guided = client.post(f"/api/sessions/{session_id}/chat", json={"text": "ok quiz me on it"}).json()
    assert guided["plan_changed"] is True and [i["kind"] for i in guided["plan"]] == ["demonstration"]
    assert client.post(f"/api/sessions/{session_id}/next").json()["part"]["kind"] == "demonstration"
    conversation = client.get(f"/api/sessions/{session_id}").json()["conversation"]
    assert conversation[0] == "student: how does blood flow in the right coronary artery?" and len(conversation) == 6


def test_what_was_selected_when_the_student_asked_goes_to_the_tutor_with_the_request(scripted_sessions):
    llm = scripted_sessions(submit_plan=[answer()])
    client.post("/api/sessions", json={"request": "what does this supply?", "selected": [RCA, "spleen"]})
    task = llm.asked[0][1][0]["content"]
    # Something the model doesn't have is dropped.
    assert f"they had selected on the model: Right coronary artery ({RCA})." in task and "spleen" not in task


def test_a_selection_sent_with_no_request_is_not_kept(scripted_sessions):
    llm = scripted_sessions(answer_student=[answer()])
    opened = client.post("/api/sessions", json={"request": "", "selected": [LAD]}).json()
    client.post(f"/api/sessions/{opened['session_id']}/chat", json={"text": "what is this?", "selected": [RCA]})
    assert "When they asked" not in llm.asked[0][1][0]["content"]


def test_the_selection_asked_about_is_saved_with_the_session():
    from app.sessions import _dump_brief, _restore_brief

    saved = _dump_brief(Brief(request="what does this supply?", selected=[RCA]))
    assert _restore_brief("s1", saved).selected == [RCA]
    # A session saved before the selection went with the request.
    del saved["selected"]
    assert _restore_brief("s1", saved).selected == []


def test_exploring_with_no_request_costs_nothing_until_the_student_asks(scripted_sessions):
    llm = scripted_sessions(answer_student=[answer()])
    opened = client.post("/api/sessions", json={"request": ""}).json()
    assert opened["plan"] == [] and llm.asked == []
    asked = client.post(f"/api/sessions/{opened['session_id']}/chat", json={"text": "what is this?", "selected": [RCA]}).json()
    assert asked["point_to"] == [RCA]
    assert "opened the model to explore" in llm.asked[0][1][0]["content"]


# Code animations

ANIMATION_ITEM = PlannedPart("p3-flow", "Watch: blood through the right side", "code_animation", "Follow the blood from the veins to the lungs.")
ANIMATION_CODE = "return { enter(step) { lumen.label(step ? 'right_ventricle' : 'right_atrium'); }, update(t, dt) {} };"
ANIMATION_PLAN = {
    "can_show": ["Blood passing through the right side of the heart"],
    "words_only": [],
    "parts": [
        {"title": "Watch: blood through the right side", "kind": "code_animation", "intent": "Follow the blood."},
        {"title": "Where the right coronary artery runs", "kind": "demonstration", "intent": "Show its course."},
    ],
}


def animation_draft(code=ANIMATION_CODE):
    return {
        "title": "Blood through the right side",
        "view": {"look_at": ["right_atrium", "right_ventricle"]},
        "hide": [],
        "statements": [],
        "steps": [
            {"title": "Into the atrium", "statements": [copy.deepcopy(RCA_STATEMENT_DRAFT)], "seconds": 6},
            {"title": "Into the ventricle", "statements": [own("The tricuspid valve opens as the ventricle relaxes.")], "seconds": 8},
        ],
        "code": code,
    }


class Trials:
    """Stands in for running the code in Node: answers with what it is told to find, and remembers what it was given."""

    def __init__(self, *found):
        self.found = list(found)  # what each trial in turn reports; once these run out, nothing
        self.ran = []

    def __call__(self, code, seconds, tried_region, notes=None):
        self.ran.append((code, list(seconds)))
        self.notes = notes
        assert tried_region is region
        return self.found.pop(0) if self.found else []


def animator(trials, **replies):
    llm = Scripted(**replies)
    return Agent(llm, region, articles, Usage(), trial=trials), llm


def test_an_animation_is_tried_out_before_it_is_accepted():
    trials = Trials()
    agent, llm = animator(trials, submit_code_animation=[reply(call("submit_code_animation", **animation_draft()))])
    part = agent.build(Brief(request="x"), ANIMATION_ITEM)

    assert isinstance(part, CodeAnimation)
    assert (part.id, part.title, part.code) == ("p3-flow", "Watch: blood through the right side", ANIMATION_CODE)
    assert trials.ran == [(ANIMATION_CODE, [6, 8])]
    # Each step's notes go with it, for the log of steps that don't show what they name.
    assert trials.notes == [[statement.text for statement in step.statements] for step in part.steps]
    # What its steps say is checked like any statement: the quote was found and the link filled in.
    assert part.steps[0].statements[0].source.url == "https://en.wikipedia.org/wiki/Right_coronary_artery"
    assert part.steps[1].statements[0].source.type == "tutor"
    assert {source.type for source in sources_used([part])} == {"atlas", "tutor"}
    # How to write one is given with this task only, not in the instructions every request carries.
    task = llm.asked[0][1][0]["content"]
    assert "# Writing a code animation" in task and "lumen.centerline(" in task
    assert "# Writing a code animation" not in agent.system and "code_animation: an animation you program" in agent.system


def test_other_kinds_of_part_are_not_told_how_to_write_an_animation():
    trials = Trials()
    agent, llm = animator(trials, submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))])
    agent.build(Brief(request="x"), DEMO_ITEM)
    assert "# Writing a code animation" not in llm.asked[0][1][0]["content"]
    assert trials.ran == []


def test_what_the_trial_finds_is_sent_back_and_the_fixed_code_is_tried_again():
    trials = Trials(['The code failed on entering step 2: lumen.label: "right_ventricel" is not a structure or a group on this model'])
    fixed = ANIMATION_CODE.replace("{} }", "{ lumen.scale('right_atrium', 0.95); } }")
    broken = ANIMATION_CODE.replace("right_ventricle", "right_ventricel")
    agent, llm = animator(
        trials,
        submit_code_animation=[reply(call("submit_code_animation", **animation_draft(broken))), reply(call("submit_code_animation", **animation_draft(fixed)))],
    )
    part = agent.build(Brief(request="x"), ANIMATION_ITEM)

    assert part.code == fixed and [code for code, _ in trials.ran] == [broken, fixed]
    sent_back = llm.last_results("submit_code_animation")[0]
    assert sent_back["is_error"] is True
    assert 'part.code: The code failed on entering step 2: lumen.label: "right_ventricel" is not a structure' in sent_back["content"]
    assert agent.usage.timings[0]["did"].startswith("submit_code_animation rejected: part.code: The code failed on entering step 2")


def test_an_animation_that_could_not_be_tried_is_let_through():
    trials = Trials(None)  # no Node on this machine
    agent, _ = animator(trials, submit_code_animation=[reply(call("submit_code_animation", **animation_draft()))])
    assert agent.build(Brief(request="x"), ANIMATION_ITEM).code == ANIMATION_CODE


@pytest.mark.parametrize(
    "spoil, reason",
    [
        (lambda d: d.update(code="fetch('https://example.com'); " + ANIMATION_CODE), "part.code: uses fetch, which an animation may not"),
        (lambda d: d.update(code=ANIMATION_CODE + "//" + "x" * MAX_AGENT_CODE_CHARS), "characters long; keep it under 16,000"),
        (lambda d: d.update(code=""), "part.code: String should have at least 1 character"),
        (lambda d: d.update(steps=d["steps"][:1]), "part.steps: List should have at least 2 items"),
        (lambda d: d["steps"][1].update(statements=[]), "part.steps.1.statements: List should have at least 1 item"),
        (lambda d: d["steps"][1].update(seconds=90), "part.steps.1.seconds: Input should be less than or equal to 30"),
        (lambda d: d["steps"][0]["statements"][0].update(source={"type": "atlas", "article": "Right coronary artery", "quote": "The heart is a pump with four chambers."}), "part.steps[0].statements[0].source.quote: this is not in"),
        (lambda d: d["steps"][1]["statements"][0].update(text="The valve ring is about 30 mm across."), "part.steps[1].statements[0].text: gives a length"),
        (lambda d: d["view"].update(look_at=["spleen"]), '"spleen" is not a structure'),
    ],
)
def test_an_animation_with_a_fault_that_reading_finds_is_sent_back_without_being_run(spoil, reason):
    flawed = animation_draft()
    spoil(flawed)
    trials = Trials()
    agent, llm = animator(trials, submit_code_animation=[reply(call("submit_code_animation", **flawed)), reply(call("submit_code_animation", **animation_draft()))])
    agent.build(Brief(request="x"), ANIMATION_ITEM)
    assert reason in llm.last_results("submit_code_animation")[0]["content"]
    assert len(trials.ran) == 1  # only the sound one was run


def test_code_that_never_passes_its_trial_is_given_up_on():
    trials = Trials(*(["The code failed 0.5 s into step 1: boom"] for _ in range(MAX_HAND_INS)))
    agent, llm = animator(trials, submit_code_animation=[reply(call("submit_code_animation", **animation_draft())) for _ in range(MAX_HAND_INS)])
    with pytest.raises(AgentError, match="boom"):
        agent.build(Brief(request="x"), ANIMATION_ITEM)
    assert len(llm.asked) == len(trials.ran) == MAX_HAND_INS


def test_a_plan_may_hold_one_animation_and_no_more():
    two = {**ANIMATION_PLAN, "parts": [ANIMATION_PLAN["parts"][0], {**ANIMATION_PLAN["parts"][0], "title": "Watch: the left side"}]}
    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", **two)), reply(call("submit_plan", **ANIMATION_PLAN))])
    brief = Brief(request="How does blood get through the heart?")
    agent.plan(brief)
    assert [item.kind for item in brief.plan] == ["code_animation", "demonstration"]
    assert "there are 2 code animations; plan at most 1" in llm.last_results("submit_plan")[0]["content"]


def test_later_parts_are_told_what_an_animations_steps_said():
    trials = Trials()
    agent, llm = animator(
        trials,
        submit_code_animation=[reply(call("submit_code_animation", **animation_draft()))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
    )
    brief = Brief(request="x")
    brief.built.append(agent.build(brief, ANIMATION_ITEM))
    agent.build(brief, DEMO_ITEM)
    assert "The tricuspid valve opens as the ventricle relaxes." in llm.asked[1][1][0]["content"]


def test_an_animation_that_stopped_in_the_browser_is_rewritten_from_what_the_browser_said():
    trials = Trials()
    fixed = ANIMATION_CODE.replace("{} }", "{ lumen.scale('right_atrium', 0.95); } }")
    agent, llm = animator(trials, submit_code_animation=[reply(call("submit_code_animation", **animation_draft())), reply(call("submit_code_animation", **animation_draft(fixed)))])
    brief = Brief(request="x")
    part = agent.build(brief, ANIMATION_ITEM)
    repaired = agent.repair(brief, part, "TypeError: Cannot read properties of undefined (reading 'toArray')")

    assert (repaired.id, repaired.title, repaired.code) == (part.id, part.title, fixed)
    task = llm.asked[1][1][0]["content"]
    assert "Cannot read properties of undefined (reading 'toArray')" in task
    assert ANIMATION_CODE in task and "1. Into the ventricle (8 s)" in task and "# Writing a code animation" in task
    assert [code for code, _ in trials.ran] == [ANIMATION_CODE, fixed]
    assert agent.usage.timings[-1]["stage"] == "repair p3-flow"


def animated_session(monkeypatch, trials, demonstrations=1, **replies):
    """A session from the agent whose plan opens with an animation. Returns its id and the animation as the browser got it."""
    demos = [reply(call("submit_demonstration", **demo_draft())) for _ in range(demonstrations)]
    llm = Scripted(submit_plan=[reply(call("submit_plan", **ANIMATION_PLAN))], submit_demonstration=demos, **replies)
    monkeypatch.setattr(sessions.settings, "session_source", "agent")
    monkeypatch.setattr(sessions, "make_agent", lambda usage: Agent(llm, region, articles, usage, trial=trials))
    session_id = client.post("/api/sessions", json={"request": "How does blood get through the right side of the heart?"}).json()["session_id"]
    part = client.post(f"/api/sessions/{session_id}/next").json()["part"]
    assert part["kind"] == "code_animation" and [step["title"] for step in part["steps"]] == ["Into the atrium", "Into the ventricle"]
    return session_id, part


def test_the_browser_can_have_a_stopped_animation_rewritten_once(monkeypatch):
    fixed = ANIMATION_CODE.replace("{} }", "{ lumen.scale('right_atrium', 0.95); } }")
    # Two demonstrations: the one being built ahead is lost when the session is loaded from the store, and built again.
    session_id, part = animated_session(
        monkeypatch, Trials(), demonstrations=2, submit_code_animation=[reply(call("submit_code_animation", **animation_draft())), reply(call("submit_code_animation", **animation_draft(fixed)))]
    )
    url = f"/api/sessions/{session_id}/parts/{part['id']}/repair"

    rewritten = client.post(url, json={"error": "lumen.note: at most 6 notes can show at once"})
    assert rewritten.status_code == 200
    assert rewritten.json()["part"] == {**part, "code": fixed}
    # It gets one go: a second failure is the student's to read.
    again = client.post(url, json={"error": "still wrong"})
    assert again.status_code == 409 and "already rewritten this animation once" in again.json()["detail"]
    # The session carries on from the rewritten part, and survives being loaded from the store.
    sessions._sessions.pop(session_id)
    assert client.post(url, json={"error": "still wrong"}).status_code == 409
    assert client.post(f"/api/sessions/{session_id}/next").json()["part"]["kind"] == "demonstration"
    assert client.get(f"/api/sessions/{session_id}").json()["parts_sent"] == 2


def test_a_rewrite_that_fails_is_reported_and_not_tried_again(monkeypatch):
    trials = Trials([], *(["The code failed 0.5 s into step 1: boom"] for _ in range(MAX_HAND_INS)))
    replies = [reply(call("submit_code_animation", **animation_draft())) for _ in range(1 + MAX_HAND_INS)]
    session_id, part = animated_session(monkeypatch, trials, submit_code_animation=replies)
    url = f"/api/sessions/{session_id}/parts/{part['id']}/repair"

    failed = client.post(url, json={"error": "boom"})
    assert failed.status_code == 502 and "boom" in failed.json()["detail"]
    assert client.post(url, json={"error": "boom"}).status_code == 409


def test_only_an_animation_the_agent_wrote_can_be_rewritten(monkeypatch):
    session_id, _ = animated_session(monkeypatch, Trials(), submit_code_animation=[reply(call("submit_code_animation", **animation_draft()))])
    demo = client.post(f"/api/sessions/{session_id}/next").json()["part"]
    assert client.post(f"/api/sessions/{session_id}/parts/{demo['id']}/repair", json={"error": "x"}).status_code == 409
    assert client.post(f"/api/sessions/{session_id}/parts/nothing/repair", json={"error": "x"}).status_code == 409
    assert client.post(f"/api/sessions/{session_id}/parts/{demo['id']}/repair", json={"error": ""}).status_code == 422

    monkeypatch.setattr(sessions.settings, "session_source", "sample")
    sample_id = client.post("/api/sessions", json={"request": "x"}).json()["session_id"]
    refused = client.post(f"/api/sessions/{sample_id}/parts/right-heart-flow/repair", json={"error": "x"})
    assert refused.status_code == 409 and "written by hand" in refused.json()["detail"]


def test_a_reply_that_is_thrown_away_is_still_counted():
    """Claude answered, the reply was cut off, and it was paid for: the session's usage must say so."""

    class CutOff:
        def ask(self, *, system, messages, tools=None):
            error = LLMError("Claude ran out of room before finishing its reply.")
            error.usage = SimpleNamespace(input_tokens=10, output_tokens=40_000, cache_read_input_tokens=5, cache_creation_input_tokens=0)
            raise error

    usage = Usage()
    agent = Agent(CutOff(), get_region(), get_articles(), usage)
    with pytest.raises(LLMError):
        agent._ask([{"role": "user", "content": "x"}])
    assert (usage.calls, usage.output_tokens, usage.input_tokens, usage.cache_read_tokens) == (1, 40_000, 10, 5)


# Asking about the step of an animation

def test_a_question_asked_from_a_step_of_an_animation_tells_the_agent_that_step():
    agent, llm = agent_with(answer_student=[answer()])
    step = StepAsked(number=2, of=3, title="Into the ventricle", notes=["The tricuspid valve opens.", "The ventricle fills."])
    agent.chat(Brief(request="x"), "why does it go that way?", [RCA], "Blood through the right side", step)
    task = llm.asked[0][1][0]["content"]
    assert 'step 2 of 3 of its animation, "Into the ventricle"' in task
    assert "The tricuspid valve opens. The ventricle fills." in task


def test_a_question_without_a_step_says_nothing_of_one():
    agent, llm = agent_with(answer_student=[answer()])
    agent.chat(Brief(request="x"), "what is this?", [], "Blood through the right side")
    assert "of its animation" not in llm.asked[0][1][0]["content"]


class _Listening:
    """Stands in for the agent in a session: remembers how chat was called."""

    def __init__(self):
        self.asked = []

    def chat(self, brief, text, selected, on_screen, on_step=None):
        self.asked.append((on_screen, on_step))
        return ChatAnswer(statements=[], point_to=[], new_plan=None)


def test_the_session_passes_on_the_step_of_the_animation_on_screen_and_ignores_others():
    steps = [
        {"title": "Into the atrium", "statements": [own("The venae cavae empty into the right atrium.")], "seconds": 6},
        {"title": "Into the ventricle", "statements": [own("The tricuspid valve opens as the ventricle relaxes.")], "seconds": 8},
    ]
    animation = PART_ADAPTER.validate_python(
        {**animation_draft(), "id": "p3-flow", "kind": "code_animation", "view": {"look_at": ["right_atrium"], "side": "anterior"}, "steps": steps}
    )
    demo = SimpleNamespace(id="p1-demo", title="Where the right coronary artery runs")  # any part that is not an animation
    listening = _Listening()
    tutor = sessions.AgentTutor(listening, Brief(request="x", built=[demo, animation]))

    tutor.chat("why?", [], "p3-flow", 1)
    tutor.chat("why?", [], "p3-flow", 7)  # a step the part doesn't have
    tutor.chat("why?", [], "p1-demo", 0)  # not an animation
    tutor.chat("why?", [], "p3-flow")

    asked, beyond, demo_step, without = listening.asked
    assert asked == ("Blood through the right side", StepAsked(number=2, of=2, title="Into the ventricle", notes=["The tricuspid valve opens as the ventricle relaxes."]))
    assert beyond == ("Blood through the right side", None) and without == ("Blood through the right side", None)
    assert demo_step[1] is None


def test_a_step_counted_below_zero_is_refused():
    assert client.post("/api/sessions/anything/chat", json={"text": "hi", "step": -1}).status_code == 422
