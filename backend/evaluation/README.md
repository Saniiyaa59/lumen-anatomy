# Evaluation

Measures how well the tutor does, so the same numbers can be taken again after any change.

| Step | What | Cost | Status |
|---|---|---|---|
| 1 | Test topics, a simulated student, and a runner that saves each session | free | done |
| 2 | Reliability and rule checks on saved sessions, and a report | free | done |
| 3 | A small paid pilot, then the baseline run | API credit | pilot done ($2.81) |
| 4 | A Gemini grader for quality, checked with planted errors; a fact-check of unverified statements | Google credit | grader built; pilot graded; fact-check built |
| 5 | Exam realism: Lumen's exam questions rated blind beside real exam questions | API credit | later |

## Files

- `topics.json`: what the tutor is asked for. Each topic has a `request`, the `reply` the student gives if the tutor asks a question first, and what it `tests`. `expect_question` marks a request too vague to plan; `expect_animation` marks a topic about movement (`blood-flow`), where a code animation is wanted.
- `student.py`: the simulated student. One answerer per kind of part (`ANSWERERS`); kinds without one are read and passed. Profiles: `right` answers everything right first time; `slips` gets every other question or case wrong once, then right.
- `checks.py`: checks one saved session. Numbers (parts, waits, Claude calls, cost at Opus 5.5 prices in `PRICES`) and rules (`RULES`), each passed, broken or not applying, with a line in `problems` for each broken one. It also covers:
  - **Code animations:** how many were planned, given and given up on; their steps; the time to build each; hand-ins sent back because the code failed its trial; repairs. Three rules: at most one animation and never as an extra part; one for a movement topic; and each one still runs when its saved code is tried again in Node, with the same trial the backend uses (`app/trial.py`). Also counted, not a rule: steps whose notes name structures the step doesn't show (`app.trial.unshown_steps`, which the backend logs at hand-in), each listed in the report.
  - **Unverified statements:** every statement the tutor gave from its own knowledge (source type `tutor`, shown to the student as "Unverified"), counted overall and in questions' feedback.
