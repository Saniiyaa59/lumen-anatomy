"""Playing a scene through in code, beat by beat, to know what is on screen in each.

A scene's actions change the model step by step: tints, fades and labels last
until a later beat changes them, while a pulse or a blockage runs only during its
own beat. `walk` works out what each beat shows, the same way the browser's
player does, so that the backend can check a scene before it is sent:

  - nothing is tinted, labelled, noted, pulsed or blocked while it is hidden;
  - every camera move frames something that can be seen.

While `ghost` is on, everything a beat is not acting on is drawn see-through; the
states this returns already hold the opacity every structure ends up with.

Visibility from the camera (what is in front of what) is checked on top of this
by the agent, beat by beat, with the states this returns.

Unknown ids are skipped here: app/session_check.py reports them.
"""

from dataclasses import dataclass, field

from app import measure
from app.region import Region
from app.session_schemas import Block, Fade, Ghost, Label, Note, PulseAction, Scene, Tint, TintRole, Unghost, Unlabel, Untint, View


@dataclass
class BeatState:
    """What is on the model while one beat plays."""

    view: View  # the camera during this beat
    hidden: set[str] = field(default_factory=set)  # structures at opacity 0
    see_through: dict[str, float] = field(default_factory=dict)  # structures between 0 and 1, by opacity, ghosting included
    tinted: dict[str, TintRole] = field(default_factory=dict)
    labelled: set[str] = field(default_factory=set)
    pulses: list[PulseAction] = field(default_factory=list)  # this beat's only
    block: Block | None = None  # this beat's only
    notes: list[Note] = field(default_factory=list)  # this beat's only
    ghost: float | None = None  # the ghosting opacity, while ghosting is on
    solid: set[str] = field(default_factory=set)  # what the beat acts on, kept solid by ghosting


def _known(region: Region, ids: list[str], groups: bool = False) -> list[str]:
    """The structures these ids stand for, leaving out ids that are not in the region."""
    known = [i for i in ids if i in region.structures or (groups and i in region.groups)]
    return region.expand(known)


def _reached(region: Region, action: PulseAction | Block) -> set[str]:
    """The vessels a pulse runs through or a blockage greys out, so ghosting leaves them solid."""
    try:
        if isinstance(action, Block):
            stretches = measure.beyond(region, action.at.piece, action.at.at).stretches
        elif action.to is not None:
            stretches = measure.route(region, action.start.piece, action.start.at, action.to.piece, action.to.at).segments
        else:
            stretches = measure.beyond(region, action.start.piece, action.start.at).stretches
    except (KeyError, ValueError):
        return set()  # a bad place is reported by app/session_check.py
    return {region.vessel_of(stretch.piece) for stretch in stretches}


def walk(scene: Scene, region: Region, path: str = "part") -> tuple[list[BeatState], list[str]]:
    """What each beat of a scene shows, and every place a beat acts on something the student can't see."""
    problems: list[str] = []
    states: list[BeatState] = []
    view = scene.view
    hidden = set(_known(region, scene.hide, groups=True))
    see_through: dict[str, float] = {}
    tinted: dict[str, TintRole] = {}
    labelled: set[str] = set()
    ghost: float | None = None

    for index, beat in enumerate(scene.beats):
        beat_path = f"{path}.beats[{index}]"
        if beat.view is not None:
            view = beat.view
        # Fades first, so a beat can bring something back and then tint it.
        for action in beat.actions:
            if isinstance(action, Fade):
                for structure_id in _known(region, action.structures, groups=True):
                    see_through.pop(structure_id, None)
                    if action.opacity == 0:
                        hidden.add(structure_id)
                    else:
                        hidden.discard(structure_id)
                        if action.opacity < 1:
                            see_through[structure_id] = action.opacity
        pulses: list[PulseAction] = []
        block: Block | None = None
        notes: list[Note] = []
        solid: set[str] = set()
        for number, action in enumerate(beat.actions):
            action_path = f"{beat_path}.actions[{number}]"
            if isinstance(action, Tint):
                for structure_id in _known(region, action.structures):
                    if structure_id in hidden:
                        problems.append(f"{action_path}.structures: {structure_id} is hidden at this point, so its tint can't be seen. Fade it back in first.")
                    tinted[structure_id] = action.role
            elif isinstance(action, Untint):
                for structure_id in action.structures:
                    tinted.pop(structure_id, None)
            elif isinstance(action, Label):
                for structure_id in _known(region, action.structures):
                    if structure_id in hidden:
                        problems.append(f"{action_path}.structures: {structure_id} is hidden at this point, so its label would point at nothing. Fade it back in first.")
                    labelled.add(structure_id)
            elif isinstance(action, Unlabel):
                labelled.difference_update(action.structures)
            elif isinstance(action, Ghost):
                ghost = action.opacity
            elif isinstance(action, Unghost):
                ghost = None
            elif isinstance(action, Note):
                if action.structure is not None:
                    on = action.structure if action.structure in region.structures else None
                else:
                    on = region.vessel_of(action.at.piece) if action.at.piece in region.pieces else None
                if on in hidden:
                    problems.append(f"{action_path}: the note is on {on}, which is hidden at this point. Fade it back in first.")
                if on is not None:
                    solid.add(on)
                notes.append(action)
            elif isinstance(action, (PulseAction, Block)):
                places = [action.start, *([action.to] if action.to else [])] if isinstance(action, PulseAction) else [action.at]
                for place in places:
                    vessel = region.vessel_of(place.piece) if place.piece in region.pieces else None
                    if vessel in hidden:
                        what = "pulse" if isinstance(action, PulseAction) else "blockage"
                        problems.append(f"{action_path}: the {what} is on {vessel}, which is hidden at this point. Fade it back in first.")
                        break
                solid |= _reached(region, action)
                if isinstance(action, PulseAction):
                    pulses.append(action)
                else:
                    block = action
        framed = [structure_id for structure_id in view.look_at if structure_id in region.structures]
        if framed and all(structure_id in hidden for structure_id in framed):
            problems.append(f"{beat_path}: the camera frames {', '.join(framed)}, and all of it is hidden at this point")
        solid |= set(tinted) | labelled
        shown = dict(see_through)
        if ghost is not None:
            for structure_id in region.structures:
                if structure_id not in hidden and structure_id not in solid and structure_id not in see_through:
                    shown[structure_id] = ghost
        states.append(
            BeatState(
                view=view,
                hidden=set(hidden),
                see_through=shown,
                tinted=dict(tinted),
                labelled=set(labelled),
                pulses=pulses,
                block=block,
                notes=notes,
                ghost=ghost,
                solid=solid,
            )
        )
    return states, problems
