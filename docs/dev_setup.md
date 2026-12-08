# Developer setup

Works on macOS and Windows. The only difference is how you activate the Python virtual environment.

## Prerequisites

- Node.js 22+ (npm 10+)
- Python 3.11+ (developed on 3.13). On macOS: `brew install python@3.13 node`
- Git

## First-time setup

From the repo root:

```bash
cp .env.example .env        # then fill in values as phases need them
```

Backend:

```bash
cd backend
python3 -m venv .venv       # Windows: python -m venv .venv
```

Activate the virtual environment (every new terminal):

| Shell | Command (from `backend/`) |
| --- | --- |
| macOS / Linux | `source .venv/bin/activate` |
| Windows, Git Bash | `source .venv/Scripts/activate` |
| Windows, PowerShell | `.venv\Scripts\Activate.ps1` |

Then install:

```bash
python -m pip install -r requirements-dev.txt
```

Run this again after pulling a change to `requirements.txt`. The geometry packages (`numpy`, `rtree`, `trimesh`) were added on 2026-11-14; without them the backend still starts, but the tests that ask what can be seen fail. `pypdf` was added on 2026-11-17; without it uploaded notes can't be searched (the session still works from the facts Claude reads at the start), and one test is skipped.

Frontend:

```bash
cd frontend
npm install
```

## The session agent

Study sessions come from the hand-written sample unless the agent is switched on. The sample is free and needs no key.

To have Claude build sessions, set these in the repo-root `.env` and restart the backend:

```bash
ANTHROPIC_API_KEY=...      # never commit this
SESSION_SOURCE=agent
```

Every session then costs API credit, including ones started by accident while testing the app, so set `SESSION_SOURCE=sample` again when you are done. `LLM_MODEL` and `LLM_EFFORT` are optional (see `.env.example`).

To run one real session without the app and see what it built and what it used:

```bash
cd backend
python -m scripts.try_agent "Prepare me on the blood supply of the heart" --wrong
```

To have the agent write one animation without a whole session around it, and see every hand-in and what it cost (about $0.50 each on 2026-12-05):

```bash
cd backend
python -m scripts.try_animation "Watch: blood through the left side of the heart" "Follow blood from the pulmonary veins to the aorta."
```

To see the agent save a skill from one animation and call it in the next (`backend/app/skills.py`), build two related animations with `--arm skills`. Each prints the skills on file before and after, what it reused and what it added; the second should reuse what the first saved. Each costs about as much as any other animation.

```bash
cd backend
python -m scripts.try_animation --arm skills "Watch: blood through the left side of the heart" "Follow blood from the pulmonary veins to the aorta."
python -m scripts.try_animation --arm skills "Watch: blood through the right side of the heart" "Follow blood from the venae cavae to the lungs."
```

Then, free:

```bash
python -m scripts.skills            # the skills on file: inputs, what each does, how often used and failed
python -m scripts.skills log        # every animation: the library before, each hand-in, what failed, what was saved, what was reused
python -m scripts.skills summary    # one line per animation: on file, reused, added, hand-ins, tokens, cost
python -m scripts.skills show <name>
```

A skill that passes its checks is saved and offered to the next animation at once; nobody approves it. Nobody retires one either: a skill gets a strike when it throws in a student's browser, or throws in a trial and the agent finishes the animation without it, and at two strikes (`SKILL_RETIRE_AFTER` in `.env`; 0 for never) it is no longer offered. A throw the agent cures by calling the skill differently is counted as a failure but is no strike. `retire` and `remove` take one out by hand while developing, and `reset --yes` empties the library, keeping a copy. The skills and the log live in `data/skills/`, which is not committed. To play an animation built this way in the app, free, give `try_animation` an `--out` file and serve it in place of the sample: `python -m scripts.serve_session <file>`, then start any session. `ANIMATION_SKILLS=true` in `.env` turns the same thing on for sessions in the app; the backend's terminal then shows each line of the log as it happens, starting `skills |`.

To measure whether saved skills help, the animation evaluation has a `skills` arm beside `kit` and `raw` (`backend/evaluation/animations.py`). It trains a library on eight animations of its own, then builds the test topics from copies of it, and uses neither `data/skills/` nor `ANIMATION_SKILLS`. Without `--allow-spend` each of these only says what it would build and about what that costs:

```bash
python -m evaluation.animations --arms raw skills --pilot            # 2 training animations, then 1 topic twice in each arm
python -m evaluation.animations --arms kit raw skills --repeats 2    # 8 training animations, then 6 topics twice in each arm
python -m evaluation.animations --train-only                         # the training alone
python -m evaluation.animations --arms raw skills --library ../data/eval_runs/animations-<when>/library   # test a library trained before
python -m evaluation.animations --arms raw skills --library ../data/eval_runs/animations-<when>/library --grow   # the same, with the library growing through the test
```

Without `--grow` every test build has its own copy of the trained library, so the builds can be compared one with another. With it the library grows as it would in use: within a repeat each build begins with what the builds before it saved, each repeat begins again from the trained library, and every second repeat takes the topics last to first. `--start-empty` (in place of `--library`) leaves the training out, so the skills arm begins with no skills, as a tutor new to the job would: `python -m evaluation.animations --arms raw skills --repeats 2 --start-empty --grow`. The training run of 2026-12-07 is kept whole in `data/trained_libraries/2026-12-07/` (not committed), and `--library ../data/trained_libraries/2026-12-07/library` tests with it.

