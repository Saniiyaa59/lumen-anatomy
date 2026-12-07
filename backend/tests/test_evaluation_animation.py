"""The checks on code animations and on what the tutor says from its own knowledge ("Unverified"), and the fact-checker."""

import json

import google.genai.types  # noqa: F401  imported before sample_run swaps httpx2.Client, which Google's library subclasses on import
import pytest
from google.genai import errors

from app.llm import LLMError
from evaluation import facts, grade, report
from evaluation.checks import check_session, statements
from tests.test_evaluation_checks import TEACH, TOPIC, part, record
from tests.test_evaluation_grade import Gemini, sample_run  # noqa: F401  sample_run is a fixture

FLOW = {**TOPIC, "expect_animation": True}


def animation(id="flow", title="Watch the flow", steps=3):
    found = part("code_animation", title, id=id)
    found.update(code="return {}", statements=[], steps=[{"title": f"Step {n}", "seconds": 4.0, "statements": [{"text": f"Fact {n}.", "source": {"type": "tutor"}}]} for n in range(steps)])
    return found


def timing(stage, did, seconds=10.0):
    return {"stage": stage, "did": did, "claude_seconds": seconds, "here_seconds": 1.0}


def test_statements_are_found_wherever_they_sit():
    question = {"options": [{"text": "A", "feedback": {"text": "Yes.", "source": {"type": "atlas", "article": "Heart"}}}]}
    case = {"feedback": {"correct": {"text": "Right.", "source": {"type": "model"}}, "wrong": {"text": "No.", "source": {"type": "tutor"}}, "near_misses": [{"statement": {"text": "Close.", "source": {"type": "tutor"}}}]}}
    assert [s["text"] for s in statements(question)] == ["Yes."]
    assert [s["text"] for s in statements(case)] == ["Right.", "No.", "Close."]
    assert [s["text"] for s in statements(animation(steps=2))] == ["Fact 0.", "Fact 1."]


def test_an_animation_is_counted_and_run_again_and_a_failing_one_is_a_problem():
    parts = [TEACH[0], animation(), *TEACH[1:]]
    state = {"source": "agent", "dropped": [], "timings": [
        timing("part flow", "lookups: find_structures"),
        timing("part flow", "submit_code_animation rejected: part.code: TypeError: lumen.tint is not a function"),
        timing("part flow", "submit_code_animation rejected: part.steps: too few"),
        timing("part flow", "submit_code_animation accepted"),
        timing("part show-it", "submit_part accepted"),
    ]}  # fmt: skip
    tried = []

    def runs(part):
        tried.append((part["code"], [step["seconds"] for step in part["steps"]]))
        return {"problems": [], "unshown": [{"step": 2, "named": ["Mitral valve"], "shown": ["Aortic valve"], "dots": False}]}

    checked = check_session(record(parts, state=state), FLOW, runs)
    numbers = checked["numbers"]
    assert tried == [("return {}", [4.0, 4.0, 4.0])]
    assert (numbers["animations"], numbers["animations_planned"], numbers["animation_steps"]) == (1, 1, [3])
    assert (numbers["animation_seconds"], numbers["animation_code_sent_back"], numbers["animation_sent_back"]) == ([44.0], 1, 2)
    assert checked["rules"]["animations_run"] is True and checked["rules"]["animation_when_expected"] is True and checked["rules"]["animations_within_limit"] is True
    assert checked["problems"] == []  # a step that doesn't show what it names is logged, not a problem
    assert (numbers["animation_step_count"], numbers["animation_steps_unshown"]) == (3, 1)
    assert checked["unshown"] == [{"title": "Watch the flow", "step_title": "Step 1", "step": 2, "named": ["Mitral valve"], "shown": ["Aortic valve"], "dots": False}]

    broken = check_session(record(parts, state=state), FLOW, lambda part: {"problems": ["Step 2: lumen.tint is not a function"], "unshown": []})
    assert broken["rules"]["animations_run"] is False
    assert 'animation "Watch the flow" fails when run again: Step 2: lumen.tint is not a function' in broken["problems"]
    # No Node: the animation couldn't be tried, so the rule says nothing; nor without a retrial at all.
    assert check_session(record(parts, state=state), FLOW, lambda part: None)["rules"]["animations_run"] is None
    assert check_session(record(parts, state=state), FLOW)["rules"]["animations_run"] is None


