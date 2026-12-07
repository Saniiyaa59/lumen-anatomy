"""The planted-error check of the judge, with a scripted Gemini, on sessions run against the sample."""

import copy
import json

from app.articles import get_articles
from app.region import get_region
from evaluation import grade, plant
from evaluation.facts import FALSE_FACTS
from evaluation.grade import items_in_run
from tests.test_evaluation_grade import Gemini, a_grade, sample_run  # noqa: F401  sample_run is a fixture

region, articles = get_region(), get_articles()


def test_each_defect_changes_only_what_it_says():
    statement = {"text": "In 80–90% of hearts it does; the trunk runs 10 to 25 mm.", "source": {"type": "atlas", "article": "Right coronary artery"}}
    question = {
        "kind": "multiple_choice", "title": "Who gives the PDA?", "story": "A story.", "highlight": ["right_coronary_artery"], "question": "Which vessel?",
        "options": [
            {"text": "Circumflex artery", "correct": False, "feedback": {"text": "Only in 15% of people.", "source": {"type": "model"}}},
            {"text": "Right coronary artery", "correct": True, "feedback": statement},
            {"text": "Anterior interventricular artery", "correct": False, "feedback": {"text": "The front groove.", "source": {"type": "model"}}},
        ],
    }

    def planted(name, part=question):
        changed = copy.deepcopy(part)
        return changed if plant.DEFECTS[name][0](changed, region, articles) else None

    assert [option["correct"] for option in planted("wrong_key")["options"]] == [True, False, False]
    assert [option["feedback"]["text"] for option in planted("swapped_feedback")["options"]] == ["The front groove.", statement["text"], "Only in 15% of people."]
    assert planted("changed_number")["options"][1]["feedback"]["text"] == "In 39–49% of hearts it does; the trunk runs 10 to 25 mm."  # an uncited 15% is left alone
    assert planted("wrong_citation")["options"][1]["feedback"]["source"] == {"type": "atlas", "article": "Pulmonary valve"}
    assert planted("title_giveaway")["title"] == "Right coronary artery"
    assert planted("abbreviation_cue")["options"][1]["text"] == "Right coronary artery (RCA)"
    vague = planted("vague_question")
    assert (vague["story"], vague["highlight"], vague["question"]) == (None, [], "Which one is it?")
    assert planted("absurd_option")["options"][2]["text"] == "Femoral artery"
    false = planted("false_unverified")["options"][1]["feedback"]
    assert false["source"] == {"type": "tutor"} and false["text"] in FALSE_FACTS
    # Without a percentage the largest number moves; a statement with none is skipped.
    no_percent = copy.deepcopy(question)
    no_percent["options"][1]["feedback"]["text"] = "The trunk runs 10 to 25 mm."
    assert planted("changed_number", no_percent)["options"][1]["feedback"]["text"] == "The trunk runs 10 to 48 mm."
    no_percent["options"][1]["feedback"]["text"] = "No numbers here."
    assert planted("changed_number", no_percent) is None


def test_click_cases_get_the_defects_that_fit_them(sample_run):
    case = items_in_run(sample_run)[0]
    names = [name for item, name in plant.planted([case], region, articles)]
    assert "wrong_key" not in names and "absurd_option" not in names and {"title_giveaway", "vague_question"} <= set(names)
    titled = next(item for item, name in plant.planted([case], region, articles) if name == "title_giveaway")
    assert titled["part"]["title"].startswith("The block in the ") and case["part"]["title"] != titled["part"]["title"]


def test_planted_copies_are_graded_once_and_caught_counts_only_where_the_original_passed(sample_run, capsys):
    copies = plant.planted(items_in_run(sample_run), region, articles)
    assert plant.main([str(sample_run)]) == 2
    assert f"{len(copies)} planted copies to grade with gemini-4-argon" in capsys.readouterr().out

    # The judge catches every planted giveaway except on the first item, and nothing else.
    def verdict(item, name):
        checks = plant.DEFECTS[name][1]
        first = items_in_run(sample_run)[0]
        catch = name in ("title_giveaway", "abbreviation_cue") and (item["file"], item["part"]["id"]) != (first["file"], first["part"]["id"])
        return json.dumps(a_grade(failing=checks if catch else ()))

    assert plant.main([str(sample_run), "--allow-spend"], judge=Gemini(*(verdict(item, name) for item, name in copies))) == 0
    lines = [json.loads(line) for line in (sample_run / "planted-gemini-4-argon.jsonl").read_text().splitlines()]
    assert len(lines) == len(copies) and {line["defect"] for line in lines} == {name for _, name in copies}
    # The originals: the first item already failed the giveaway check, so it doesn't count against the judge.
    with (sample_run / "grades.jsonl").open("w") as out:
        for number, item in enumerate(items_in_run(sample_run)):
            out.write(json.dumps({"file": item["file"], "part_id": item["part"]["id"], "grade": a_grade(failing=["no_giveaway"] if number == 0 else [])}) + "\n")
    capsys.readouterr()
    assert plant.main([str(sample_run), "--allow-spend"], judge=Gemini()) == 0  # nothing left to grade
    said = capsys.readouterr().out
    giveaways = sum(1 for _, name in copies if name == "title_giveaway")
    row = next(line for line in said.splitlines() if line.startswith("title_giveaway")).split()
    assert row[1:] == ["no_giveaway", f"{giveaways - 1}/{giveaways}", f"{giveaways - 1}/{giveaways - 1}"]  # missed only where it already failed
    vague = next(line for line in said.splitlines() if line.startswith("vague_question")).split()
    assert vague[2].startswith("0/")
