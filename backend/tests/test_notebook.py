"""The session notebook: quotes checked once are offered to later work, so it needn't look them up again."""

from fastapi.testclient import TestClient

from app import agent as agent_module
from app import sessions
from app.agent import Brief, Checked, PlannedPart
from app.main import app
from tests.test_agent import (  # noqa: F401 (scripted_sessions is a fixture)
    CIRCUMFLEX_QUOTE,
    DEMO_ITEM,
    PLAN,
    RCA_QUOTE,
    agent_with,
    call,
    case_draft,
    demo_draft,
    reply,
    scripted_sessions,
)

client = TestClient(app)
RCA_ARTICLE = "Right coronary artery"


def task_of(llm, stage):
    """The task the agent was given the first time it asked at this stage."""
    return next(messages for s, messages in llm.asked if s == stage)[0]["content"]


def test_quotes_in_an_accepted_part_go_in_the_notebook_and_later_work_is_shown_them():
    second = demo_draft("The right coronary artery again")
    agent, llm = agent_with(submit_demonstration=[reply(call("submit_demonstration", **demo_draft())), reply(call("submit_demonstration", **second))])
    brief = Brief(request="Prepare me")
    brief.built.append(agent.build(brief, DEMO_ITEM))

    assert brief.notebook == [Checked("atlas", RCA_QUOTE, article=RCA_ARTICLE, said="The right coronary artery runs down the right coronary sulcus.")]
    assert "Quotes already checked" not in task_of(llm, "submit_demonstration")

    agent.build(brief, PlannedPart("p2-again", "The right coronary artery again", "demonstration", "Again."))
    later = [messages for s, messages in llm.asked if s == "submit_demonstration"][1][0]["content"]
    assert "Quotes already checked against their source in this session" in later
    assert f'- atlas, article "{RCA_ARTICLE}": "{RCA_QUOTE}"' in later


def test_a_rejected_hand_in_adds_nothing_to_the_notebook():
    bad = demo_draft()
    bad["hide"] = ["spleen"]
    bad["statements"] = [{"text": "The circumflex supplies the back and side.", "source": {"type": "atlas", "article": "Circumflex artery of heart", "quote": CIRCUMFLEX_QUOTE}}]
    agent, _ = agent_with(submit_demonstration=[reply(call("submit_demonstration", **bad)), reply(call("submit_demonstration", **demo_draft()))])
    brief = Brief(request="x")
    agent.build(brief, DEMO_ITEM)
    assert [checked.article for checked in brief.notebook] == [RCA_ARTICLE]


def test_the_notebook_keeps_each_quote_once_and_only_the_newest(monkeypatch):
    monkeypatch.setattr(agent_module, "MAX_NOTEBOOK", 2)
    agent, _ = agent_with()
    brief = Brief(request="x")
    quotes = [Checked("atlas", f"Quote number {n} long enough.", article="A") for n in range(3)]
    agent._note(brief, [quotes[0], Checked("atlas", "quote NUMBER 0 long  enough.", article="A")])
    assert len(brief.notebook) == 1
    agent._note(brief, quotes[1:])
    assert brief.notebook == quotes[1:]


def planned_with_evidence(*evidence):
    parts = [dict(part) for part in PLAN["parts"]]
    parts[0]["evidence"] = list(evidence)
    return {**PLAN, "parts": parts}


def test_quotes_the_planner_gives_reach_the_builder_and_wrong_ones_are_dropped_without_rejecting_the_plan():
    good = {"type": "atlas", "article": RCA_ARTICLE, "quote": RCA_QUOTE, "for": "its course"}
    wrong = {"type": "atlas", "article": RCA_ARTICLE, "quote": "The right coronary artery is the largest vessel in the body."}
    agent, llm = agent_with(
        submit_plan=[reply(call("submit_plan", **planned_with_evidence(good, wrong)))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
    )
    brief = Brief(request="Prepare me")
    assert agent.plan(brief) is None  # accepted on the first hand-in
    assert brief.plan[0].evidence == [Checked("atlas", RCA_QUOTE, article=RCA_ARTICLE, said="its course")]
    assert brief.plan[1].evidence == []

    agent.build(brief, brief.plan[0])
    task = task_of(llm, "submit_demonstration")
    assert "Quotes the planner already checked for this part" in task
    assert f'"{RCA_QUOTE}" (used for: its course)' in task
    assert "largest vessel" not in task


def test_the_notebook_and_planned_quotes_are_saved_with_the_session(scripted_sessions):
    good = {"type": "atlas", "article": RCA_ARTICLE, "quote": RCA_QUOTE}
    scripted_sessions(
        submit_plan=[reply(call("submit_plan", **planned_with_evidence(good)))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    session_id = client.post("/api/sessions", json={"request": "Prepare me"}).json()["session_id"]
    client.post(f"/api/sessions/{session_id}/next")
    sessions._sessions.clear()
    brief = sessions._find(session_id).tutor.brief
    assert brief.plan[0].evidence[0].quote == RCA_QUOTE
    assert {checked.article for checked in brief.notebook} >= {RCA_ARTICLE}
