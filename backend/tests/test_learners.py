"""What the tutor remembers about a student from one session to the next (app/learners.py)."""

from fastapi.testclient import TestClient

from app import learners, sessions
from app.agent import Agent
from app.articles import get_articles
from app.learners import MAX_MISSES, LearnerMemory
from app.main import app
from app.region import get_region
from app.session_schemas import ChoiceAnswer, ClickAnswer
from app.sessions import load_sample
from tests.test_agent import PLAN, Scripted, call, case_draft, demo_draft, reply

client = TestClient(app)
region = get_region()
LEARNER = "3f2b8c1e-5d4a-4e6b-9a7c-1b2d3e4f5a6b"
LAD = "anterior_interventricular_artery"
DAY = 86400


def sample_part(part_id):
    return next(part for part in load_sample().parts if part.id == part_id)


def pick(choice, correct, attempt=1, part_id="name-the-artery"):
    return ChoiceAnswer(part_id=part_id, attempt=attempt, choice=choice, correct=correct, seconds=3.0)


def click(at, correct, attempt=1, part_id="case-septum"):
    return ClickAnswer(part_id=part_id, attempt=attempt, structure_id=LAD, point=(0, 0, 0), piece=f"{LAD}.0", at=at, correct=correct, seconds=5.0)


# The memory itself


def test_wrong_picks_on_one_question_make_one_miss_and_a_right_pick_marks_it_solved():
    memory = LearnerMemory()
    question = sample_part("name-the-artery")
    memory.answered("s1", "Coronary arteries", question, pick(1, False), region, now=0)
    memory.answered("s1", "Coronary arteries", question, pick(2, False, attempt=2), region, now=1)
    memory.answered("s1", "Coronary arteries", question, pick(0, True, attempt=3), region, now=2)
    [miss] = memory.misses
    assert miss.picked == ["Left anterior descending artery", "Circumflex artery"]
    assert miss.right == "Right coronary artery"
    assert miss.solved is True


def test_a_right_answer_first_time_is_not_a_miss():
    memory = LearnerMemory()
    memory.answered("s1", "x", sample_part("name-the-artery"), pick(0, True), region)
    assert memory.is_empty()


def test_a_wrong_click_is_put_in_words_with_where_it_landed_and_where_the_answer_was():
    memory = LearnerMemory()
    memory.answered("s1", "x", sample_part("case-septum"), click(0.08, False), region)
    [miss] = memory.misses
    assert miss.picked == ["Anterior interventricular artery, about 80 mm along it"]
    assert miss.right == "Anterior interventricular artery, 0 to 46 mm along it"
    assert miss.solved is False and miss.kind == "click_case"
    assert len(miss.question) <= learners.MAX_QUESTION_CHARS and miss.question.endswith("...")


def test_only_the_newest_misses_are_kept():
    memory = LearnerMemory()
    question = sample_part("name-the-artery")
    for n in range(MAX_MISSES + 5):
        memory.answered(f"s{n}", "x", question, pick(1, False), region, now=n)
    assert len(memory.misses) == MAX_MISSES
    assert memory.misses[0].session_id == f"s{MAX_MISSES + 4}"


def test_a_topic_named_again_takes_its_latest_verdict():
    memory = LearnerMemory()
    memory.summarised(solid=["Coronary origins"], shaky=["Placing a blockage"], now=0)
    memory.summarised(solid=["placing a  blockage"], shaky=[], now=1)
    assert [(t.name, t.status) for t in memory.topics] == [("placing a  blockage", "solid"), ("Coronary origins", "solid")]


def test_the_agent_is_told_the_topics_and_recent_mistakes_in_words():
    memory = LearnerMemory(sessions=2)
    memory.answered("s1", "x", sample_part("name-the-artery"), pick(1, False), region, now=0)
    memory.summarised(solid=["Coronary origins"], shaky=["Naming the arteries"], now=0)
    told = memory.describe(now=3 * DAY)
    assert "2 earlier sessions" in told
    assert "Worth another look, from earlier summaries: Naming the arteries." in told
    assert '3 days ago, "Name the artery" (Which artery is highlighted?)' in told
    assert 'picked "Left anterior descending artery". The answer: Right coronary artery. They never got it.' in told
    assert LearnerMemory().describe() == ""


