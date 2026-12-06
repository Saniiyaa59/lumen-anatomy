"""The quality grader, with a scripted Gemini in place of the real one, on sessions run against the sample."""

import json
from types import SimpleNamespace

import google.genai.types  # noqa: F401  imported before sample_run swaps httpx2.Client, which Google's library subclasses on import
import pytest
from fastapi.testclient import TestClient

from app.articles import get_articles
from app.llm import LLMError
from app.main import app
from app.region import get_region
from evaluation import grade, report, run
from evaluation.grade import CHECKS, cited_articles, describe, grade_item, items_in_run, task

region, articles = get_region(), get_articles()


def a_grade(failing=(), depth="one_step"):
    return {**{check: {"pass": check not in failing, "reason": f"Because of {check}."} for check in CHECKS}, "depth": depth}


class Gemini:
    """Stands in for google.genai's client: replays reply texts, and keeps what it was asked."""

    def __init__(self, *texts):
        self.texts = list(texts)
        self.asked = []
        self.models = self

    def generate_content(self, *, model, contents, config):
        self.asked.append({"model": model, "contents": contents, "config": config})
        usage = SimpleNamespace(prompt_token_count=1000, candidates_token_count=200, thoughts_token_count=300)
        return SimpleNamespace(text=self.texts.pop(0), usage_metadata=usage, model_version=model)


def grades(*failing_per_item):
    """A scripted Gemini that hands in one grade per item, each failing the checks given for it."""
    return Gemini(*(json.dumps(a_grade(failing=failing)) for failing in failing_per_item))


@pytest.fixture
def sample_run(monkeypatch, tmp_path):
    monkeypatch.setattr(run.httpx2, "Client", lambda **_: TestClient(app))
    run.main(["--topics", "blood-supply", "--modes", "teach", "quiz", "--out", str(tmp_path)])
    return tmp_path


def test_every_question_and_case_in_a_run_is_found(sample_run):
    items = items_in_run(sample_run)
    assert [(item["job"]["mode"], item["part"]["kind"]) for item in items] == [("teach", "click_case"), ("teach", "multiple_choice"), ("quiz", "click_case"), ("quiz", "multiple_choice")]


def test_the_judge_reads_names_and_millimetres_and_the_cited_articles_in_full(sample_run):
    case, question = items_in_run(sample_run)[:2]
    said = describe(case, region)
    assert "anterior_interventricular_artery" not in said and "Anterior interventricular artery, 0 to 46 mm along it" in said
    assert "Near miss 1, a click on" in said and "(measured on the 3D model)" in said
    asked = describe(question, region)
    assert "[marked right]" in asked and "Highlighted on the model: Right coronary artery" in asked
    for name in cited_articles(question["part"]):
        assert articles.get(name).text[:200] in task(question, region, articles)


def test_a_complete_grade_is_kept_with_its_model_and_cost_and_an_incomplete_one_is_asked_for_again(sample_run):
    item = items_in_run(sample_run)[1]
    gemini = Gemini("not json", json.dumps(a_grade(failing=["supported"], depth="recall")))
    graded = grade_item(gemini, item, region, articles)
    assert graded["grade"]["supported"]["pass"] is False and graded["grade"]["depth"] == "recall"
    assert graded["model"] == "gemini-4-argon" and graded["tokens"] == {"input": 2000, "output": 1000}
    assert graded["cost"] == round((2000 * 4 + 1000 * 20) / 1e6, 4)
    config = gemini.asked[0]["config"]
    assert config.response_json_schema == grade.GRADE_SCHEMA and "anatomy examiner" in config.system_instruction and "as JSON" in config.system_instruction
    assert gemini.asked[0]["contents"] == task(item, region, articles) and gemini.asked[0]["model"] == "gemini-4-argon"
    half = {check: {"pass": True, "reason": "ok"} for check in list(CHECKS)[:2]}
    with pytest.raises(LLMError):
        grade_item(Gemini(json.dumps(half), json.dumps({**a_grade(), "depth": "deep"})), item, region, articles)
    # Another model is priced by its own row.
    assert grade_item(Gemini(json.dumps(a_grade())), item, region, articles, "gemini-4-hydrogen")["cost"] == round((1000 * 1.5 + 500 * 7.5) / 1e6, 4)


def test_grading_needs_allow_spend_writes_a_line_per_item_and_skips_those_done(sample_run, capsys):
    assert grade.main([str(sample_run)]) == 2
    assert "4 items to grade with gemini-4-argon" in capsys.readouterr().out
    assert grade.main([str(sample_run), "--allow-spend"], judge=grades(["supported"], [], [], [])) == 0
    lines = [json.loads(line) for line in (sample_run / "grades.jsonl").read_text().splitlines()]
    assert len(lines) == 4 and lines[0]["mode"] == "teach" and lines[0]["kind"] == "click_case" and lines[0]["checklist"] == "v2"
    assert grade.main([str(sample_run), "--allow-spend"], judge=Gemini()) == 0  # nothing left, so nothing asked

    written = report.write_report(sample_run, report.load_run(sample_run))
    assert "4 items graded by gemini-4-argon" in written
    assert "| `supported` | 3/4 (75%) | 1/2 (50%) | 2/2 (100%) |" in written
    assert "Items passing every check: 3/4 (75%)." in written and "  - `supported`: Because of supported." in written


