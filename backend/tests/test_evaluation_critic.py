"""Testing the critic on built animations and on copies broken on purpose (no Claude): evaluation/critic.py."""

import json
import shutil

import pytest

from app import trial
from app.region import get_region
from app.session_schemas import CodeAnimation
from app.sessions import load_sample
from app.trace import write_trace
from app.trial import TrialResult, run_trial
from evaluation import critic
from evaluation.critic import MUTATIONS, animations, break_it, session_of
from tests.test_agent import Scripted, call, reply

region = get_region()

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (trial.FRONTEND / "node_modules" / "vite").is_dir(),
    reason="needs Node and `npm install` in frontend/",
)


def sample() -> CodeAnimation:
    return next(part for part in load_sample().parts if isinstance(part, CodeAnimation))


def test_a_broken_copy_changes_the_code_or_the_notes_and_nothing_else():
    part = sample()
    for kind, mutation in MUTATIONS.items():
        copy = break_it(part, kind)
        if kind == "notes-out-of-order":
            assert copy.code == part.code and [step.title for step in copy.steps] == [step.title for step in part.steps][::-1]
            assert [step.seconds for step in copy.steps] == [step.seconds for step in part.steps]  # each step plays as long as it did
        else:
            assert copy.code == f"{mutation.before}\n{part.code}" and copy.steps == part.steps
        assert (copy.id, copy.title, copy.view) == (part.id, part.title, part.view)


@needs_node
@pytest.mark.parametrize("kind", ["no-dots", "swapped-blood", "tiny-dots"])
def test_a_break_still_runs_and_shows_in_the_record_of_the_sample_animation(kind):
    part = sample()
    seconds = [step.seconds for step in part.steps]
    built = write_trace(part, run_trial(part.code, seconds, region, trace=True), region)
    copy = break_it(part, kind)
    result = run_trial(copy.code, seconds, region, trace=True)
    assert result.problems == []
    broken = write_trace(copy, result, region)
    assert MUTATIONS[kind].took(built, broken) and not MUTATIONS[kind].took(built, built)


def stand_in(code, seconds, tried_region, skills=(), trace=False):
    """Stands in for the trial: two tints a step, which the swapped-blood break swaps. No other break changes what it reports."""
    rich, poor = ("#6f8cff", "#ff5a64") if "colors.oxygenRich = colors.oxygenPoor" in code else ("#ff5a64", "#6f8cff")
    shown = {"tinted": ["left_atrium", "right_atrium"], "labelled": [], "framed": [], "noted": [], "dots": False}
    return TrialResult([], [dict(shown) for _ in seconds], trace=[{"played": 6, "tints": {"left_atrium": rich, "right_atrium": poor}} for _ in seconds], colors={"oxygenRich": "#ff5a64", "oxygenPoor": "#6f8cff"})


def test_a_run_writes_the_records_for_free_and_the_critic_reads_them_only_when_spending_is_allowed(tmp_path, capsys):
    part = sample()
    built = tmp_path / "animations-2026-12-07_000000"
    built.mkdir()
    (built / "right-heart-raw-1.json").write_text(json.dumps(session_of(part, "Blood through the right heart")), encoding="utf-8")
    (built / "meta.json").write_text("{}", encoding="utf-8")
    assert [(name, request) for name, _, request in animations([built])] == [("2026-12-07_000000--right-heart-raw-1", "Blood through the right heart")]

    # Free: the records and the cases, and what reading them would cost. Nobody is asked anything.
    assert critic.main([str(built), "--broken", "1"], trial=stand_in, region=region, runs_dir=tmp_path / "runs") == 0
    (folder,) = (tmp_path / "runs").iterdir()
    cases = json.loads((folder / "cases.json").read_text(encoding="utf-8"))
    name = "2026-12-07_000000--right-heart-raw-1"
    assert [(case["kind"], case["counts"]) for case in cases] == [("as built", True), *((kind, kind in ("swapped-blood", "notes-out-of-order")) for kind in MUTATIONS)]
    assert next(case for case in cases if case["kind"] == "no-dots")["why_not"] == "the break does not show in the record"
    assert "Tinted oxygenPoor (#6f8cff): Right atrium." in (folder / "records" / f"{name}.txt").read_text(encoding="utf-8")
    assert "Tinted oxygenRich (#ff5a64): Right atrium." in (folder / "records" / f"{name}--swapped-blood.txt").read_text(encoding="utf-8")
    played = json.loads((folder / "broken" / f"{name}--swapped-blood.json").read_text(encoding="utf-8"))
    assert played["parts"][0]["code"].startswith("{ const colors = lumen.colors;")
    said = capsys.readouterr().out
    assert "3 records to read (1 animations as built, 2 broken copies)" in said and "Nothing was read." in said
    assert not (folder / "claude.jsonl").exists() and "No reading has been made yet" in (folder / "report.md").read_text(encoding="utf-8")

    # Paid for: the same records, read. The built one passes, one broken copy is caught and one is missed.
    wrong = {"step": 1, "problem": "The right atrium is drawn as oxygen-rich.", "evidence": "Tinted oxygenRich (#ff5a64): Right atrium.", "fix": "Tint it oxygenPoor."}
    replies = [reply(call("give_verdict", summary="Fine.", passed=True, problems=[])), reply(call("give_verdict", summary="Wrong blood.", passed=False, problems=[wrong])), reply(call("give_verdict", summary="Fine.", passed=True, problems=[]))]
    llm = Scripted(give_verdict=replies)
    llm.model = "claude-opus-5-5"
    assert critic.main(["--cases", str(folder), "--allow-spend"], llm=llm) == 0
    readings = [json.loads(line) for line in (folder / "readings-claude-opus-5-5.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(line["kind"], line["passed"]) for line in readings] == [("as built", True), ("swapped-blood", False), ("notes-out-of-order", True)]
    assert readings[1]["problems"][0]["evidence"] == wrong["evidence"] and readings[0]["cost"] == pytest.approx((1000 * 4 + 200 * 20) / 1_000_000)
    assert len((folder / "claude.jsonl").read_text(encoding="utf-8").splitlines()) == 3
    written = (folder / "report.md").read_text(encoding="utf-8")
    assert "## Read by claude-opus-5-5" in written and "**Animations as built: 1 of 1 passed.**" in written and "**Broken copies: 1 of 2 failed, as they should.**" in written
    assert "| swapped-blood | 1 | 1 | 0 |" in written and "| notes-out-of-order | 1 | 0 | 1 |" in written
    assert f"- `{name}--swapped-blood`: The right atrium is drawn as oxygen-rich." in written and f"- `{name}--notes-out-of-order`: Fine." in written
    # The report again, for nothing.
    assert critic.main(["--report", str(folder)]) == 0


def test_it_wants_animations_or_an_earlier_run_and_not_both(tmp_path):
    with pytest.raises(SystemExit, match="Give the folders"):
        critic.main([])
    with pytest.raises(SystemExit, match="no code animation"):
        critic.main([str(tmp_path)], trial=stand_in, region=region, runs_dir=tmp_path / "runs")
