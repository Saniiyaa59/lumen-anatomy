"""Trying a code animation out before the student is given it.

The session format can check everything about a part except an animation's code,
which can only be judged by running it. So the code the agent hands in is run here
first: Node runs the browser's own animation runner (frontend/src/session/trial.ts,
started by frontend/scripts/try-animation.mjs) with a viewer that draws nothing,
through every step of the part. What goes wrong is sent back to the agent to fix.

The trial also says what each step showed: what it tinted, labelled, framed or put
a note on. `unshown_steps` compares what is particular to a step (shown by a means that
not every step uses on it, so a route tinted throughout counts for no step) with the
structures the step's notes name. A step whose notes name structures it shows none of
is logged, for now without sending the part back (see docs/decisions.md).
evaluation/checks.py counts them.

This needs Node and the frontend's packages (`npm install` in frontend/). Without
them the trial is skipped with a warning in the terminal, and a mistake in the code
is first seen in the student's browser, which reports it back (see
`Agent.repair`).

The code is run as it is, on this machine, with what this process may do. It comes
from our own agent and the names that reach the system are hidden from it (and
refused at hand-in, see `forbidden_names`), which stops accidents and not intent.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Callable, Sequence

from app.config import REPO_ROOT
from app.region import Region

log = logging.getLogger("uvicorn.error")

FRONTEND = REPO_ROOT / "frontend"
SCRIPT = FRONTEND / "scripts" / "try-animation.mjs"
RESULT = "LUMEN_TRIAL_RESULT "
# A trial takes about a second. One that is still running after this is stuck in the code.
TIMEOUT_SECONDS = 30

# Names an animation has no use for: they reach the page, the network or the machine.
# The runner hides most of them from the code as well (BLOCKED in frontend/src/session/animation.ts).
# Left out are names code might well give a variable of its own (`location`, `top`, `history`): the runner hides those.
FORBIDDEN = (
    "window", "document", "globalThis", "fetch", "XMLHttpRequest", "WebSocket", "Worker", "localStorage", "sessionStorage",
    "eval", "Function", "import", "require", "process", "setTimeout", "setInterval", "requestAnimationFrame",
)  # fmt: skip
_FORBIDDEN = re.compile(r"(?<![\w$.])(" + "|".join(FORBIDDEN) + r")(?![\w$])")
_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)

# A trial: the code, how long each step plays in seconds, the region, and each step's notes
# (keyword `notes`, for the log). Returns the problems found (none if it ran clean), or None if
# it could not be tried at all.
Trial = Callable[..., "list[str] | None"]

# Groups too broad to say anything when named: every step shows part of the heart.
BROAD = {"heart", "arterial_system", "venous_system", "valvular_complex_of_heart", "systemic_arteries", "systemic_veins", "arteries_of_heart"}
# Names students and textbooks use that the atlas does not.
OTHER_NAMES = {
    "mitral valve": "left_atrioventricular_valve",
    "bicuspid valve": "left_atrioventricular_valve",
    "tricuspid valve": "right_atrioventricular_valve",
    "left anterior descending": "anterior_interventricular_artery",
    "LAD": "anterior_interventricular_artery",
    "circumflex": "circumflex_artery_of_heart",
    "RCA": "right_coronary_artery",
    "superior vena cava": "superior_vena_cava",
    "SVC": "superior_vena_cava",
    "inferior vena cava": "inferior_vena_cava_thoracic_part",
    "IVC": "inferior_vena_cava_thoracic_part",
    "aortic arch": "aortic_arch",
}  # fmt: skip
PLURALS = {"venae cavae": ("superior_vena_cava", "inferior_vena_cava_thoracic_part")}
MEANS = ("tinted", "labelled", "framed", "noted")  # how a step can show a structure by name (frontend/src/session/trial.ts)


@dataclass
class TrialResult:
    """What a trial found wrong, and what each step showed, one per step: the ids under each of MEANS, and "dots" (bool).

    Asked for a trace, also what each step did in full (`StepTrace` in frontend/src/session/trial.ts) and the
    colours `lumen.colors` names; app/trace.py writes those out as text.
    """

    problems: list[str]
    steps: list[dict[str, Any]]
    trace: list[dict[str, Any]] | None = None
    colors: dict[str, str] = field(default_factory=dict)


def forbidden_names(code: str) -> list[str]:
    """The names in the code that an animation may not use, in the order met. Comments don't count."""
    found = _FORBIDDEN.findall(_COMMENTS.sub(" ", code))
    return list(dict.fromkeys(found))