def test_animations_are_limited_to_one_never_extra_and_expected_on_a_movement_topic():
    assert check_session(record(TEACH), FLOW)["rules"]["animation_when_expected"] is False
    assert check_session(record(TEACH), TOPIC)["rules"]["animation_when_expected"] is None
    two = check_session(record([animation(), animation(id="flow-2", title="Again"), *TEACH]), TOPIC)
    assert two["rules"]["animations_within_limit"] is False and "2 code animations" in two["problems"]
    extra = check_session(record([*TEACH, animation(id="extra-1-flow")]), TOPIC)
    assert extra["rules"]["animations_within_limit"] is False and "1 code animations, one of them an extra part" in extra["problems"]
    dropped = record(TEACH, plan=[*({"part_id": p["id"], "title": p["title"], "kind": p["kind"]} for p in TEACH), {"part_id": "flow", "title": "Watch the flow", "kind": "code_animation"}])
    dropped["state"]["dropped"] = ["Watch the flow: part.code: never ends"]
    assert check_session(dropped, FLOW)["numbers"]["animations_dropped"] == 1


def test_a_direct_answer_instead_of_a_session_is_a_problem():
    answered = record([], plan=[])
    answered["start"]["answer"] = {"statements": [], "point_to": []}
    checked = check_session(answered, TOPIC)
    assert checked["rules"]["made_a_session"] is False
    assert checked["problems"] == ["answered the request directly instead of planning a session"]
    assert check_session(record(TEACH), TOPIC)["rules"]["made_a_session"] is True


def test_unverified_statements_are_counted_apart_in_questions():
    question = part("multiple_choice", "Name it")
    question["options"][0]["feedback"] = {"text": "Yes.", "source": {"type": "tutor"}}
    question["options"][1]["feedback"] = {"text": "No.", "source": {"type": "atlas", "article": "Heart"}}
    numbers = check_session(record([animation(steps=2), question]), TOPIC)["numbers"]
    assert (numbers["statements"], numbers["unverified"], numbers["unverified_share"]) == (4, 3, 0.75)
    assert (numbers["question_statements"], numbers["unverified_in_questions"]) == (2, 1)


def test_the_report_runs_the_sample_animation_again_and_counts_unverified_statements(sample_run, monkeypatch):
    monkeypatch.setattr(report, "node_retrial", lambda: lambda part: {"problems": [], "unshown": []})
    assert report.main([str(sample_run)]) == 0
    written = (sample_run / "report.md").read_text()
    assert "## Code animations" in written and "| Sessions with one | 2/2 (100%) |" in written
    assert "| Run again here in Node, without an error | 2/2 (100%) |" in written
    # The sample's animation has 7 statements from the tutor's own knowledge, of 32 in the session; none in its questions.
    assert "| all | 64 | 14/64 (22%) | 0/16 (0%) |" in written
    assert "Teaching parts not fact-checked yet" in written
    assert report.main([str(sample_run), "--no-node"]) == 0
    assert "not tried (Node or frontend packages missing)" in (sample_run / "report.md").read_text()


def verdicts_for(item, wrong=()):
    """A checker's reply calling every unverified statement of an item correct, except the texts in `wrong`."""
    _, unverified = facts.task(item["part"])
    return json.dumps({"verdicts": [{"number": n, "reason": "Because.", "verdict": "wrong" if text in wrong else "correct"} for n, text in unverified.items()]})


