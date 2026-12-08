"""What a code animation did when it was tried, written out as text for the critic to read.

The trial (app/trial.py, frontend/src/session/trial.ts) plays an animation's code with a
viewer that draws nothing and, asked for a trace, writes down what each step did: the
colours, what is see-through or hidden, what changes size, where a sample of the dots was
every tenth of a second, and what else the code drew. Those are numbers. This module
turns them into sentences beside each step's notes, so that a reader who cannot see the
screen can tell whether the step shows what its notes say (app/critic.py).

Nothing here is a judgement and no model is asked anything: every line is a lookup or
arithmetic on what was measured.

  - Where a dot is: on a vessel if it is within reach of that vessel's centre line,
    which past the line's end is a few millimetres and not the vessel's width (the
    aorta is wide, and its line begins beside the mitral valve). Otherwise at a leaflet
    or a papillary muscle if it is right at one, and otherwise in the chamber that
    surrounds it: the one whose wall is the first met in most directions from the dot.
    A dot that no chamber surrounds (in a valve's opening, between two chambers, just
    outside a wall) is said to be where structures meet, and takes no part in the
    crossings: which chamber it is in is not known. That is rough where structures lie
    against one another, and the critic is told so.
  - Which way dots go: the same few dots are followed, and each time one is in another
    structure than a tenth of a second before, that is one crossing. Only crossings that
    go mostly one way are reported: two vessels that run side by side trade dots back
    and forth by the roughness of the first rule alone. A leaflet or a papillary muscle
    is somewhere dots are, not somewhere they cross into: a dot that passes a leaflet
    on its way from an atrium to a ventricle made one crossing, between the chambers.
    Along a vessel, whether they gain or lose distance from its start.
  - What can be seen: sight lines from where the viewer's camera stands (app/measure.py),
    stopped by whatever is neither hidden nor see-through. This is what a picture would
    show and the rest of the trace cannot: dots inside a chamber that was left solid.

What a trace cannot tell: whether the animation looks good, or reads well at a glance.
"""

import colorsys
import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from typing import Any, Sequence

import numpy as np

from app import measure
from app.region import Region
from app.session_schemas import CodeAnimation
from app.trial import TrialResult, unshown_steps

# A dot counts as on a vessel within this many metres of its centre line, or within the vessel's own radius and a little.
# The first is wider than the small vessels are: blood is drawn as a stream with some width around a thin artery.
VESSEL_REACH = 0.004
VESSEL_WALL = 1.2
BOX_MARGIN = 0.001
FAR = 0.02  # further than this from everything, a point is nowhere on the model
# A structure drawn less solid than this does not hide what is behind or inside it.
SEE_THROUGH_BELOW = 0.7
STILL = 0.0002  # dots that move less than this between two looks are standing still
MIN_JUMP = 0.005  # a dot that jumps at least this far, and far more than dots usually move, has started its path again
LINE_SPACING = 0.001  # the centre lines are thinned to about this between points: fine enough to say which vessel, and three times quicker
TINY_DOT = 0.0004  # a third of the usual radius: hard to see at the size the heart is drawn
USUAL_DOT = 0.0012
MOSTLY_HIDDEN = 0.5
POORLY_SEEN = 0.6
MAX_SIGHT_LINES = 48  # for all the dots of one step together
END_REACH = 0.008  # what lies within this of a vessel's end is what that end is said to be near
MAX_SURFACE_POINTS = 600  # of each structure's mesh, kept for measuring how near something is to it
PART_REACH = 0.004  # a leaflet or a papillary muscle has a dot that is this near its surface
BEYOND_END = 0.5  # a dot is past a centre line's end when this much of its distance from the end point is along the line's own direction there
JOINS_FROM, JOIN_REACH = 0.5, 0.8  # an end joins another vessel at least half as wide whose line comes within this much of the wider one's radius
# A dot is inside the chamber whose wall is the first met along at least this share of the directions looked in.
SURROUNDED = 0.6
WALL_REACH = 0.08  # how far a wall is looked for
CELL = 0.003  # dots this near one another are taken to be in the same place, and looked up once
# Along the axes only, both ways. A slanted sight line is about a hundred times slower to cast: the search for the
# triangles it may cross begins from the box around the line, which for a slanted one is most of the model.
DIRECTIONS = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=float)
UNSURE = "?"  # counted under this in `_Flow.where`: dots that no chamber surrounds
INSIDE_ANOTHER = 0.8  # a surface with this much of its box inside a bigger one's is a part within it, not a chamber
MAX_LISTED = 8
MIN_SHARE = 0.03

