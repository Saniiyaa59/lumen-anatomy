"""Playing a scene through in code, beat by beat, to know what is on screen in each.

A scene's actions change the model step by step: tints, fades and labels last
until a later beat changes them, while a pulse or a blockage runs only during its
own beat. `walk` works out what each beat shows, the same way the browser's
player does, so that the backend can check a scene before it is sent:

  - nothing is tinted, labelled, pulsed or blocked while it is hidden;
  - every camera move frames something that can be seen.

Visibility from the camera (what is in front of what) is checked on top of this
by the agent, beat by beat, with the states this returns.

Unknown ids are skipped here: app/session_check.py reports them.
"""

from dataclasses import dataclass, field

from app.region import Region
from app.session_schemas import Block, Fade, Label, PulseAction, Scene, Tint, TintRole, Unlabel, Untint, View


@dataclass
class BeatState:
    """What is on the model while one beat plays."""

    view: View  # the camera during this beat
    hidden: set[str] = field(default_factory=set)  # structures at opacity 0
    see_through: dict[str, float] = field(default_factory=dict)  # structures between 0 and 1, by opacity
    tinted: dict[str, TintRole] = field(default_factory=dict)
    labelled: set[str] = field(default_factory=set)
    pulses: list[PulseAction] = field(default_factory=list)  # this beat's only
    block: Block | None = None  # this beat's only


def _known(region: Region, ids: list[str], groups: bool = False) -> list[str]:
    """The structures these ids stand for, leaving out ids that are not in the region."""
    known = [i for i in ids if i in region.structures or (groups and i in region.groups)]
    return region.expand(known)


def walk(scene: Scene, region: Region, path: str = "part") -> tuple[list[BeatState], list[str]]:
    """What each beat of a scene shows, and every place a beat acts on something the student can't see."""
    problems: list[str] = []
    states: list[BeatState] = []
    view = scene.view
    hidden = set(_known(region, scene.hide, groups=True))
    see_through: dict[str, float] = {}
    tinted: dict[str, TintRole] = {}
    labelled: set[str] = set()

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
            elif isinstance(action, (PulseAction, Block)):
                places = [action.start, *([action.to] if action.to else [])] if isinstance(action, PulseAction) else [action.at]
                for place in places:
                    vessel = region.vessel_of(place.piece) if place.piece in region.pieces else None
                    if vessel in hidden:
                        what = "pulse" if isinstance(action, PulseAction) else "blockage"
                        problems.append(f"{action_path}: the {what} is on {vessel}, which is hidden at this point. Fade it back in first.")
                        break
                if isinstance(action, PulseAction):
                    pulses.append(action)
                else:
                    block = action
        framed = [structure_id for structure_id in view.look_at if structure_id in region.structures]
        if framed and all(structure_id in hidden for structure_id in framed):
            problems.append(f"{beat_path}: the camera frames {', '.join(framed)}, and all of it is hidden at this point")
        states.append(
            BeatState(view=view, hidden=set(hidden), see_through=dict(see_through), tinted=dict(tinted), labelled=set(labelled), pulses=pulses, block=block)
        )
    return states, problems
