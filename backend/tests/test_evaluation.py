"""The evaluation runner and its simulated student, driven against the app in-process (no server, no Claude)."""

import json

from fastapi.testclient import TestClient

from app import sessions
from app.main import app
from app.region import get_region
from evaluation import run
from evaluation.run import Job, load_topics, run_session
from evaluation.student import ANSWERERS, Student
from tests.test_agent import VALVES_PLAN, ask, call, demo_draft, reply, scripted_sessions  # noqa: F401 (a fixture)

client = TestClient(app)
region = get_region()
TOPIC = {"id": "blood-supply", "request": "Prepare me on the blood supply of the heart", "reply": "The coronary arteries"}


def sample_part(kind):
    return next(entry["part"] for entry in run_session(client, Job(TOPIC, "teach", "standard", "right"), region)["parts"] if entry["part"]["kind"] == kind)


def test_every_topic_has_an_id_a_request_and_a_reply():
    topics = load_topics()
    assert len({topic["id"] for topic in topics}) == len(topics) >= 10
    assert all(topic["request"] and topic["reply"] and topic["tests"] for topic in topics)


def test_a_student_who_knows_it_answers_right_first_time():
    record = run_session(client, Job(TOPIC, "teach", "standard", "right"), region)
    assert record["error"] is None and record["summary"] is not None
    answers = [answer for entry in record["parts"] for answer in entry["answers"]]
    assert answers and all(answer["correct"] and answer["attempt"] == 1 for answer in answers)
    assert record["state"]["answers"] == answers  # the backend got every one


def test_a_student_who_slips_gets_every_other_question_wrong_once_first():
    record = run_session(client, Job(TOPIC, "teach", "standard", "slips"), region)
    asked = [entry["answers"] for entry in record["parts"] if entry["part"]["kind"] in ANSWERERS]
    assert [[answer["correct"] for answer in answers] for answers in asked] == [[False, True], [True]]


def test_a_wrong_click_lands_on_a_near_miss_and_the_right_one_inside_the_answer():
    case = sample_part("click_case")
    wrong, right = ANSWERERS["click_case"](case, region, True)
    miss = case["feedback"]["near_misses"][0]["regions"][0]
    stretch = case["answer"]["regions"][0]
    assert wrong["piece"] == miss["piece"] and miss["from"] < wrong["at"] < miss["to"] and not wrong["correct"]
    assert right["piece"] == stretch["piece"] and stretch["from"] < right["at"] < stretch["to"] and right["correct"]


def test_a_wrong_pick_is_a_wrong_option_whatever_order_the_options_are_in():
    question = sample_part("multiple_choice")
    question["options"].reverse()
    wrong, right = ANSWERERS["multiple_choice"](question, region, True)
    assert not question["options"][wrong["choice"]]["correct"] and question["options"][right["choice"]]["correct"]


def test_a_part_that_asks_for_nothing_gets_no_answer():
    assert Student("slips").answers_for({"kind": "demonstration", "id": "d"}, region) == []


def test_the_tutors_question_is_answered_with_the_topics_reply(scripted_sessions):
    scripted_sessions(
        submit_plan=[ask(), reply(call("submit_plan", **VALVES_PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft())), reply(call("submit_demonstration", **demo_draft()))],
    )
    record = run_session(client, Job({**TOPIC, "reply": "Valves"}, "teach", "standard", "right"), region)
    assert record["questions"] == [{"question": {"text": "What does your exam cover?", "options": ["Coronary arteries", "Valves"]}, "reply": "Valves"}]
    assert record["state"]["conversation"] == ["tutor: What does your exam cover?", "student: Valves"]
    assert [entry["part"]["kind"] for entry in record["parts"]] == ["demonstration", "demonstration"]


def test_a_failure_is_recorded_with_how_far_it_got():
    record = run_session(client, Job(TOPIC, "cram", "standard", "right"), region)  # a mode the backend refuses
    assert record["error"].startswith("RuntimeError: POST /api/sessions gave 422") and record["parts"] == []


def test_a_run_writes_one_file_per_session_and_a_line_each_in_the_index(monkeypatch, tmp_path):
    monkeypatch.setattr(run.httpx2, "Client", lambda **_: TestClient(app))
    assert run.main(["--topics", "blood-supply", "dominance", "--modes", "teach", "quiz", "--out", str(tmp_path)]) == 0
    lines = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    assert [(line["topic"], line["mode"]) for line in lines] == [("blood-supply", "teach"), ("blood-supply", "quiz"), ("dominance", "teach"), ("dominance", "quiz")]
    assert all(line["ok"] and line["source"] == "sample" and (tmp_path / line["file"]).exists() for line in lines)


def test_a_run_against_claude_needs_allow_spend(monkeypatch, tmp_path):
    monkeypatch.setattr(run.httpx2, "Client", lambda **_: TestClient(app))
    monkeypatch.setattr(sessions.settings, "session_source", "agent")
    assert run.main(["--topics", "blood-supply", "--out", str(tmp_path / "run")]) == 2
    assert not (tmp_path / "run").exists()  # stopped before anything was started or written
