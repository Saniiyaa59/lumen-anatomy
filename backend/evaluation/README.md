# Evaluation

Measures how well the tutor does, so the same numbers can be taken again after any change.

| Step | What | Cost | Status |
|---|---|---|---|
| 1 | Test topics, a simulated student, and a runner that saves each session | free | done |
| 2 | Reliability and rule checks on saved sessions, and a report | free | done |
| 3 | A small paid pilot, then the baseline run | API credit | pilot done ($2.81) |
| 4 | A Gemini grader for quality, checked with planted errors | Google credit | grader built; pilot graded |
| 5 | Exam realism: Lumen's exam questions rated blind beside real exam questions | API credit | later |

## Files

- `topics.json`: what the tutor is asked for. Each topic has a `request`, the `reply` the student gives if the tutor asks a question first, and what it `tests`.
- `student.py`: the simulated student. One answerer per kind of part (`ANSWERERS`); kinds without one are read and passed. Profiles: `right` answers everything right first time; `slips` gets every other question or case wrong once, then right.
- `checks.py`: checks one saved session. Numbers (parts, waits, Claude calls, cost at Opus 5.5 prices in `PRICES`) and rules (`RULES`), each passed, broken or not applying, with a line in `problems` for each broken one.
- `report.py`: checks every session in a run and writes `report.md` into the run's folder.
- `grade.py`: grades every question and click case in a run with Google's Gemini 4 Argon as the judge (`JUDGE_MODEL`), against `CHECKS`, plus a depth label. The judge is from another company than the Claude that writes the items. It sees the item as the student does, in words, with the full text of each article it cites; never the tutor's instructions. It signs in with Google's Application Default Credentials, so no key is needed. Writes `grades.jsonl`; `report.py` adds part C from it. `--model` and `--file` grade with another Gemini model into another file, for comparison.
- `plant.py`: checks the judge without needing anatomy knowledge. It plants one known defect in copies of a run's items (`DEFECTS`: the right answer marked wrong, feedback swapped, a number changed, an unrelated article cited, the answer in the title, an abbreviation on the right option only, a vague question, an absurd wrong option), grades the copies, and counts how many the judge catches, of all and of those whose original it passed on that check. Writes `planted-<model>.jsonl`.
- `hand_sheet.py`: writes `hand-sheet.md` (every item as the judge reads it, with its cited articles and the checks, without any verdicts) and a blank `hand-grades.csv` to fill in. Free. `agree.py` reads the filled-in CSV like a judge's grades.
- `agree.py`: compares two grade files for the same items (two judges, two runs, or a judge and a person): verdicts in common per check, Cohen's kappa, and every disagreement with both reasons. Free.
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

To grade a run's questions (a few cents each), then report again:

```bash
python -m evaluation.grade data/eval_runs/<run> --allow-spend
python -m evaluation.agree data/eval_runs/<run>/grades.jsonl data/eval_runs/<run>/<other grades>.jsonl
python -m evaluation.plant data/eval_runs/<run> --allow-spend
python -m evaluation.report data/eval_runs/<run>
```

Each run writes `data/eval_runs/<when>/` (not committed): one JSON file per session, with every reply, the answers sent, the summary and the backend's own record of Claude calls and timings; and `runs.jsonl`, one line per session.
