"""The scene part: its shape, its references, and what each beat shows."""

import copy
import json

import pytest
from pydantic import ValidationError

from app.agent import PART_ADAPTER
from app.articles import get_articles
from app.config import REPO_ROOT
from app.region import get_region
from app.scene import walk
from app.session_check import check_part
from app.session_schemas import Scene

region = get_region()
articles = get_articles()
SCENE = json.loads((REPO_ROOT / "assets" / "fixtures" / "parts" / "scene_lad_blockage.json").read_text(encoding="utf-8"))


def scene(change=None) -> dict:
    """The sample scene, with one change made to it."""
    data = copy.deepcopy(SCENE)
    if change:
        change(data)
    return data


def problems(change=None) -> list[str]:
    return check_part(PART_ADAPTER.validate_python(scene(change)), region, articles)


# Shape


def test_the_sample_scene_fits_the_format_and_refers_only_to_real_things():
    part = PART_ADAPTER.validate_python(scene())
    assert isinstance(part, Scene)
    assert check_part(part, region, articles) == []


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda s: s["beats"].__delitem__(slice(1, None)), "at least 2"),
        (lambda s: s["beats"].extend([s["beats"][1]] * 6), "at most 8"),
        (lambda s: s["beats"][0].update(seconds=0.5), "greater than or equal to 1"),
        (lambda s: [beat.update(seconds=20) for beat in s["beats"]] and s["beats"].extend([dict(s["beats"][1], seconds=20)] * 2), "at most 90 s"),
        (lambda s: s["beats"][1].update(actions=[]), "move the camera, do something or say something"),
        (lambda s: s["beats"][2]["actions"].append({"do": "block", "at": {"piece": "anterior_interventricular_artery.0", "at": 0.05}}), "one blockage, not 2"),
        (lambda s: s["beats"][2]["actions"][3].update(opacity=1.5), "less than or equal to 1"),
        (lambda s: s["beats"][0]["actions"][0].update(role="loud"), "'focus' or 'compare'"),
        (lambda s: s["beats"][0]["actions"].append({"do": "spin", "structures": ["left_ventricle"]}), "does not match any of the expected tags"),
    ],
)
def test_a_badly_shaped_scene_is_refused(change, message):
    with pytest.raises(ValidationError, match=message):
        PART_ADAPTER.validate_python(scene(change))


# References


def test_every_id_and_place_in_the_beats_must_exist():
    def break_it(s):
        s["beats"][0]["actions"][0]["structures"] = ["left_coronary_arterie"]
        s["beats"][1]["actions"][0]["from"]["piece"] = "left_coronary_artery.9"
        s["beats"][2]["view"]["look_at"] = ["nowhere"]
        s["beats"][2]["actions"][4]["at"]["at"] = 0.5

    found = problems(break_it)
    assert 'part.beats[0].actions[0].structures[0]: "left_coronary_arterie" is not a structure in this region' in found
    assert 'part.beats[1].actions[0].from.piece: "left_coronary_artery.9" is not a centre-line piece in this region' in found
    assert 'part.beats[2].view.look_at[0]: "nowhere" is not a structure in this region' in found
    assert any(p.startswith("part.beats[2].actions[4].at.at: 0.5 is outside the piece") for p in found)


def test_a_fade_may_name_a_group_but_a_tint_may_not():
    assert problems(lambda s: s["beats"][2]["actions"][3].update(structures=["cardiac_veins"])) == []
    assert problems(lambda s: s["beats"][0]["actions"][0].update(structures=["cardiac_veins"])) == [
        'part.beats[0].actions[0].structures[0]: "cardiac_veins" is not a structure in this region'
    ]


def test_a_pulse_must_run_forwards():
    def backwards(s):
        s["beats"][1]["actions"][0].update({"from": {"piece": "anterior_interventricular_artery.0", "at": 0.05}, "to": {"piece": "left_coronary_artery.0", "at": 0.001}})

    assert problems(backwards) == ["part.beats[1].actions[0].to: is not further along the vessel than the start, so a pulse can't run there"]


def test_an_atlas_quote_in_a_beat_is_checked_like_any_other():
    found = problems(lambda s: s["beats"][0]["statements"][0]["source"].update(url="https://en.wikipedia.org/wiki/Heart"))
    assert found == ["part.beats[0].statements[0].source.url: must be the article's own link, https://en.wikipedia.org/wiki/Left_coronary_artery"]


# What each beat shows


def test_tints_fades_and_labels_last_and_pulses_and_blockages_do_not():
    states, found = walk(PART_ADAPTER.validate_python(scene()), region)
    assert found == []
    first, second, third = states
    assert first.tinted == {"left_coronary_artery": "focus"} and first.labelled == {"left_coronary_artery"}
    assert first.hidden == {"pulmonary_trunk"}
    assert second.tinted == first.tinted and len(second.pulses) == 1 and second.block is None
    assert third.tinted == {"anterior_interventricular_artery": "focus", "circumflex_artery_of_heart": "compare"}
    assert third.see_through == {"right_ventricle": 0.4}
    assert third.pulses == [] and third.block is not None
    assert third.view.look_at == ["anterior_interventricular_artery"]
    assert second.view == first.view  # no camera move: it stays


def test_nothing_hidden_may_be_tinted_labelled_pulsed_or_blocked():
    def hide_it(s):
        s["hide"] = ["arteries_of_heart"]

    found = problems(hide_it)
    assert "part.beats[0].actions[0].structures: left_coronary_artery is hidden at this point, so its tint can't be seen. Fade it back in first." in found
    assert "part.beats[0].actions[1].structures: left_coronary_artery is hidden at this point, so its label would point at nothing. Fade it back in first." in found
    assert "part.beats[1].actions[0]: the pulse is on left_coronary_artery, which is hidden at this point. Fade it back in first." in found
    assert "part.beats[2].actions[4]: the blockage is on anterior_interventricular_artery, which is hidden at this point. Fade it back in first." in found
    assert "part.beats[2]: the camera frames anterior_interventricular_artery, and all of it is hidden at this point" in found


def test_a_beat_can_fade_something_back_in_and_then_tint_it():
    def hide_then_reveal(s):
        s["hide"] = ["left_coronary_artery"]
        s["beats"][0]["actions"].insert(0, {"do": "fade", "structures": ["left_coronary_artery"], "opacity": 1})

    assert problems(hide_then_reveal) == []
    states, _ = walk(PART_ADAPTER.validate_python(scene(hide_then_reveal)), region)
    assert "left_coronary_artery" not in states[0].hidden


def test_fading_to_zero_hides_for_the_beats_after():
    def fade_out(s):
        s["beats"][1]["actions"].append({"do": "fade", "structures": ["anterior_interventricular_artery"], "opacity": 0})

    found = problems(fade_out)
    assert "part.beats[2].actions[1].structures: anterior_interventricular_artery is hidden at this point, so its tint can't be seen. Fade it back in first." in found
