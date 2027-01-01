"""Trying an animation's code out in Node, with the browser's own runner.

These run the real trial, so they need Node and the frontend's packages, and are
skipped without them. Each trial takes about a second.
"""

import shutil

import pytest

from app import trial
from app.animation_guide import EXAMPLE, EXAMPLE_STEPS, GUIDE, MAX_AGENT_CODE_CHARS, RAW_EXAMPLE, RAW_GUIDE
from app.region import get_region
from app.sessions import load_sample
from app.trial import forbidden_names, named_structures, own_shown, run_trial, try_animation, unshown_steps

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
def test_the_example_in_the_guide_without_kit_works_too():
    assert try_animation(RAW_EXAMPLE, [6] * EXAMPLE_STEPS, region) == []
    assert forbidden_names(RAW_EXAMPLE) == []
    assert RAW_EXAMPLE in RAW_GUIDE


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


def test_the_structures_a_note_names_are_found_by_atlas_and_common_names():
    assert named_structures("Blood leaves the right ventricle through the pulmonary valve.", region) == ["right_ventricle", "pulmonary_valve"]
    # Common names, plurals and abbreviations in capitals; a longer name wins over one inside it.
    assert named_structures("The mitral valve shuts; the venae cavae fill the right atrium.", region) == [
        "left_atrioventricular_valve", "inferior_vena_cava_thoracic_part", "superior_vena_cava", "right_atrium",
    ]  # fmt: skip
    assert named_structures("A blocked LAD, or a lad on a bike.", region) == ["anterior_interventricular_artery"]
    assert named_structures("The anterior papillary muscle of right ventricle tugs.", region) == ["anterior_papillary_muscle_of_right_ventricle"]
    # The heart as a whole names nothing in particular.
    assert named_structures("The heart beats.", region) == []


def step(**shown):
    return {"tinted": [], "labelled": [], "framed": [], "noted": [], "dots": False, **shown}


def test_only_what_a_step_shows_that_not_every_step_does_counts_as_its_own():
    route = ["right_atrium", "right_ventricle", "pulmonary_trunk"]
    steps = [step(tinted=route, labelled=["right_atrium"]), step(tinted=route, labelled=["right_ventricle"], framed=["right_ventricle"])]
    assert own_shown(steps) == [{"right_atrium"}, {"right_ventricle"}]
    # One step has nothing to be compared with.
    assert own_shown(steps[:1]) == [{"right_atrium", "right_ventricle", "pulmonary_trunk"}]


def test_a_step_whose_notes_name_structures_it_does_not_show_is_flagged():
    steps = [step(labelled=["right_atrium"]), step(labelled=["aortic_arch"], dots=True), step(noted=["anterior_semilunar_leaflet_of_pulmonary_valve"])]
    notes = [
        ["Blood from the venae cavae fills the right atrium."],  # one of the named is shown: fine
        ["The mitral valve opens."],  # shows the aortic arch only
        ["The pulmonary valve shuts.", "It has three leaflets."],  # a leaflet shows its valve
    ]
    assert unshown_steps(notes, steps, region) == [{"step": 2, "named": ["left_atrioventricular_valve"], "shown": ["aortic_arch"], "dots": True}]
    # A step that names nothing is never flagged.
    assert unshown_steps([["It squeezes."]] * 3, steps, region) == []


@needs_node
def test_the_trial_says_what_each_step_shows_and_logs_a_step_that_shows_none_of_what_it_names(caplog):
    result = run_trial(STEPPED, [5, 5], region)
    assert result.problems == [] and [s["labelled"] for s in result.steps] == [["right_atrium"], ["right_ventricle"]]
    with caplog.at_level("WARNING", logger="uvicorn.error"):
        assert try_animation(STEPPED, [5, 5], region, notes=[["The right atrium fills."], ["The aortic valve opens."]]) == []
    assert "Animation step 2's notes name Aortic valve, but the step shows Right ventricle. Logged only" in caplog.text


@needs_node
def test_the_sample_animation_shows_what_each_step_names():
    part = next(part for part in load_sample().parts if part.kind == "code_animation")
    result = run_trial(part.code, [s.seconds for s in part.steps], region)
    assert unshown_steps([[statement.text for statement in s.statements] for s in part.steps], result.steps, region) == []


@needs_node
def test_code_that_gets_past_the_name_check_finds_nothing_worth_taking(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-made-up-key")
    secret = tmp_path / "secret.txt"
    secret.write_text("a-made-up-secret")
    reach = 'const p = ([])["constr" + "uctor"]["constr" + "uctor"]("return pro" + "cess")();'
    assert forbidden_names(reach) == []  # the check on names alone doesn't see it

    found = try_animation(f'{reach} throw new Error("key: " + p.env.ANTHROPIC_API_KEY);', [5], region)
    assert "key: undefined" in found[0]
    found = try_animation(f'{reach} p.getBuiltinModule("node:fs").readFileSync({str(secret)!r}); return () => {{}};', [5], region)
    assert "Access to this API has been restricted" in found[0]
    found = try_animation(f'{reach} p.getBuiltinModule("node:child_process").execSync("id"); return () => {{}};', [5], region)
    assert "Access to this API has been restricted" in found[0]