def _bounds(region: Region) -> dict[str, dict[str, list[float]]]:
    """Each structure's box, measured from its mesh as the viewer measures it."""
    return {structure_id: {"min": mesh.bounds[0].tolist(), "max": mesh.bounds[1].tolist()} for structure_id, mesh in region.shapes.meshes.items()}


def try_animation(
    code: str, seconds: Sequence[float], region: Region, notes: Sequence[Sequence[str]] | None = None, skills: Sequence[dict[str, str]] = ()
) -> list[str] | None:
    """Run an animation's code through every step. Returns what is wrong with it, or None if it could not be tried.

    With `notes`, each step's statements, a step that shows none of the structures its notes name is logged.
    `skills` is the saved skills the code may call, each {"name", "code"} (app/skills.py).
    """
    result = run_trial(code, seconds, region, skills)
    if result is None:
        return None
    if notes is not None:
        for step in unshown_steps(notes, result.steps, region):
            log.warning(
                "Animation step %d's notes name %s, but the step shows %s%s. Logged only; the part is not sent back.",
                step["step"], ", ".join(region.name_of(i) for i in step["named"]), ", ".join(region.name_of(i) for i in step["shown"]) or "nothing of its own",
                " (it draws dots, which may follow them)" if step["dots"] else "",
            )  # fmt: skip
    return result.problems


# The code under trial was written by Claude, and what a student typed can sway what Claude writes. Reading it for
# forbidden names is no fence (`"pro" + "cess"` gets past), so the process it runs in has nothing worth reaching: none
# of the backend's environment, where a deployed copy keeps its API key, and no files but the ones it needs. It can
# still use the network, but holds nothing to send there.
PASSED_ON = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
MEMORY_MB = 512


@cache
def _fence(node: str) -> tuple[str, ...]:
    """Node's flags that keep the trial to reading the frontend and the assets: no writing, no other programs."""
    # --allow-addons because Vite's bundler is a native module.
    # Vite also looks for these two in every folder above, and stops if it may not.
    workspace = [folder / name for folder in FRONTEND.parents for name in ("pnpm-workspace.yaml", "lerna.json")]
    flags = ("--permission", "--allow-addons", *(f"--allow-fs-read={path}" for path in (FRONTEND, REPO_ROOT / "assets", *workspace)))
    memory = f"--max-old-space-size={MEMORY_MB}"
    if subprocess.run([node, *flags, "-e", ""], capture_output=True).returncode != 0:  # Node before 22.13
        log.warning("This Node can't limit what an animation's trial may read. Update Node to 22.13 or later.")
        return (memory,)
    return (memory, "--disable-warning=SecurityWarning", *flags)


def _as_nobody() -> dict[str, Any]:
    """In a container the backend is root; the trial needn't be."""
    return {"user": "nobody", "group": "nogroup", "extra_groups": []} if sys.platform == "linux" and os.geteuid() == 0 else {}


