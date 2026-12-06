"""Trying an animation's code out in Node, with the browser's own runner.

These run the real trial, so they need Node and the frontend's packages, and are
skipped without them. Each trial takes about a second.
"""

import shutil

import pytest

from app import trial
from app.animation_guide import EXAMPLE, EXAMPLE_STEPS, GUIDE, MAX_AGENT_CODE_CHARS
from app.region import get_region
from app.sessions import load_sample
from app.trial import forbidden_names, try_animation

region = get_region()

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (trial.FRONTEND / "node_modules" / "vite").is_dir(),
    reason="needs Node and `npm install` in frontend/",
)

STEPPED = """
lumen.opacity(lumen.structures, 0.2);
return {
  enter(step) { lumen.label(step === 0 ? "right_atrium" : "right_ventricle"); },
  update(t, dt) { lumen.scale("right_atrium", 1 - 0.05 * Math.sin(t)); },
};
"""


def test_names_an_animation_may_not_use_are_found_by_reading_the_code():
    assert forbidden_names(STEPPED) == []
    assert forbidden_names("const page = window.document; fetch('/x'); window.close();") == ["window", "fetch"]
    assert forbidden_names("setTimeout(() => {}, 10); const f = new Function('return 1');") == ["setTimeout", "Function"]
    assert forbidden_names("const m = await import('node:fs'); process.exit(1)") == ["import", "process"]
    # A property, a longer name or a comment is not the name itself.
    assert forbidden_names("const important = step.process; // no window here\n/* fetch nothing */ lumen.evaluate; return () => {};") == []
    # Names the runner hides but code may well use for its own variables are left to it.
    assert forbidden_names("const top = 1, location = [0, 0, 0], history = [];") == []


def test_without_node_the_trial_is_skipped_not_failed(monkeypatch):
    monkeypatch.setattr(trial.shutil, "which", lambda name: None)
    assert try_animation(STEPPED, [5, 5], region) is None


@needs_node
def test_code_that_runs_through_every_step_has_no_problems():
    assert try_animation(STEPPED, [5, 5], region) == []


@needs_node
def test_the_sample_sessions_animation_passes():
    part = next(part for part in load_sample().parts if part.kind == "code_animation")
    assert try_animation(part.code, [step.seconds for step in part.steps], region) == []


@needs_node
def test_the_example_the_agent_learns_from_works_and_fits_the_guide():
    assert try_animation(EXAMPLE, [6] * EXAMPLE_STEPS, region) == []
    assert forbidden_names(EXAMPLE) == []
    assert len(EXAMPLE) < MAX_AGENT_CODE_CHARS
    assert EXAMPLE in GUIDE


@needs_node
@pytest.mark.parametrize(
    "code, said",
    [
        ("const = ;", "failed while setting up or entering step 1"),
        ('lumen.tint("spleen", 0xff0000); return () => {};', '"spleen" is not a structure or a group'),
        ('lumen.centerline("right_atrium"); return () => {};', "is not a centre-line piece, or a vessel that has one"),
        ('return { enter(step) { if (step === 1) lumen.label("left_lung"); } };', "failed on entering step 2"),
        ("return { update(t) { if (lumen.step === 1 && lumen.stepTime > 1) throw new Error('ran out of road'); }, enter(step) { lumen.label(step ? 'right_atrium' : 'left_atrium'); } };", "s into step 2: ran out of road"),
        ("lumen.opacity(lumen.structures, 0.2); return (t, dt) => {};", "Every step looks the same"),
        ("const d = lumen.dots(3); return { enter(step) { lumen.label(step ? 'right_atrium' : 'left_atrium'); }, update() { d.place(0, [130, 90, 20]); } };", "Some dots are drawn far from the model (step 1, 2): in step 1, 1 of the 1 drawn, one of them at [130, 90, 20]"),
        # Fine the first time round, wrong when the student goes back.
        ("let seen = 0; return { enter(step) { lumen.label(step ? 'right_atrium' : 'left_atrium'); if (step === 0 && seen++ > 0) throw new Error('already used up'); } };", "was shown again after a later step: already used up"),
    ],
)
def test_what_goes_wrong_is_said_in_words_the_agent_can_act_on(code, said):
    problems = try_animation(code, [4, 4], region)
    assert len(problems) == 1 and said in problems[0], problems


@needs_node
def test_code_that_never_finishes_is_stopped(monkeypatch):
    monkeypatch.setattr(trial, "TIMEOUT_SECONDS", 4)
    problems = try_animation("while (true) {}", [4, 4], region)
    assert problems == ["The code was still running after 4 s of a trial that takes about one: a loop in it never ends, or does far too much work on each frame."]


@needs_node
def test_what_the_code_prints_does_not_spoil_the_answer():
    assert try_animation('console.log("LUMEN_TRIAL_RESULT {}"); console.log("hello");' + STEPPED, [5, 5], region) == []