# Through the session requests


def play_the_sample(learner_id=LEARNER):
    """A sample session with one wrong click on the case and one wrong pick on the question, then the summary."""
    session_id = client.post("/api/sessions", json={"request": "Coronary arteries", "learner_id": learner_id}).json()["session_id"]
    for _ in load_sample().parts:
        client.post(f"/api/sessions/{session_id}/next")
    client.post(f"/api/sessions/{session_id}/answers", json=click(0.08, False).model_dump(mode="json"))
    client.post(f"/api/sessions/{session_id}/answers", json=click(0.02, True, attempt=2).model_dump(mode="json"))
    client.post(f"/api/sessions/{session_id}/answers", json=pick(2, False).model_dump(mode="json"))
    client.post(f"/api/sessions/{session_id}/finish")
    return session_id


def test_a_session_fills_the_learners_memory():
    play_the_sample()
    kept = client.get(f"/api/learners/{LEARNER}").json()
    assert kept["sessions"] == 1
    assert [(m["part_id"], m["solved"]) for m in kept["misses"]] == [("name-the-artery", False), ("case-septum", True)]
    summary = load_sample().summary
    assert {t["name"] for t in kept["topics"]} == {*summary.solid, *summary.shaky}
    assert "Their most recent mistakes" in kept["told_to_tutor"]


def test_without_a_learner_id_nothing_is_remembered():
    client.post("/api/sessions", json={"request": "x"})
    assert client.get(f"/api/learners/{LEARNER}").json()["sessions"] == 0


def test_a_learner_can_be_forgotten():
    play_the_sample()
    assert client.delete(f"/api/learners/{LEARNER}").status_code == 204
    assert client.get(f"/api/learners/{LEARNER}").json()["misses"] == []


def test_a_learner_id_must_look_like_one():
    assert client.post("/api/sessions", json={"request": "x", "learner_id": "../etc"}).status_code == 422
    assert client.get("/api/learners/x").status_code == 422


def test_memory_that_cannot_be_saved_does_not_stop_the_session(monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(learners, "change", broken)
    session_id = client.post("/api/sessions", json={"request": "x", "learner_id": LEARNER}).json()["session_id"]
    assert client.post(f"/api/sessions/{session_id}/finish").status_code == 200


def test_the_next_session_plans_with_what_the_last_one_showed(monkeypatch):
    play_the_sample()  # the sample tutor; now switch to the agent for the second session
    llm = Scripted(
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    monkeypatch.setattr(sessions.settings, "session_source", "agent")
    monkeypatch.setattr(sessions, "make_agent", lambda usage: Agent(llm, region, get_articles(), usage))
    session_id = client.post("/api/sessions", json={"request": "Coronary arteries again", "learner_id": LEARNER}).json()["session_id"]

    asked = llm.asked[0][1][0]["content"]
    assert "From this student's earlier sessions" in asked
    assert 'picked "Circumflex artery". The answer: Right coronary artery' in asked
    assert "aim a part at it" in asked
    # Taken once, when the session started, and kept with it.
    assert sessions._sessions[session_id].tutor.brief.history in asked
    sessions._sessions.clear()
    assert "Circumflex artery" in sessions._find(session_id).tutor.brief.history


def test_a_first_session_says_nothing_about_earlier_ones(monkeypatch):
    llm = Scripted(submit_plan=[reply(call("submit_plan", **PLAN))], submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))], submit_click_case=[reply(call("submit_click_case", **case_draft()))])
    monkeypatch.setattr(sessions.settings, "session_source", "agent")
    monkeypatch.setattr(sessions, "make_agent", lambda usage: Agent(llm, region, get_articles(), usage))
    client.post("/api/sessions", json={"request": "x", "learner_id": LEARNER})
    assert "earlier sessions" not in llm.asked[0][1][0]["content"]