- `report.py`: checks every session in a run and writes `report.md` into the run's folder, with sections on code animations and unverified statements. It runs each animation again in Node (about a second each; `--no-node` skips this, and so does a machine without Node or `frontend/node_modules`).
- `facts.py`: fact-checks the unverified statements in teaching parts (demonstrations, pulses, sliders, scenes and animation steps) with the same Gemini model, one request per part: correct, doubtful or wrong, with a reason. Writes `facts.jsonl`, which `report.py` adds. `--plant` adds one known false statement (`FALSE_FACTS`) to a copy of each part instead, writes `facts-planted.jsonl`, and counts how many the checker catches. The unverified statements in questions are graded by `grade.py` under `supported`.
- `grade.py`: grades every question and click case in a run with Google's Gemini 4 Argon as the judge (`JUDGE_MODEL`), against `CHECKS`, plus a depth label. The judge is from another company than the Claude that writes the items. It sees the item as the student does, in words, with the full text of each article it cites; never the tutor's instructions. A statement from the tutor's own knowledge is marked as such, and passes `supported` only if a standard textbook agrees with it (checklist v3). When Google answers 429 (too busy), it waits and asks again (`BUSY_WAITS`). It signs in with Google's Application Default Credentials, so no key is needed. Writes `grades.jsonl`; `report.py` adds part C from it. `--model` and `--file` grade with another Gemini model into another file, for comparison.
- `plant.py`: checks the judge without needing anatomy knowledge. It plants one known defect in copies of a run's items (`DEFECTS`: the right answer marked wrong, feedback swapped, a number changed, an unrelated article cited, the answer in the title, an abbreviation on the right option only, a vague question, an absurd wrong option, a false fact marked as the tutor's own), grades the copies, and counts how many the judge catches, of all and of those whose original it passed on that check. Writes `planted-<model>.jsonl`.
- `hand_sheet.py`: writes `hand-sheet.md` (every item as the judge reads it, with its cited articles and the checks, without any verdicts) and a blank `hand-grades.csv` to fill in. Free. `agree.py` reads the filled-in CSV like a judge's grades.
- `agree.py`: compares two grade files for the same items (two judges, two runs, or a judge and a person): verdicts in common per check, Cohen's kappa, and every disagreement with both reasons. Free.
- `animations.py`: compares the two animation guides, the one that teaches `kit` (the tested helpers in `frontend/src/session/kit.ts`) and the one with `lumen` alone. Each build is one code animation made without planning, as `scripts/try_animation.py` makes it, for each topic in `animation_topics.json`, each arm and each repeat, interleaved. Both arms run on the same code; only the guide differs, chosen per build (the `animation_kit` setting chooses it for the app). Records per build whether it was finished, hand-ins, those the trial sent back, tokens, cost, time, code length, steps, how many `kit` calls the code makes, and the trial run again (free, in Node). Writes `builds.jsonl`, a playable session for each animation, `report.md`, and `claude.jsonl` (every request to Claude and its reply, whole, with the build it was for). Spends API credit (about $0.55 a build); `--pilot` is 4 builds. A third arm, `skills`, is built only when named (`--arms raw skills`): there the agent has no `kit` but the skills it saved from earlier animations (`app/skills.py`). It first builds the `training` topics of `animation_topics.json` in order, from no skills, into `library/` in the run's folder (about $1 each), then builds the test topics, each from a copy of that library of its own (`copies/`), so no test build sees what another saved. `--library` tests with a library trained in an earlier run; `--train-only` trains and stops. The report then has a section on the training, the library and what each test build called, added and had thrown.
- `critic.py`: tests the animation critic (`app/critic.py`) on animations an earlier `animations.py` run built, and on copies of them broken on purpose (no dots, the two colours of blood swapped, blood run backward, nothing see-through, dots too small, tints and labels on the other side of the heart, the steps' notes out of order). Writing each one's record and checking that a break shows in it is free (Node only). Having the critic read them spends API credit (about 7 cents a reading) and asks for `--allow-spend`. Reports how many built animations passed (each failure listed to be read, since nobody has marked them right or wrong), how many broken copies failed, by kind, and what a reading cost. `--model` reads the same records with another model.
- `run.py`: runs every combination of topic, mode, length and student profile against a running backend, over HTTP like the browser.

## Running

Start a backend, then from `backend/`:

```bash
python -m evaluation.run --base http://localhost:8001 --topics blood-supply vague --modes teach quiz --student right slips
```

With `SESSION_SOURCE=sample` this is free and every session is the same sample, which checks the machinery. With `SESSION_SOURCE=agent` each session spends a full session's API credit.

Then, free, for the latest run (or name a folder):

```bash
python -m evaluation.report
```

To compare the animation guides (spends API credit; without `--allow-spend` it only says how much):

```bash
python -m evaluation.animations --pilot --allow-spend
python -m evaluation.animations --repeats 3 --allow-spend
python -m evaluation.animations --arms kit raw skills --repeats 2 --allow-spend   # with the skills arm: 8 training builds first
python -m evaluation.animations --report data/eval_runs/animations-<when>
```

To test the critic on what such a run built (the first line is free; the second spends):

```bash
python -m evaluation.critic data/eval_runs/animations-<when>
python -m evaluation.critic --cases data/eval_runs/critic-<when> --allow-spend
```

To grade a run's questions (a few cents each), then report again:

```bash
python -m evaluation.grade data/eval_runs/<run> --allow-spend
python -m evaluation.agree data/eval_runs/<run>/grades.jsonl data/eval_runs/<run>/<other grades>.jsonl
python -m evaluation.plant data/eval_runs/<run> --allow-spend
python -m evaluation.facts data/eval_runs/<run> --allow-spend
python -m evaluation.facts data/eval_runs/<run> --plant --allow-spend
python -m evaluation.report data/eval_runs/<run>
```

Each run writes `data/eval_runs/<when>/` (not committed): one JSON file per session, with every reply, the answers sent, the summary and the backend's own record of Claude calls and timings; and `runs.jsonl`, one line per session.
