"""Session modes and lengths: what the student picks shapes how many parts the plan has and what they are."""

import pytest
from fastapi.testclient import TestClient

from app import sessions, store
from app.agent import MAX_PLAN, MODE_NOTES, PLAN_SIZES, Brief
from app.main import app
from tests.test_agent import PLAN, agent_with, call, reply, scripted_sessions  # noqa: F401 (a fixture)

client = TestClient(app)


def question(n):
    return {"title": f"Question {n}", "kind": "multiple_choice", "intent": f"Point {n}."}


def plan_of(count):
    return {**PLAN, "parts": [question(n) for n in range(1, count + 1)]}


def test_every_mode_and_length_has_a_size_and_the_tools_allow_the_biggest():
    assert set(PLAN_SIZES) == {(m, n) for m in ("teach", "quiz", "exam") for n in ("short", "standard", "long")}
    assert all(2 <= fewest <= most <= MAX_PLAN for fewest, most in PLAN_SIZES.values())
    assert PLAN_SIZES[("teach", "standard")] == (2, 5)  # what sessions had before modes


def test_a_quiz_plan_too_short_for_its_length_is_sent_back():
    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", **plan_of(3))), reply(call("submit_plan", **plan_of(6)))])
    brief = Brief(request="Quiz me on the coronary arteries", mode="quiz", length="standard")
    agent.plan(brief)
    assert len(brief.plan) == 6
    rejected = llm.last_results("submit_plan")[0]
    assert rejected["is_error"] and "between 6 and 8 parts for this standard quiz session" in rejected["content"]


def test_a_long_exam_may_plan_ten_parts_but_a_teach_session_may_not():
    agent, _ = agent_with(submit_plan=[reply(call("submit_plan", **plan_of(10)))])
    exam = Brief(request="Exam practice", mode="exam", length="long")
    agent.plan(exam)
    assert len(exam.plan) == 10

    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", **plan_of(10))), reply(call("submit_plan", **plan_of(3)))])
    teach = Brief(request="Teach me")
    agent.plan(teach)
    assert len(teach.plan) == 3


@pytest.mark.parametrize("mode", ["quiz", "exam"])
def test_the_mode_is_told_to_every_task(mode):
    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", **plan_of(PLAN_SIZES[(mode, "standard")][0])))])
    agent.plan(Brief(request="Coronary arteries", mode=mode))
    task = llm.asked[0][1][0]["content"]
    task = task if isinstance(task, str) else " ".join(block.get("text", "") for block in task)
    assert MODE_NOTES[mode] in task and "multiple_choice or click_case" in task


def test_a_teach_session_reads_as_it_did_before_modes():
    agent, llm = agent_with(submit_plan=[reply(call("submit_plan", **PLAN))])
    agent.plan(Brief(request="Coronary arteries"))
    task = llm.asked[0][1][0]["content"]
    task = task if isinstance(task, str) else " ".join(block.get("text", "") for block in task)
    assert "quiz session" not in task and "exam practice" not in task.lower() and "Plan 2 to 5 parts" in task


def test_the_mode_is_kept_with_the_session_and_a_quiz_builds_further_ahead(monkeypatch, scripted_sessions):
    four = plan_of(4)
    scripted_sessions(submit_plan=[reply(call("submit_plan", **four))], )
    monkeypatch.setattr(sessions.AgentTutor, "prepare", lambda self, index: None)  # build nothing here
    session_id = client.post("/api/sessions", json={"request": "Quiz me", "mode": "quiz", "length": "short"}).json()["session_id"]
    saved = store.get_store().load(session_id)["tutor"]["brief"]
    assert (saved["mode"], saved["length"]) == ("quiz", "short")
    sessions._sessions.clear()
    tutor = sessions._find(session_id).tutor
    assert (tutor.brief.mode, tutor.brief.length) == ("quiz", "short")
    assert sessions.BUILD_AHEAD_BY_MODE.get(tutor.brief.mode, sessions.BUILD_AHEAD) == 3


def test_a_session_saved_before_modes_loads_as_a_standard_teach_session(monkeypatch, scripted_sessions):
    scripted_sessions(submit_plan=[reply(call("submit_plan", **PLAN))])
    monkeypatch.setattr(sessions.AgentTutor, "prepare", lambda self, index: None)
    session_id = client.post("/api/sessions", json={"request": "Prepare me"}).json()["session_id"]
    data = store.get_store().load(session_id)
    del data["tutor"]["brief"]["mode"], data["tutor"]["brief"]["length"]
    store.get_store().save(session_id, data)
    sessions._sessions.clear()
    brief = sessions._find(session_id).tutor.brief
    assert (brief.mode, brief.length) == ("teach", "standard")


def test_an_unknown_mode_is_refused():
    assert client.post("/api/sessions", json={"request": "x", "mode": "cram"}).status_code == 422
    assert client.post("/api/sessions", json={"request": "x", "length": "huge"}).status_code == 422