def test_the_fact_checker_reads_only_unverified_statements_and_asks_again_for_missing_verdicts(sample_run):
    items = facts.parts_in_run(sample_run)
    assert [(item["job"]["mode"], item["part"]["id"]) for item in items] == [("teach", "right-heart-flow"), ("quiz", "right-heart-flow")]
    said, unverified = facts.task(items[0]["part"])
    assert len(unverified) == 7 and said.count("[UNVERIFIED]") == 7 and said.count("[cites a text]") == 3
    partial = json.dumps({"verdicts": [{"number": next(iter(unverified)), "reason": "r", "verdict": "correct"}]})
    judge = Gemini(partial, verdicts_for(items[0]))
    checked = facts.check_part(judge, items[0]["part"])
    assert len(judge.asked) == 2 and len(checked["verdicts"]) == 7 and checked["cost"] > 0
    with pytest.raises(LLMError):
        facts.check_part(Gemini(partial, partial), items[0]["part"])


def test_fact_checking_needs_allow_spend_and_its_results_reach_the_report(sample_run, capsys, monkeypatch):
    items = facts.parts_in_run(sample_run)
    assert facts.main([str(sample_run)]) == 2
    first = facts.task(items[0]["part"])[1][min(facts.task(items[0]["part"])[1])]
    assert facts.main([str(sample_run), "--allow-spend"], judge=Gemini(*(verdicts_for(item, wrong=[first]) for item in items))) == 0
    assert "14 unverified statements in 2 teaching parts: 12 correct, 0 doubtful, 2 wrong." in capsys.readouterr().out
    assert facts.main([str(sample_run), "--allow-spend"], judge=Gemini()) == 0  # nothing left to check
    monkeypatch.setattr(report, "node_retrial", lambda: lambda part: {"problems": [], "unshown": []})
    report.main([str(sample_run)])
    written = (sample_run / "report.md").read_text()
    assert "| 12/14 (86%) | 0/14 (0%) | 2/14 (14%) |" in written and f"- **wrong**, in Watch: blood through the right side of the heart (code_animation, blood-supply): {first}" in written


def test_a_planted_false_statement_counts_as_caught_when_not_called_correct(sample_run, capsys):
    copies = [facts.with_false_fact(item, number) for number, item in enumerate(facts.parts_in_run(sample_run))]
    assert [copy["planted"] for copy in copies] == list(facts.FALSE_FACTS[:2])
    # Caught in the first copy, missed in the second.
    replies = [verdicts_for(copies[0], wrong=[copies[0]["planted"]]), verdicts_for(copies[1])]
    assert facts.main([str(sample_run), "--plant", "--allow-spend"], judge=Gemini(*replies)) == 0
    said = capsys.readouterr().out
    assert "Planted false statements caught: 1/2." in said and f"missed in right-heart-flow" in said
    assert not (sample_run / "facts.jsonl").exists()


def test_the_judge_is_told_what_an_unverified_statement_is():
    assert "the tutor's own knowledge" in grade._source({"text": "x", "source": {"type": "tutor"}})
    assert "the tutor's own knowledge" in grade.SYSTEM


def test_gemini_is_asked_again_after_a_429_and_any_other_refusal_stops(monkeypatch):
    waited = []
    monkeypatch.setattr(grade.time, "sleep", waited.append)

    class Busy(Gemini):
        def __init__(self, busy, code=429):
            super().__init__("{}")
            self.busy, self.code = busy, code

        def generate_content(self, **asked):
            if self.busy:
                self.busy -= 1
                raise errors.APIError(self.code, {"error": {"message": "busy", "status": "RESOURCE_EXHAUSTED"}})
            return super().generate_content(**asked)

    assert grade.ask(Busy(2), "m", "c", None).text == "{}" and waited == [15, 45]
    with pytest.raises(LLMError):
        grade.ask(Busy(len(grade.BUSY_WAITS) + 1), "m", "c", None)
    with pytest.raises(LLMError):
        grade.ask(Busy(1, code=400), "m", "c", None)
