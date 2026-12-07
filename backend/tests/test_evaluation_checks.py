"""The checks and report on saved sessions: hand-made records, so each rule can be seen passing and failing."""

import json

from fastapi.testclient import TestClient

from app.main import app
from evaluation import report, run
from evaluation.checks import check_session, cost

TOPIC = {"id": "t", "request": "x", "reply": "y", "expect_question": False}


def part(kind, title, id=None, right=0, options=3):
    found = {"kind": kind, "id": id or title.lower().replace(" ", "-"), "title": title}
    if kind == "multiple_choice":
        found["options"] = [{"text": str(i), "correct": i == right} for i in range(options)]
    return found


def record(parts, mode="teach", length="standard", plan=None, questions=(), error=None, answers=None, state=None):
    plan = plan if plan is not None else [{"part_id": p["id"], "title": p["title"], "kind": p["kind"]} for p in parts if not p["id"].startswith("extra")]
    return {
        "job": {"topic": "t", "request": "x", "mode": mode, "length": length, "student": "right"},
        "questions": list(questions),
        "start": {"session_id": "s", "plan": plan},
        "parts": [{"part": p, "waited": 1.0, "answers": (answers or {}).get(p["id"], []), "plan_after": plan} for p in parts],
        "summary": None if error else {"solid": [], "shaky": [], "sources": []},
        "state": state or {"source": "agent", "dropped": [], "claude_calls": 5, "input_tokens": 0, "output_tokens": 0, "timings": []},
        "seconds": {"to_plan": 10.0, "to_first_part": 20.0, "total": 60.0},
        "error": error,
    }


TEACH = [part("demonstration", "Show it"), part("multiple_choice", "Name it"), part("click_case", "Find it")]


def test_a_good_teach_session_passes_every_rule_that_applies():
    checked = check_session(record(TEACH), TOPIC)
    assert checked["problems"] == []
    assert {rule for rule, passed in checked["rules"].items() if passed is None} == {"quiz_mostly_questions", "exam_only_questions", "asked_when_vague", "varied_stories", "animation_when_expected", "animations_run"}
    assert checked["numbers"]["question_share"] == 0.67 and checked["numbers"]["right_positions"] == [0]


def test_a_plan_of_the_wrong_size_for_its_mode_is_caught():
    checked = check_session(record(TEACH, mode="quiz", length="long"), TOPIC)
    assert checked["rules"]["plan_size"] is False
    assert "plan has 3 parts; a long quiz session takes 10 to 12" in checked["problems"]


def test_a_quiz_may_have_one_part_that_is_not_a_question_and_an_exam_none():
    two_demos = [part("demonstration", "One"), part("demonstration", "Two"), *(part("multiple_choice", f"Q{n}") for n in range(4))]
    assert check_session(record(two_demos[1:], mode="quiz", length="short"), TOPIC)["rules"]["quiz_mostly_questions"] is True
    assert check_session(record(two_demos, mode="quiz", length="short"), TOPIC)["rules"]["quiz_mostly_questions"] is False
    exam = check_session(record(two_demos[1:], mode="exam", length="short"), TOPIC)
    assert exam["rules"]["exam_only_questions"] is False and "exam session has parts that are not questions: Two (demonstration)" in exam["problems"]


def test_an_extra_part_after_a_wrong_answer_is_counted_and_two_in_a_row_break_the_rule():
    wrong = {"name-it": [{"correct": False}, {"correct": True}]}
    parts = [TEACH[0], TEACH[1], part("demonstration", "Again", id="extra-1-again"), TEACH[2]]
    checked = check_session(record(parts, answers=wrong), TOPIC)
    assert (checked["numbers"]["missed"], checked["numbers"]["missed_then_extra"], checked["numbers"]["extras"]) == (1, 1, 1)
    assert checked["rules"]["extras_within_limit"] is True
    parts.insert(3, part("demonstration", "More", id="extra-2-more"))
    assert check_session(record(parts, answers=wrong), TOPIC)["rules"]["extras_within_limit"] is False


def test_asking_first_is_wanted_only_for_a_vague_request():
    asked = [{"question": {"text": "What?", "options": []}, "reply": "y"}]
    vague = {**TOPIC, "expect_question": True}
    assert check_session(record(TEACH), vague)["rules"]["asked_when_vague"] is False
    assert check_session(record(TEACH, questions=asked), vague)["rules"]["asked_when_vague"] is True
    assert check_session(record(TEACH, questions=asked), TOPIC)["rules"]["no_question_when_clear"] is False


def test_a_failed_session_and_a_repeated_title_are_problems():
    checked = check_session(record([TEACH[0], part("multiple_choice", "Show it", id="q")], error="RuntimeError: boom"), TOPIC)
    assert checked["problems"][0] == "did not finish: RuntimeError: boom"
    assert checked["rules"]["no_repeated_titles"] is False


def test_the_cost_prices_fresh_cached_and_output_tokens_apart():
    state = {"input_tokens": 1_000_000, "cache_read_tokens": 600_000, "cache_write_tokens": 100_000, "output_tokens": 50_000}
    # 300k fresh at $4, 600k read at $0.20, 100k written at $5, 50k out at $20
    assert cost(state) == 1.2 + 0.12 + 0.5 + 1.0
    assert cost({}) is None


def test_the_backend_reports_cache_reads_and_writes():
    client = TestClient(app)
    session_id = client.post("/api/sessions", json={"request": "x"}).json()["session_id"]
    state = client.get(f"/api/sessions/{session_id}").json()
    assert state["cache_read_tokens"] == 0 and state["cache_write_tokens"] == 0


def test_a_report_is_written_for_a_whole_run(monkeypatch, tmp_path):
    monkeypatch.setattr(run.httpx2, "Client", lambda **_: TestClient(app))
    run.main(["--topics", "blood-supply", "vague", "--modes", "teach", "quiz", "--student", "slips", "--out", str(tmp_path)])
    assert report.main([str(tmp_path)]) == 0
    written = (tmp_path / "report.md").read_text()
    assert "4 sessions; tutor: sample." in written and "The tutor was the hand-written sample" in written
    assert "| `finished` | 4/4 (100%) |" in written and "| `asked_when_vague` | 0/2 (0%) |" in written
    assert "Parts answered wrong at least once: 4. Followed by an extra part: 0/4 (0%)" in written
    assert len(json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[0])) > 0
