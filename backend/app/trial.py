"""Trying a code animation out before the student is given it.

The session format can check everything about a part except an animation's code,
which can only be judged by running it. So the code the agent hands in is run here
first: Node runs the browser's own animation runner (frontend/src/session/trial.ts,
started by frontend/scripts/try-animation.mjs) with a viewer that draws nothing,
through every step of the part. What goes wrong is sent back to the agent to fix.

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
import re
import shutil
import subprocess
from typing import Callable, Sequence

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

# A trial: the code, how long each step plays in seconds, and the region. Returns the problems
# found (none if it ran clean), or None if it could not be tried at all.
Trial = Callable[[str, Sequence[float], Region], "list[str] | None"]


def forbidden_names(code: str) -> list[str]:
    """The names in the code that an animation may not use, in the order met. Comments don't count."""
    found = _FORBIDDEN.findall(_COMMENTS.sub(" ", code))
    return list(dict.fromkeys(found))


def _bounds(region: Region) -> dict[str, dict[str, list[float]]]:
    """Each structure's box, measured from its mesh as the viewer measures it."""
    return {structure_id: {"min": mesh.bounds[0].tolist(), "max": mesh.bounds[1].tolist()} for structure_id, mesh in region.shapes.meshes.items()}


def try_animation(code: str, seconds: Sequence[float], region: Region) -> list[str] | None:
    """Run an animation's code through every step. Returns what is wrong with it, or None if it could not be tried."""
    node = shutil.which("node")
    if node is None:
        log.warning("Node is not installed, so the animation was not tried before it was sent. Install Node to have its code checked here.")
        return None
    if not (FRONTEND / "node_modules" / "vite").is_dir():
        log.warning("frontend/node_modules is missing, so the animation was not tried before it was sent. Run `npm install` in frontend/.")
        return None
    trial = json.dumps({"code": code, "steps": len(seconds), "seconds": list(seconds), "bounds": _bounds(region)})
    try:
        ran = subprocess.run([node, str(SCRIPT)], input=trial, capture_output=True, text=True, encoding="utf-8", cwd=FRONTEND, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return [f"The code was still running after {TIMEOUT_SECONDS} s of a trial that takes about one: a loop in it never ends, or does far too much work on each frame."]
    except OSError as error:
        log.warning("The animation could not be tried: %s", error)
        return None
    answer = next((line[len(RESULT) :] for line in reversed(ran.stdout.splitlines()) if line.startswith(RESULT)), None)
    if answer is None:
        # The trial itself broke, which is not the code's fault: say so here and let the part through.
        log.warning("The animation's trial run failed (exit %s) and was skipped: %s", ran.returncode, (ran.stderr or ran.stdout).strip()[-600:])
        return None
    return list(json.loads(answer)["problems"])
