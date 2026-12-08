"""The point inside each structure that `lumen.center` gives an animation (app/middles.py)."""

import numpy as np
import pytest

from app import middles
from app.region import get_region


@pytest.fixture(scope="module")
def region():
    return get_region()


@pytest.fixture(scope="module")
def on_file(region):
    return middles.read(region)


def test_every_structure_has_a_middle_on_file(region, on_file):
    assert sorted(on_file) == sorted(region.shapes.ids)


def test_every_middle_on_file_is_in_its_structure(region, on_file):
    outside = []
    for structure_id, point in on_file.items():
        mesh = region.shapes.meshes[structure_id]
        point = np.array(point)
        if structure_id in region.pieces_of:
            ok = middles._in_vessel(region, structure_id, point)
        else:
            # Inside it, or on its surface (a leaflet is too thin to have an inside worth the name).
            on_surface = np.linalg.norm(middles._surface_points(mesh) - point, axis=1).min() < 1e-4
            ok = on_surface or bool(middles.inside(mesh, point[None])[0])
        if not ok:
            outside.append(structure_id)
    assert outside == []


def test_the_left_atrium_s_middle_is_in_the_atrium_and_the_middle_of_its_box_is_not(region, on_file):
    """The fault this was written for: the middle of the left atrium's box lies in the left ventricle."""
    atrium, ventricle = region.shapes.meshes["left_atrium"], region.shapes.meshes["left_ventricle"]
    box_middle = np.asarray(atrium.bounds, dtype=float).mean(axis=0)
    middle = np.array(on_file["left_atrium"])
    assert middles.surrounded(atrium, box_middle[None])[0] < middles.INSIDE_FROM
    assert middles.surrounded(ventricle, box_middle[None])[0] > middles.WELL_INSIDE_FROM
    assert middles.surrounded(atrium, middle[None])[0] >= middles.WELL_INSIDE_FROM
    # From the middle, the first wall met is the atrium's own, not the ventricle's below it.
    directions = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=float)
    met = region.shapes.crossed(np.repeat([middle], 6, axis=0), middle + directions * 0.08)
    first = [min((s for s in line if s in ("left_atrium", "left_ventricle")), key=line.get, default=None) for line in met]
    assert first.count("left_atrium") >= 5


@pytest.mark.parametrize(
    ("structure_id", "how"),
    [("right_atrium", "box"), ("ascending_aorta", "box"), ("right_coronary_artery", "trunk"), ("left_coronary_leaflet", "surface")],
)
def test_the_file_is_what_the_code_works_out(region, on_file, structure_id, how):
    """The file must be written again when the model or the rule changes (`python -m scripts.middles`)."""
    point, found = middles.middle_of(region, structure_id)
    assert found == how
    assert np.allclose(point, on_file[structure_id], atol=1e-5)


def test_a_vessel_s_middle_is_halfway_along_its_trunk_when_its_box_s_middle_is_outside_it(region):
    point, how = middles.middle_of(region, "right_coronary_artery")
    trunk = region.path(region.pieces_of["right_coronary_artery"][0].id)
    assert how == "trunk"
    assert np.allclose(point, trunk.point_at(trunk.length / 2))