SIDES = tuple(measure.SIDE_DIRECTIONS)


@dataclass(frozen=True)
class Place:
    """Where a point is on the model: the structure, and for a vessel the piece of its centre line and how far along it."""

    structure: str | None
    piece: str | None = None
    along: float = 0.0
    unsure: bool = False  # off every vessel and surrounded by no chamber: `structure` is the nearest wall's, and may be wrong


@dataclass
class _Geometry:
    """A region's centre lines as one array of points, and the boxes of what has no centre line."""

    points: np.ndarray
    radius: np.ndarray
    along: np.ndarray
    outward: np.ndarray  # at the open end of a centre line, the direction the line would go on in; nothing elsewhere
    piece: np.ndarray  # index into `pieces`
    pieces: list[str]
    vessel: np.ndarray  # index into `vessels`
    vessels: list[str]
    surfaces: list[str]
    low: np.ndarray
    high: np.ndarray
    skin: np.ndarray  # points on the surfaces' meshes, surface by surface
    skin_of: np.ndarray  # index into `surfaces`
    skin_starts: np.ndarray  # where each surface's points begin in `skin`
    part: np.ndarray  # for each surface, whether it is a part inside a chamber (a leaflet, a papillary muscle)


@cache
def _geometry(region: Region) -> _Geometry:
    pieces = list(region.pieces)
    vessels = list(dict.fromkeys(region.vessel_of(piece_id) for piece_id in pieces))
    points, radius, along, piece, vessel, outward = [], [], [], [], [], []
    for index, piece_id in enumerate(pieces):
        path = region.path(piece_id)
        kept = [0]
        for number, distance in enumerate(path.along):
            if distance - path.along[kept[-1]] >= LINE_SPACING or number == len(path.along) - 1:
                kept.append(number)
        kept = sorted(set(kept))
        points.append(path.points[kept])
        ends = np.zeros((len(kept), 3))
        if len(kept) > 1:
            # A branch begins inside the vessel it leaves, so only its far end is open.
            for end, inner in ((-1, -2), *(((0, 1),) if region.pieces[piece_id].attach is None else ())):
                onward = path.points[kept[end]] - path.points[kept[inner]]
                ends[end] = onward / (np.linalg.norm(onward) or 1.0)
        outward.append(ends)
        radius.append(path.radius[kept])
        along.append(path.along[kept])
        piece.append(np.full(len(kept), index))
        vessel.append(np.full(len(kept), vessels.index(region.vessel_of(piece_id))))
    at, wide, of, open_end = np.concatenate(points), np.concatenate(radius), np.concatenate(vessel), np.concatenate(outward)
    for index in np.flatnonzero(np.abs(open_end).sum(axis=1) > 0):
        # An end that runs on into another vessel of its own kind of size (the pulmonary trunk into its bifurcation) is
        # no open end: that vessel's line begins inside this one's width. A small branch nearby does not count.
        others = (of != of[index]) & (wide >= JOINS_FROM * wide[index])
        if others.any() and np.min(np.linalg.norm(at[others] - at[index], axis=1) - JOIN_REACH * np.maximum(wide[others], wide[index])) <= 0:
            open_end[index] = 0
    surfaces = [structure_id for structure_id, structure in region.structures.items() if structure.kind == "surface"]
    boxes = np.array([region.shapes.meshes[structure_id].bounds for structure_id in surfaces])
    skin, skin_of = [], []
    for index, structure_id in enumerate(surfaces):
        vertices = np.asarray(region.shapes.meshes[structure_id].vertices)
        vertices = vertices[:: max(1, len(vertices) // MAX_SURFACE_POINTS)]
        skin.append(vertices)
        skin_of.append(np.full(len(vertices), index))
    return _Geometry(
        points=at, radius=wide, along=np.concatenate(along), outward=open_end, piece=np.concatenate(piece), pieces=pieces,
        vessel=np.concatenate(vessel), vessels=vessels, surfaces=surfaces, low=boxes[:, 0], high=boxes[:, 1],
        skin=np.concatenate(skin), skin_of=np.concatenate(skin_of), skin_starts=np.cumsum([0, *(len(points) for points in skin[:-1])]),
        part=np.array([_inside_another(boxes, index) for index in range(len(surfaces))], dtype=bool),
    )  # fmt: skip


def _inside_another(boxes: np.ndarray, index: int) -> bool:
    """Whether most of this box lies inside a bigger one: a valve's leaflet in its ventricle, not a chamber beside a chamber."""
    volume = np.prod(boxes[:, 1] - boxes[:, 0], axis=1)
    shared = np.prod(np.maximum(np.minimum(boxes[:, 1], boxes[index, 1]) - np.maximum(boxes[:, 0], boxes[index, 0]), 0), axis=1)
    return bool(np.any((volume > volume[index]) & (shared >= INSIDE_ANOTHER * volume[index])))


@cache
def _inner_parts(region: Region) -> frozenset[str]:
    """The surfaces that are parts within a chamber: leaflets and papillary muscles."""
    geometry = _geometry(region)
    return frozenset(structure_id for structure_id, part in zip(geometry.surfaces, geometry.part) if part)


_surrounding: dict[tuple[Region, tuple[int, int, int]], tuple[str | None, float]] = {}


def surrounded_by(region: Region, points: np.ndarray) -> list[tuple[str | None, float]]:
    """For each point, the chamber whose wall is the first met in the most directions, and in what share of them.

    The walls are surfaces that are not closed (a ventricle is open at its valves), so "inside" cannot be asked of
    them outright. Leaflets, papillary muscles and vessels in the way are looked through.
    """
    geometry = _geometry(region)
    hollow = {structure_id for structure_id, part in zip(geometry.surfaces, geometry.part) if not part}
    cells = [tuple(int(value) for value in np.round(point / CELL)) for point in points]
    fresh = [cell for cell in dict.fromkeys(cells) if (region, cell) not in _surrounding]
    if fresh:
        origins = np.repeat(np.array(fresh, dtype=float) * CELL, len(DIRECTIONS), axis=0)
        met = region.shapes.crossed(origins, origins + np.tile(DIRECTIONS, (len(fresh), 1)) * WALL_REACH)
        for number, cell in enumerate(fresh):
            first: Counter = Counter()
            for line in met[number * len(DIRECTIONS) : (number + 1) * len(DIRECTIONS)]:
                walls = {structure_id: distance for structure_id, distance in line.items() if structure_id in hollow and distance <= WALL_REACH}
                if walls:
                    first[min(walls, key=walls.__getitem__)] += 1
            wall, count = first.most_common(1)[0] if first else (None, 0)
            _surrounding[region, cell] = (wall, count / len(DIRECTIONS))
    return [_surrounding[region, cell] for cell in cells]


def locate(region: Region, points: Sequence[Sequence[float]], exclude: str | None = None) -> list[Place]:
    """The structure each point is in or nearest to, leaving `exclude` out. Rough: see the top of this module."""
    geometry = _geometry(region)
    at = np.asarray(points, dtype=float).reshape(-1, 3)
    places: list[Place | None] = [None] * len(at)
    skip_vessel = geometry.vessels.index(exclude) if exclude in geometry.vessels else -1
    skip_surface = geometry.surfaces.index(exclude) if exclude in geometry.surfaces else -1
    gaps = np.zeros(len(at))
    vessels: list[Place] = []
    for start in range(0, len(at), 256):  # in batches, so the table of distances stays small
        batch = at[start : start + 256]
        to_lines = np.linalg.norm(batch[:, None, :] - geometry.points[None, :, :], axis=2)
        if skip_vessel >= 0:
            to_lines[:, geometry.vessel == skip_vessel] = np.inf
        nearest = to_lines.argmin(axis=1)
        distance = to_lines[np.arange(len(batch)), nearest]
        radius = geometry.radius[nearest]
        # Beside its centre line a vessel reaches as far as it is wide. Past the line's end it does not: what lies
        # there is whatever the vessel opens into, and a wide vessel would otherwise take in a ball of it.
        past = ((batch - geometry.points[nearest]) * geometry.outward[nearest]).sum(axis=1) > BEYOND_END * distance
        reach = np.where(past, VESSEL_REACH, np.maximum(VESSEL_REACH, radius * VESSEL_WALL))
        for row in range(len(batch)):
            vessel = Place(geometry.vessels[geometry.vessel[nearest[row]]], geometry.pieces[geometry.piece[nearest[row]]], float(geometry.along[nearest[row]]))
            vessels.append(vessel)
            gaps[start + row] = max(0.0, float(distance[row] - radius[row]))
            if distance[row] <= reach[row]:
                places[start + row] = vessel
    # What is on no vessel is measured against the surfaces: this is the slower half, and most dots never get here.
    rest = [index for index, place in enumerate(places) if place is None]
    around = dict(zip(rest, surrounded_by(region, at[rest]))) if rest else {}
    for start in range(0, len(rest), 128):
        rows = rest[start : start + 128]
        batch = at[rows]
        to_skin = np.minimum.reduceat(np.linalg.norm(batch[:, None, :] - geometry.skin[None, :, :], axis=2), geometry.skin_starts, axis=1)
        if skip_surface >= 0:
            to_skin[:, skip_surface] = np.inf
        boxed = np.all((batch[:, None, :] >= geometry.low[None] - BOX_MARGIN) & (batch[:, None, :] <= geometry.high[None] + BOX_MARGIN), axis=2)
        for row, index in enumerate(rows):
            parts = np.where(geometry.part, to_skin[row], np.inf)
            chambers = np.where(~geometry.part & boxed[row], to_skin[row], np.inf)
            anywhere = np.where(~geometry.part, to_skin[row], np.inf)
            if parts.min() <= PART_REACH:
                places[index] = Place(geometry.surfaces[int(parts.argmin())])
            elif np.isfinite(chambers.min()):
                wall, share = around[index]
                sure = wall is not None and wall != exclude and share >= SURROUNDED
                places[index] = Place(wall) if sure else Place(geometry.surfaces[int(chambers.argmin())], unsure=True)
            elif min(anywhere.min(), gaps[index]) > FAR:
                places[index] = Place(None)
            else:
                # In no chamber's box: outside every wall. The nearest thing is named, a chamber only as a guess.
                places[index] = Place(geometry.surfaces[int(anywhere.argmin())], unsure=True) if anywhere.min() < gaps[index] else vessels[index]
    return [place for place in places if place is not None]


# Colours


def colour(value: str, named: dict[str, str]) -> str:
    """A colour as the critic should read it: the name `lumen.colors` gives it, or what kind of colour it is.

    A colour that is a named one drawn darker or paler (a skill may do that) is said to be of its hue.
    """
    value = value.lower()
    for name, known in named.items():
        if known.lower() == value:
            return f"{name} ({value})"

    def hsv(code: str) -> tuple[float, float, float]:
        return colorsys.rgb_to_hsv(*(int(code[index : index + 2], 16) / 255 for index in (1, 3, 5)))

    hue, saturation, brightness = hsv(value)
    if saturation < 0.15:
        return f"{'white' if brightness > 0.9 else 'black' if brightness < 0.15 else 'grey'} ({value})"
    kind = next(name for limit, name in ((0.04, "red"), (0.11, "orange"), (0.2, "yellow"), (0.45, "green"), (0.55, "cyan"), (0.72, "blue"), (0.92, "purple"), (1.01, "red")) if hue < limit)
    kind = f"dark {kind}" if brightness < 0.45 else kind

    def apart(name: str) -> float:
        other, vivid, _ = hsv(named[name].lower())
        return min(abs(other - hue), 1 - abs(other - hue)) if vivid >= 0.15 else 1.0

    close = min(named, key=apart, default=None)
    like = f", the hue of {close}, {'darker' if brightness < hsv(named[close].lower())[2] else 'paler'}" if close is not None and apart(close) < 0.03 else ""
    return f"{kind} ({value}{like})"


# Words


def _listed(names: Sequence[str], most: int = MAX_LISTED) -> str:
    names = list(names)
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "") if names else "none"


def _names(region: Region, ids: Sequence[str], most: int = MAX_LISTED) -> str:
    return _listed([region.name_of(entry_id) for entry_id in ids], most)


def _share(part: float) -> str:
    return f"{round(100 * part)}%"


# Dots


@dataclass
class _Flow:
    """What following a set's dots through a step found."""

    points: np.ndarray  # every place a followed dot was seen
    where: Counter  # structure to how many of those
    moving: bool
    crossings: Counter  # (from structure, to structure) to how many dots made that move
    along: dict[str, tuple[float, int]]  # piece to (metres gained along it in all, moves counted)
    drift: dict[str, np.ndarray]  # piece to the sum of those moves, as a direction in the body
    seen: float = 1.0  # the share of them that can be seen, and the solid structures in the way (`_sight`)
    in_the_way: tuple[str, ...] = ()


def flow(region: Region, tracks: Sequence[Sequence[Sequence[float] | None]]) -> _Flow:
    """Follow the same few dots through a step: where they were, and which way they went."""
    seen = [(dot, sample, point) for dot, track in enumerate(tracks) for sample, point in enumerate(track) if point is not None]
    points = np.array([point for _, _, point in seen], dtype=float).reshape(-1, 3)
    places = locate(region, points)
    at = {(dot, sample): index for index, (dot, sample, _) in enumerate(seen)}
    steps = [(at[dot, sample], at[dot, sample + 1]) for dot, sample, _ in seen if (dot, sample + 1) in at]
    moved = np.array([np.linalg.norm(points[later] - points[earlier]) for earlier, later in steps])
    usual = float(np.median(moved[moved > 0])) if (moved > 0).any() else 0.0
    # A dot that reaches the end of its path is put back at the start: that jump is no movement of blood. It is far
    # longer than a dot's usual move, or, on a short branch, longer and against both the move before it and the one after.
    jump = max(3 * usual, MIN_JUMP)
    move_from = {earlier: points[later] - points[earlier] for earlier, later in steps}

    def back_to_start(earlier: int, later: int, distance: float) -> bool:
        if distance >= jump:
            return True
        before, after = move_from.get(earlier - 1), move_from.get(later)  # a dot's looks follow one another in `seen`
        this = points[later] - points[earlier]
        return distance >= max(1.5 * usual, MIN_JUMP / 2) and before is not None and after is not None and float(this @ before) < 0 and float(this @ after) < 0

    crossings: Counter = Counter()
    along: dict[str, tuple[float, int]] = {}
    drift: dict[str, np.ndarray] = {}
    inner = _inner_parts(region)
    came_from: dict[int, tuple[int, str]] = {}  # dot to the look it was last in a chamber or a vessel at, and which
    for (earlier, later), distance in zip(steps, moved):
        dot, before, after = seen[earlier][0], places[earlier], places[later]
        if back_to_start(earlier, later, float(distance)) or before.structure is None or after.structure is None:
            came_from.pop(dot, None)
            continue
        if before.structure not in inner and not before.unsure:
            came_from[dot] = (earlier, before.structure)
        last = came_from.get(dot)
        if after.structure not in inner and not after.unsure and last is not None and last[1] != after.structure:
            crossings[last[1], after.structure] += 1
        if before.structure == after.structure and before.piece is not None and before.piece == after.piece:
            gained, count = along.get(before.piece, (0.0, 0))
            along[before.piece] = (gained + after.along - before.along, count + 1)
            drift[before.piece] = drift.get(before.piece, np.zeros(3)) + points[later] - points[earlier]
    return _Flow(points, Counter(UNSURE if place.unsure else place.structure for place in places), usual > STILL, crossings, along, drift)


# The model's frame: x toward the patient's left, y up, z toward the front (frontend/src/session/animation.ts).
_WAYS = (("toward the patient's right", "toward the patient's left"), ("downward", "upward"), ("toward the back", "toward the front"))


def heading(moved: np.ndarray) -> str:
    """A direction in the body in words: its main axis, and a second if that is nearly as strong."""
    order = np.argsort(-np.abs(moved))
    said = [_WAYS[axis][int(moved[axis] > 0)] for axis in order[:2] if abs(moved[axis]) >= 0.6 * abs(moved[order[0]]) and abs(moved[axis]) > 0]
    return " and ".join(said) or "nowhere"


@cache
def _ends(region: Region, piece_id: str) -> tuple[str, str]:
    """What lies at the start and at the end of a centre-line piece, in words: how the critic is told which way is which. Empty when they cannot be told apart."""
    geometry = _geometry(region)
    piece, vessel = region.pieces[piece_id], region.vessel_of(piece_id)
    others = geometry.vessel != geometry.vessels.index(vessel)

    def near(point: Sequence[float]) -> str:
        at = np.asarray(point, dtype=float)
        to_lines = np.linalg.norm(geometry.points[others] - at, axis=1) - geometry.radius[others]
        to_skin = np.linalg.norm(geometry.skin - at, axis=1)
        line, skin = int(to_lines.argmin()), int(to_skin.argmin())
        if min(to_lines[line], to_skin[skin]) > END_REACH:
            # Not at anything's wall. It may still be inside a chamber, as a great vein's last point is.
            inside = locate(region, [at], exclude=vessel)[0]
            box = geometry.surfaces.index(inside.structure) if inside.structure in geometry.surfaces else -1
            within = box >= 0 and bool(np.all(at >= geometry.low[box] - BOX_MARGIN) and np.all(at <= geometry.high[box] + BOX_MARGIN))
            return f"its end in {region.name_of(inside.structure)}" if within else "its free end"
        found = geometry.vessels[geometry.vessel[others][line]] if to_lines[line] <= to_skin[skin] else geometry.surfaces[geometry.skin_of[skin]]
        return f"its end at {region.name_of(found)}"

    last = near(piece.points[-1])
    if piece.attach is not None:
        host = region.vessel_of(piece.attach.piece)
        return (f"where it leaves {region.name_of(host)}" if host != vessel else "where it leaves its own main stem"), last
    first = near(piece.points[0])
    # A short vessel that lies against one structure has both ends at it: they cannot be told apart, and are not named.
    return (first, last) if first != last else ("", "")


def _sight(region: Region, flows: list[_Flow], framed: list[str], side: str | None, solid: set[str], first: str) -> str:
    """Work out how many of each set's dots can be seen (`seen` and `in_the_way` of each flow). Returns the side looked from.

    One cast of sight lines for all the dots of a step, since a cast is the slow part. With no side given the
    viewer chooses one: `first` is tried, and the other sides only if most of the dots are hidden from it.
    """
    tagged = [(index, point) for index, found in enumerate(flows) for point in found.points]
    if not tagged or not solid:  # nothing is solid, so nothing hides anything
        return side or first
    if len(tagged) > MAX_SIGHT_LINES:
        tagged = [tagged[i] for i in np.linspace(0, len(tagged) - 1, MAX_SIGHT_LINES).astype(int)]
    points = np.array([point for _, point in tagged])
    best: tuple[str, list[set[str]]] | None = None
    for candidate in [side] if side else [first, *(other for other in SIDES if other != first)]:
        camera = measure._camera(region, framed, measure.SIDE_DIRECTIONS[candidate])  # noqa: SLF001 - where the viewer's camera stands
        origins = np.repeat(camera[None, :], len(points), axis=0)
        reach = np.linalg.norm(points - origins, axis=1)
        covering = [{i for i, met in crossed.items() if i in solid and met < distance - measure.SURFACE_SLACK} for crossed, distance in zip(region.shapes.crossed(origins, points), reach)]
        if best is None or sum(not covers for covers in covering) > sum(not covers for covers in best[1]):
            best = (candidate, covering)
        if sum(not covers for covers in best[1]) >= MOSTLY_HIDDEN * len(points):
            break
    assert best is not None
    for index, found in enumerate(flows):
        mine = [covers for (owner, _), covers in zip(tagged, best[1]) if owner == index]
        if mine:
            found.seen = sum(not covers for covers in mine) / len(mine)
            found.in_the_way = tuple(i for i, _ in Counter(i for covers in mine for i in covers).most_common(4))
    return best[0]


def _dots_lines(region: Region, dots: dict[str, Any], found: _Flow, named: dict[str, str], seen_from: str, chosen: bool) -> list[str]:
    """One set of dots in words. The first line says what they are; the rest, where they are and which way they go."""
    radius = float(dots.get("radius") or 0)
    size = f"radius {1000 * radius:.1f} mm" + (f", which is very small (the usual is {1000 * USUAL_DOT:.1f} mm) and may be hard to see" if radius < TINY_DOT else "")
    if len(found.points) == 0:  # drawn, but none was followed: say so, and nothing about a size that was never measured
        return [f"up to {dots.get('drawn', 0)} drawn at once, {colour(dots.get('color', '#000000'), named)}. None of them could be followed, so where they are and how big is not known."]
    lines = [f"up to {dots.get('drawn', 0)} drawn at once, {colour(dots.get('color', '#000000'), named)}, {size}."]
    total = sum(found.where.values())
    shares = [(structure, count / total) for structure, count in found.where.most_common() if count / total >= MIN_SHARE]
    said = {None: "away from the model", UNSURE: "where structures meet (which one is not known)"}
    lines.append("    Where they are: " + ", ".join(f"{said[structure] if structure in said else region.name_of(structure)} {_share(part)}" for structure, part in shares[:MAX_LISTED]) + ".")
    if not found.moving:
        lines.append("    They stand still.")
    else:
        enough = max(3, 0.04 * sum(found.crossings.values()))
        moves = []
        for pair in sorted({frozenset(pair) for pair in found.crossings}, key=lambda pair: -sum(found.crossings[a, b] for a in pair for b in pair if a != b)):
            one, other = sorted(pair, key=lambda structure: -found.crossings[structure, next(iter(pair - {structure}))])
            forward, back = found.crossings[one, other], found.crossings[other, one]
            if forward + back < enough:
                continue
            if forward >= 2 * back + 1:
                moves.append(f"from {region.name_of(one)} into {region.name_of(other)} ({forward} crossings, {back} the other way)")
        if moves:
            lines.append("    They cross: " + "; ".join(moves[:MAX_LISTED]) + ".")
        directions = 0
        for piece_id, (gained, count) in sorted(found.along.items(), key=lambda item: -item[1][1])[:MAX_LISTED]:
            if count < 3 or abs(gained) / count < STILL:
                continue
            start, end = _ends(region, piece_id)
            toward, away = (end, start) if gained > 0 else (start, end)
            ends = f", toward {toward}, away from {away}" if start else ""
            lines.append(f"    Along {region.name_of(region.vessel_of(piece_id))} ({piece_id}): {heading(found.drift[piece_id])}{ends}.")
            directions += 1
        if not moves and not directions:
            lines.append("    They move, but stay within the structures above, with no one direction that could be measured.")
    if found.seen >= 0.95:  # as good as all: nothing to say
        return lines
    said = f"    Seen from the {seen_from}{' (the viewer chooses the side)' if chosen else ''}: {_share(found.seen)} of them."
    if found.in_the_way:
        said += " The rest are inside or behind what is drawn solid: " + ", ".join(region.name_of(i) for i in found.in_the_way) + "."
    if found.seen < MOSTLY_HIDDEN:
        said += " MOST OF THESE DOTS CANNOT BE SEEN."
    lines.append(said)
    return lines


# A step, and the whole


def _step_lines(
    region: Region, part: CodeAnimation, index: int, step: dict[str, Any], named: dict[str, str], unshown: dict[int, dict[str, Any]], said_before: dict[str, tuple[int, str]]
) -> list[str]:
    """One step in words. `said_before` is the sets of dots already described, so that one a later step draws again is not described twice."""
    planned = part.steps[index]
    lines = [f'Step {index + 1} of {len(part.steps)}: "{planned.title}" (plays {planned.seconds:g} s)', "  The student reads:"]
    lines += [f"    - {statement.text}" for statement in planned.statements]
    lines.append("  What the code did:")

    known = set(region.structures)
    framed = [i for i in step.get("framed") or [] if i in known] or [i for i in part.view.look_at if i in known] or list(region.structures)
    side = step.get("side") if step.get("framed") else part.view.side
    asked = "the camera was not moved by the code; the part opens framing" if not step.get("framed") else "the camera frames"
    lines.append(f"  Camera: {asked} {_names(region, framed)}, {'from the ' + side if side else 'from the side the viewer chooses'}.")

    by_colour: dict[str, list[str]] = {}
    for structure_id, value in (step.get("tints") or {}).items():
        by_colour.setdefault(value, []).append(structure_id)
    for value, ids in by_colour.items():
        lines.append(f"  Tinted {colour(value, named)}: {_names(region, ids)}.")
    if not by_colour:
        lines.append("  Tinted: nothing.")
    lines.append(f"  Labelled by name: {_names(region, step.get('labelled') or [])}.")
    notes = [f'"{note["text"]}" on {region.name_of(note["structure"])}' if note.get("structure") else f'"{note["text"]}" at a point near {_names(region, [p.structure for p in locate(region, [note["point"]]) if p.structure]) }' for note in step.get("notes") or []]
    if notes:
        lines.append("  Captions on the model: " + "; ".join(notes) + ".")

    hidden = set(region.expand(list(part.hide))) | set(step.get("hidden") or [])
    faint = {i: opacity for i, opacity in (step.get("seeThrough") or {}).items() if i not in hidden}
    solid = set(region.structures) - hidden - {i for i, opacity in faint.items() if opacity < SEE_THROUGH_BELOW}
    if not solid:
        lines.append("  Nothing is drawn solid: every structure is see-through or hidden.")
    elif len(solid) <= len(region.structures) / 2:
        lines.append(f"  Drawn solid: {_names(region, sorted(solid), 12)}. Everything else is see-through or hidden.")
    else:
        see_through = sorted(i for i in faint if faint[i] < SEE_THROUGH_BELOW)
        lines.append(f"  See-through: {_names(region, see_through, 12)}. Hidden: {_names(region, sorted(hidden), 12)}. Everything else is drawn solid.")

    for structure_id, size in (step.get("scales") or {}).items():
        beats = size.get("turns", 0) / 2
        lines.append(f"  Changes size: {region.name_of(structure_id)}, between {size['min']:.2f} and {size['max']:.2f} of its own size, about {beats:g} times in the {step.get('played', planned.seconds):g} s that were played.")

    # A set whose dots have colours of their own (blue on the right side, red on the left) is told as one set per colour.
    drawn: list[dict[str, Any]] = []
    labels: list[str] = []
    for number, dots in enumerate(step.get("dots") or [], start=1):
        tracks, each = dots.get("tracks") or [], dots.get("trackColors") or []
        groups = Counter(each) if len(each) == len(tracks) else Counter()
        if len(groups) < 2:
            drawn.append(dots)
            labels.append(str(number))
            continue
        for value, count in groups.most_common():
            drawn.append({**dots, "color": value, "drawn": round(dots.get("drawn", 0) * count / len(tracks)), "tracks": [track for track, mine in zip(tracks, each) if mine == value]})
            labels.append(f"{number}, its {colour(value, named).split(' (')[0]} dots")
    flows = [flow(region, dots.get("tracks") or []) for dots in drawn]
    seen_from = _sight(region, flows, framed, side, solid, part.view.side or "anterior")
    for number, dots, found in zip(labels, drawn, flows):
        described = _dots_lines(region, dots, found, named, seen_from, side is None)
        # The same dots doing the same as in an earlier step (a stream that runs throughout) are said once. Small changes in the numbers do not count.
        key = re.sub(r"\d+", "#", "\n".join(described))
        if key in said_before:
            lines.append(f"  Dots, set {number}: the same dots, doing the same, as set {said_before[key][1]} in step {said_before[key][0]}.")
        else:
            said_before[key] = (index + 1, number)
            lines += [f"  Dots, set {number}: {described[0]}", *described[1:]]
    if not drawn:
        lines.append("  Dots: none drawn in this step.")

    for drawing in step.get("drawings") or []:
        place = locate(region, [drawing["center"]])[0]
        length = 100 * max(drawing["size"])
        tone = f", {colour(drawing['color'], named)}" if drawing.get("color") else ""
        lines.append(f"  Also drawn by the code: a {drawing['kind']} about {length:.1f} cm across, near {region.name_of(place.structure) if place.structure else 'nothing on the model'}{tone}.")

    pointed = [i for i in dict.fromkeys([*(step.get("labelled") or []), *(note["structure"] for note in step.get("notes") or [] if note.get("structure"))]) if i in known]
    # With no side given the viewer takes the side they are seen best from, so there is nothing to check.
    if pointed and side and solid - set(pointed):
        view = measure.what_hides(region, structures=pointed, look_at=framed, hidden=sorted(set(region.structures) - solid), sides=[side]).sides[0]
        if view.visible < POORLY_SEEN:
            lines.append(
                f"  Of what is labelled or captioned, only {_share(view.visible)} can be seen from the {view.side}; "
                f"in front of it, drawn solid: {_listed([blocker.name for blocker in view.blockers[:4]])}."
            )
    if index + 1 in unshown:
        flagged = unshown[index + 1]
        lines.append(
            f"  Check: the notes name {_names(region, flagged['named'])}, and none of them is tinted, labelled, framed or captioned in a way that sets this step apart from the others"
            + (" (dots are drawn, which may be on them: see above)." if flagged["dots"] else ".")
        )
    return lines


def write_trace(part: CodeAnimation, result: TrialResult, region: Region, intent: str = "") -> str:
    """The whole animation as text: what it is for, and for each step what the student reads and what the code did."""
    if result.trace is None:
        raise ValueError("the trial was not asked for a trace")
    named = dict(result.colors)
    notes = [[statement.text for statement in step.statements] for step in part.steps]
    unshown = {flagged["step"]: flagged for flagged in unshown_steps(notes, result.steps, region)}
    lines = [f'Animation: "{part.title}"']
    if intent.strip():
        lines.append(f"What it is meant to teach: {intent.strip()}")
    if part.statements:
        lines += ["Its introduction, which the student reads before the steps:", *(f"  - {statement.text}" for statement in part.statements)]
    lines.append(f"It has {len(part.steps)} steps. The colours it may use by name: " + ", ".join(f"{name} {value}" for name, value in named.items()) + ".")
    if result.problems:
        lines += ["The trial run found these problems:", *(f"  - {problem}" for problem in result.problems)]
    said_before: dict[str, tuple[int, str]] = {}
    for index, step in enumerate(result.trace[: len(part.steps)]):
        lines += ["", *_step_lines(region, part, index, step, named, unshown, said_before)]
    if len(result.trace) < len(part.steps):
        lines += ["", f"The code failed before step {len(result.trace) + 1} was played, so there is nothing to say about the steps from there on."]
    return "\n".join(lines)