def run_trial(code: str, seconds: Sequence[float], region: Region, skills: Sequence[dict[str, str]] = (), trace: bool = False) -> TrialResult | None:
    """Run an animation's code through every step: what is wrong with it and what each step showed, or None if it could not be tried.

    With `trace`, what each step did is written down in full as well, for the critic (app/critic.py).
    """
    node = shutil.which("node")
    if node is None:
        log.warning("Node is not installed, so the animation was not tried before it was sent. Install Node to have its code checked here.")
        return None
    if not (FRONTEND / "node_modules" / "vite").is_dir():
        log.warning("frontend/node_modules is missing, so the animation was not tried before it was sent. Run `npm install` in frontend/.")
        return None
    trial = json.dumps({"code": code, "steps": len(seconds), "seconds": list(seconds), "bounds": _bounds(region), "skills": [dict(skill) for skill in skills], "trace": trace})
    try:
        ran = subprocess.run(
            [node, *_fence(node), str(SCRIPT)], input=trial, capture_output=True, text=True, encoding="utf-8", cwd=FRONTEND, timeout=TIMEOUT_SECONDS,
            env={name: os.environ[name] for name in PASSED_ON if name in os.environ}, **_as_nobody(),
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return TrialResult([f"The code was still running after {TIMEOUT_SECONDS} s of a trial that takes about one: a loop in it never ends, or does far too much work on each frame."], [])
    except OSError as error:
        log.warning("The animation could not be tried: %s", error)
        return None
    answer = next((line[len(RESULT) :] for line in reversed(ran.stdout.splitlines()) if line.startswith(RESULT)), None)
    if answer is None:
        # The trial itself broke, which is not the code's fault: say so here and let the part through.
        log.warning("The animation's trial run failed (exit %s) and was skipped: %s", ran.returncode, (ran.stderr or ran.stdout).strip()[-600:])
        return None
    found = json.loads(answer)
    return TrialResult(list(found["problems"]), list(found.get("steps", [])), found.get("trace"), dict(found.get("colors") or {}))


@cache
def _names(region: Region) -> list[tuple[re.Pattern[str], tuple[str, ...]]]:
    """Every name a step's notes might use for a structure or group, longest first, with what it means."""
    names: dict[str, tuple[str, ...]] = {}
    for entry_id in [*region.structures, *region.groups]:
        if entry_id in BROAD:
            continue
        name = region.name_of(entry_id)
        if name.startswith("Unnamed"):
            continue
        for form in {name, re.sub(r"\s*\(.*?\)", "", name), re.sub(r" of heart$", "", name)}:
            names.setdefault(form.strip().lower(), (entry_id,))
    names.update({name.lower(): (entry_id,) for name, entry_id in OTHER_NAMES.items() if not name.isupper()})
    names.update({name.lower(): ids for name, ids in PLURALS.items()})
    patterns = [(re.compile(r"(?<![\w-])" + re.escape(name) + r"s?(?![\w-])", re.IGNORECASE), ids) for name, ids in names.items()]
    # Abbreviations count only in capitals: "LAD", not "lad".
    patterns += [(re.compile(r"(?<![\w-])" + name + r"(?![\w-])"), (entry_id,)) for name, entry_id in OTHER_NAMES.items() if name.isupper()]
    return sorted(patterns, key=lambda pattern: -len(pattern[0].pattern))


def named_structures(text: str, region: Region) -> list[str]:
    """The structures and groups a statement names, in the order met. A longer name wins over one inside it."""
    found: list[tuple[int, str]] = []
    taken = [False] * len(text)
    for pattern, ids in _names(region):
        for match in pattern.finditer(text):
            if any(taken[match.start() : match.end()]):
                continue
            taken[match.start() : match.end()] = [True] * (match.end() - match.start())
            found += [(match.start(), entry_id) for entry_id in ids]
    return list(dict.fromkeys(entry_id for _, entry_id in sorted(found)))


def _covers(entry_id: str, region: Region) -> set[str]:
    """What showing counts for a named entry: it, what is inside it, and the structures it sits in (a valve's leaflet shows the valve)."""
    inside = set(region.structures_under(entry_id)) if entry_id in region.groups else set()
    return {entry_id, *inside, *(parent for parent in region.ancestors(entry_id) if parent not in BROAD)}


def own_shown(steps: Sequence[dict[str, Any]]) -> list[set[str]]:
    """What each step shows that not every step shows the same way: by each means, less what every step has by it.

    An animation that tints the whole route in every step and labels one chamber per step shows, at each step, that chamber.
    With one step there is nothing to compare, and all it shows is its own.
    """
    every = {means: set.intersection(*(set(step.get(means, [])) for step in steps)) if len(steps) > 1 else set() for means in MEANS}
    return [{entry_id for means in MEANS for entry_id in set(step.get(means, [])) - every[means]} for step in steps]


def unshown_steps(notes: Sequence[Sequence[str]], steps: Sequence[dict[str, Any]], region: Region) -> list[dict[str, Any]]:
    """Steps whose notes name structures the step shows none of, by what is particular to it (`own_shown`).

    A step that names nothing, or whose trial reported nothing (the code failed), is left out.
    Each is {"step": number from 1, "named": ids, "shown": its own ids, "dots": whether it draws dots}.
    """
    flagged = []
    for number, (texts, step, own) in enumerate(zip(notes, steps, own_shown(steps)), start=1):
        named = list(dict.fromkeys(entry_id for text in texts for entry_id in named_structures(text, region)))
        if not named:
            continue
        shown = set(own)
        shown |= {inside for entry_id in shown if entry_id in region.groups for inside in region.structures_under(entry_id)}
        if not any(_covers(entry_id, region) & shown for entry_id in named):
            flagged.append({"step": number, "named": named, "shown": sorted(own), "dots": bool(step["dots"])})
    return flagged