The run's folder holds `library/` (the trained skills and the log of the training; `python -m scripts.skills --dir <folder>/library log` reads it), `copies/` (the library and log of each test build) and a session for every finished animation, training ones included, which `scripts.serve_session` plays. Every run of this evaluation also writes `claude.jsonl`: each request to Claude and its reply, whole (instructions, conversation, tools, reasoning, tool calls, tokens used), one line each with the topic, arm and repeat it was for. It is a record to read, not a cache to answer from: a repeat answered from the first build's replies would not be a second build.

### The critic

The trial finds code that stops. It cannot find code that runs and shows the wrong thing: blood going the wrong way, the oxygen-poor colour on the left side, dots inside a chamber that was left solid. With `ANIMATION_CRITIC=true` in `.env`, an animation that passed every other check is read once more before it is accepted (`backend/app/critic.py`). The trial is run again and asked for a trace: what each step tinted, hid, labelled and framed, and where a sample of its dots was every tenth of a second. `backend/app/trace.py` writes that out as sentences beside each step's notes (which structure the dots were in, which way they crossed from one to the next, how many of them can be seen from where the camera stands). That record, and neither the code nor the conversation that wrote it, goes to Claude in a request of its own, which answers with a verdict: passed, or what is wrong, each with the line of the record that shows it. Anything it says without such a line is dropped by comparing text.

A wrong animation goes back to the agent with the critic's reasons, once (`CRITIC_SEND_BACKS`), and never on the last hand-in a part has. If it is still wrong it is shown as it is, as every animation was before there was a critic, and that is written down. With skills on, a new skill is saved only from an animation the critic passed, and a new skill the critic finds does the job of one already on file is not saved. Nobody is asked anything. A critic that cannot judge (no Node, Claude unreachable) lets the part through. The backend's terminal shows each reading on a line starting `critic |`, and `python -m scripts.skills log` shows them among the skills' events. `CRITIC_MODEL` makes the critic another model than the agent.

To see a record without spending anything, and to test the critic on animations an earlier evaluation built and on copies of them broken on purpose (`backend/evaluation/critic.py`):

```bash
python -m evaluation.critic ../data/eval_runs/animations-<when>                 # free: writes every record, breaks copies, says what reading them would cost
python -m evaluation.critic --cases ../data/eval_runs/critic-<when> --allow-spend   # the critic reads them: about 7 cents each
python -m evaluation.critic --cases ../data/eval_runs/critic-<when> --model <id> --allow-spend   # the same records, read by another model
```

The run's folder holds `records/` (each record as the critic is given it), `broken/` (each broken copy as a session `scripts.serve_session` plays), `readings-<model>.jsonl`, `claude.jsonl` and `report.md`. What the critic cannot do is see: it reads measurements, so it cannot say whether an animation is clear or good to look at, and where two structures lie against each other the record may put a dot in the wrong one.

The tests never call Claude: they replay scripted replies (`backend/tests/test_agent.py`, `backend/tests/test_skills.py`, `backend/tests/test_critic.py`), and they never read or write `data/skills/`.

When the agent writes an animation, the backend tries its code out before the student gets it, by running `node frontend/scripts/try-animation.mjs`. So the backend's machine needs Node and `npm install` in `frontend/`, even if someone else runs the frontend. Without them the backend still works: it logs a warning, skips the trial, and the tests in `backend/tests/test_trial.py` are skipped.

## Running

Two terminals.

Backend on http://localhost:8000 (from `backend/`, with the venv active):

```bash
python -m uvicorn app.main:app --reload --port 8000
```

Frontend on http://localhost:5173 (from `frontend/`):

```bash
npm run dev
```

The page shows the 3D heart, which you can rotate, zoom and click, and a green dot with "Backend: connected" in the top bar when both servers are up. In dev builds the scene controller is available in the browser console as `window.lumen` and the selection as `window.lumenSelection`. For example, `lumen.setVisibility({ layers: ['chambers'] }, false)` hides the chambers so the valves can be clicked.

## Tests and checks

```bash
cd backend && python -m pytest          # venv active
cd frontend && npm test
cd frontend && npm run typecheck
cd frontend && npm run build
```

Frontend behavior is checked manually with `docs/test_checklist.md`.

## Configuration

All settings live in the repo-root `.env` (see `.env.example`). The backend reads it through `backend/app/config.py`; Vite reads the same file (`envDir: '..'`) but only exposes `VITE_*` variables to the browser, so API keys never reach frontend code.

## Claude Code preview (optional)

`.claude/launch.json` is gitignored because the venv path differs per OS. To start both servers from the Claude desktop app, create it locally with a `backend` entry whose `runtimeExecutable` is `backend/.venv/bin/python` (macOS) or `backend/.venv/Scripts/python.exe` (Windows), `runtimeArgs` `["-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--port", "8000"]`, and a `frontend` entry running `npm --prefix frontend run dev` on port 5173.
