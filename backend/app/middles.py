"""A point inside each structure: what `lumen.center(id)` gives an animation.

The middle of a structure's box is the easy answer and often the wrong one. The left
atrium's box takes in its auricle and the stubs of its veins, and the middle of that box
lies inside the left ventricle; a coronary artery wraps round the heart, and the middle of
its box is deep in the muscle. Code that sends blood "to the middle of the atrium" then
draws it in the ventricle, and nothing the agent can read tells it so.

So every structure gets a middle that is inside it:

- The middle of its box, when that is inside the structure. Most are, and stay as they were.
- Otherwise, for a vessel: the point halfway along its trunk's centre line.
- Otherwise, for a hollow structure (a chamber, whose surface is open at its valves and
  veins): the point of a grid over its box that is inside it and furthest from its wall,
  which is the middle of its cavity.
- Otherwise, for a solid one (a valve leaflet with its cords, a papillary muscle): the point
  of its surface nearest the middle of its box, so that it moves as little as it can.

"Inside" is exact for a solid structure, whose surface is closed. For a hollow one it means
that most directions from the point meet the structure's own surface.

The answers are written to `middles.json` beside the model by `python -m scripts.middles`,
and both the app and the trial read that file, so they cannot disagree.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from app.region import Region

FILE = "middles.json"
INSIDE_FROM = 0.6  # of an open surface: this share of directions from the point meet it
WELL_INSIDE_FROM = 0.9
GRID = 11  # points along each side of the box that are tried
DIRECTIONS = 40
DECIMALS = 5  # a hundredth of a millimetre


def _directions(count: int) -> np.ndarray:
    """Directions spread evenly over a sphere, the same every time."""
    index = np.arange(count) + 0.5
    polar = np.arccos(1 - 2 * index / count)
    turn = np.pi * (1 + 5**0.5) * index
    return np.stack([np.cos(turn) * np.sin(polar), np.sin(turn) * np.sin(polar), np.cos(polar)], axis=1)


_AROUND = _directions(DIRECTIONS)


def surrounded(mesh, points: np.ndarray) -> np.ndarray:
    """For each point, the share of directions from it that meet this mesh."""
    origins = np.repeat(points, len(_AROUND), axis=0)
    met = mesh.ray.intersects_any(origins, np.tile(_AROUND, (len(points), 1)))
    return met.reshape(len(points), len(_AROUND)).mean(axis=1)


def inside(mesh, points: np.ndarray) -> np.ndarray:
    """Which of these points are inside this mesh."""
    if mesh.is_watertight:
        return np.asarray(mesh.contains(points), dtype=bool)
    return surrounded(mesh, points) >= INSIDE_FROM


def _surface_points(mesh) -> np.ndarray:
    return np.concatenate([np.asarray(mesh.vertices, dtype=float), np.asarray(mesh.triangles_center, dtype=float)])


def _clearance(points: np.ndarray, surface: np.ndarray) -> np.ndarray:
    """How far each point is from the nearest point of the surface."""
    return np.array([np.linalg.norm(surface - point, axis=1).min() for point in points])


def _in_vessel(region: Region, structure_id: str, point: np.ndarray) -> bool:
    """Whether a point is within a vessel's own radius of its centre line."""
    for piece in region.pieces_of[structure_id]:
        away = np.linalg.norm(np.asarray(piece.points, dtype=float) - point, axis=1)
        nearest = int(away.argmin())
        if away[nearest] <= piece.radius[nearest]:
            return True
    return False


def middle_of(region: Region, structure_id: str) -> tuple[np.ndarray, str]:
    """A point in this structure, and how it was found: "box", "trunk", "cavity" or "surface"."""
    mesh = region.shapes.meshes[structure_id]
    low, high = np.asarray(mesh.bounds, dtype=float)
    box_middle = (low + high) / 2
    if structure_id in region.pieces_of:
        if _in_vessel(region, structure_id, box_middle):
            return box_middle, "box"
        trunk = region.path(region.pieces_of[structure_id][0].id)
        return trunk.point_at(trunk.length / 2), "trunk"
    if inside(mesh, box_middle[None])[0]:
        return box_middle, "box"
    surface = _surface_points(mesh)
    if not mesh.is_watertight:
        axes = [np.linspace(low[axis], high[axis], GRID + 2)[1:-1] for axis in range(3)]
        grid = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
        share = surrounded(mesh, grid)
        found = grid[share >= WELL_INSIDE_FROM] if (share >= WELL_INSIDE_FROM).any() else grid[share >= INSIDE_FROM]
        if len(found):
            return found[_clearance(found, surface).argmax()], "cavity"
    return surface[np.linalg.norm(surface - box_middle, axis=1).argmin()], "surface"


def middles(region: Region) -> dict[str, list[float]]:
    """The middle of every structure of a region that has a shape."""
    return {structure_id: [round(float(n), DECIMALS) for n in middle_of(region, structure_id)[0]] for structure_id in region.shapes.ids}


def write(region: Region) -> Path:
    """Write a region's middles beside its model."""
    path = region.folder / FILE
    data = {
        "region": region.id,
        "source": "backend/app/middles.py, from model.glb and centerlines.json",
        "units": "metres",
        "middles": middles(region),
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


def read(region: Region) -> dict[str, list[float]]:
    """A region's middles as they are on file."""
    return json.loads((region.folder / FILE).read_text(encoding="utf-8"))["middles"]