def test_another_model_grades_into_its_own_file_and_agree_compares_two_files(sample_run, capsys):
    from evaluation import agree

    assert grade.main([str(sample_run), "--model", "gemini-4-hydrogen", "--file", "grades-hydrogen.jsonl", "--allow-spend"], judge=grades(["no_giveaway"], ["no_giveaway"], [], [])) == 0
    assert not (sample_run / "grades.jsonl").exists()
    assert json.loads((sample_run / "grades-hydrogen.jsonl").read_text().splitlines()[0])["model"] == "gemini-4-hydrogen"
    assert grade.main([str(sample_run), "--allow-spend"], judge=grades(["no_giveaway"], [], [], ["no_giveaway"])) == 0

    result = agree.compare(agree.load(sample_run / "grades.jsonl"), agree.load(sample_run / "grades-hydrogen.jsonl"))
    giveaway = result["checks"]["no_giveaway"]
    assert result["items"] == 4 and giveaway == {"items": 4, "same": 2, "first_fails": 2, "second_fails": 2, "both_fail": 1, "kappa": 0.0}
    assert result["checks"]["right_answer"]["kappa"] is None  # both always pass: chance already agrees
    capsys.readouterr()
    assert agree.main([str(sample_run / "grades.jsonl"), str(sample_run / "grades-hydrogen.jsonl")]) == 0
    assert "All verdicts: 22/24 the same." in capsys.readouterr().out


def test_kappa():
    from evaluation.agree import kappa

    assert kappa([(True, True), (False, False)]) == 1.0
    assert kappa([(True, False), (False, True)]) == -1.0


def test_stories_from_one_template_are_caught():
    from evaluation.checks import check_session
    from tests.test_evaluation_checks import TOPIC, part, record

    cases = [{**part("click_case", f"Case {n}"), "story": story} for n, story in enumerate(["A 58-year-old man collapses.", "A 58-year-old man, short of breath.", "A 30-year-old woman faints."])]
    checked = check_session(record(cases), TOPIC)
    assert checked["rules"]["varied_stories"] is False and '2 stories open with "a 58-year-old man…"' in checked["problems"]
    assert check_session(record(cases[1:]), TOPIC)["rules"]["varied_stories"] is True


def test_the_hand_sheet_hides_the_judges_and_a_filled_in_csv_is_compared_like_a_judge(sample_run, capsys):
    import csv

    from evaluation import agree, hand_sheet

    assert grade.main([str(sample_run), "--allow-spend"], judge=grades([], ["no_giveaway"], [], [])) == 0
    assert hand_sheet.main([str(sample_run)]) == 0
    written = (sample_run / "hand-sheet.md").read_text()
    items = items_in_run(sample_run)
    assert "## 1. " in written and "## 4. " in written and describe(items[1], region) in written
    assert "Because of" not in written and "Atlas article:" in written  # no verdicts; the articles are there
    rows = list(csv.DictReader((sample_run / "hand-grades.csv").open()))
    assert [row["part_id"] for row in rows] == [item["part"]["id"] for item in items] and rows[0]["no_giveaway"] == ""

    # Filled in: item 2 fails the giveaway check like the judge, item 3 fails it alone, item 4's is left empty.
    for row in rows:
        row.update({check: "pass" for check in CHECKS}, depth="one step", notes="")
    rows[1]["no_giveaway"], rows[1]["notes"] = "fail", "The title names it."
    rows[2]["no_giveaway"] = "F"
    rows[3]["no_giveaway"], rows[3]["depth"] = "", "?"
    with (sample_run / "hand-grades.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=hand_sheet.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    assert hand_sheet.main([str(sample_run)]) == 0
    assert "Kept" in capsys.readouterr().out and (sample_run / "hand-grades.csv").read_text().count("fail") == 1  # not overwritten

    hand = agree.load(sample_run / "hand-grades.csv")
    assert hand[(rows[1]["file"], rows[1]["part_id"])]["grade"]["no_giveaway"] == {"pass": False, "reason": "The title names it."}
    result = agree.compare(hand, agree.load(sample_run / "grades.jsonl"))
    giveaway = result["checks"]["no_giveaway"]
    assert giveaway.pop("kappa") == pytest.approx(0.4) and giveaway == {"items": 3, "same": 2, "first_fails": 2, "second_fails": 1, "both_fail": 1}
    assert result["checks"]["right_answer"]["items"] == 4 and result["depth_same"] == 3
    assert agree.main([str(sample_run / "hand-grades.csv"), str(sample_run / "grades.jsonl")]) == 0
    assert "All verdicts: 22/23 the same." in capsys.readouterr().out
