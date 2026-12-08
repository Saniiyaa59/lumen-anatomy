"""Check every session in a run and write a report: reliability, rules, and what went wrong where.

Free: it only reads the files evaluation/run.py wrote. Run from backend/:

    python -m evaluation.report                              # the latest run in data/eval_runs
    python -m evaluation.report data/eval_runs/2026-12-06_101500

Writes report.md into the run's folder and prints it.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import mean, median
from typing import Any

from app.region import get_region
from app.trial import run_trial, unshown_steps
from evaluation.checks import RULES, Retrial, check_session
from evaluation.run import MODES, RUNS_DIR, load_topics


def node_retrial() -> Retrial:
    """Runs a saved animation through app/trial.py, the same Node trial the backend gives it before the student sees it,
    and compares what each step shows with what its notes name."""
    region = get_region()

    def retrial(part: dict[str, Any]) -> dict[str, Any] | None:
        # An animation built with skills carries the code of those it calls (app/skills.py), and cannot run without it.
        result = run_trial(part["code"], [step["seconds"] for step in part["steps"]], region, part.get("skills") or ())
        if result is None:
            return None
        notes = [[statement["text"] for statement in step["statements"]] for step in part["steps"]]
        unshown = [{**step, "named": [region.name_of(i) for i in step["named"]], "shown": [region.name_of(i) for i in step["shown"]]} for step in unshown_steps(notes, result.steps, region)]
        return {"problems": result.problems, "unshown": unshown}

    return retrial


def load_run(folder: Path, retrial: Retrial | None = None) -> list[dict[str, Any]]:
    """The check of every session in a run folder, in the order they ran. Animations are run again with `retrial` if given."""
    topics = {topic["id"]: topic for topic in load_topics()}
    results = []
    for line in (folder / "runs.jsonl").read_text().splitlines():
        entry = json.loads(line)
        record = json.loads((folder / entry["file"]).read_text())
        result = check_session(record, topics.get(record["job"]["topic"]), retrial)
        result["file"] = entry["file"]
        results.append(result)
    return results


def _middle(values: list[float | None]) -> str:
    known = [value for value in values if value is not None]
    return f"{median(known):.0f} s" if known else "–"


def _dollars(value: float | None) -> str:
    return "–" if value is None else f"${value:.2f}"


def _share(passed: int, out_of: int) -> str:
    return "–" if not out_of else f"{passed}/{out_of} ({100 * passed / out_of:.0f}%)"


def write_report(folder: Path, results: list[dict[str, Any]]) -> str:
    sources = {result["source"] for result in results} - {None}
    lines = [f"# Evaluation report: {folder.name}", ""]
    lines.append(f"{len(results)} sessions; tutor: {', '.join(sorted(sources)) or 'unknown'}.")
    if "sample" in sources:
        lines += ["", "> **The tutor was the hand-written sample**, the same session whatever was asked, so the rules about the tutor's choices "
                  "(plan size, modes, asking first) say nothing about the real tutor. This run only checks the machinery."]

    # A. Reliability
    costs = [result["numbers"]["cost"] for result in results if result["numbers"]["cost"] is not None]
    calls = [result["numbers"]["claude_calls"] for result in results if result["numbers"]["claude_calls"]]
    lines += ["", "## A. Reliability", "", "| | |", "|---|---|"]
    lines.append(f"| Finished | {_share(sum(r['rules']['finished'] for r in results), len(results))} |")
    lines.append(f"| Parts given up on | {sum(r['numbers']['dropped'] for r in results)} |")
    lines.append(f"| Work sent back to the agent to fix | {sum(r['numbers']['sent_back'] for r in results)} times |")
    lines.append(f"| Claude calls per session | {mean(calls):.1f} |" if calls else "| Claude calls per session | – |")
    lines.append(f"| Median wait for the plan | {_middle([r['numbers']['to_plan'] for r in results])} |")
    lines.append(f"| Median wait for the first part | {_middle([r['numbers']['to_first_part'] for r in results])} |")
    lines.append(f"| Median longest wait between parts | {_middle([r['numbers']['longest_wait'] for r in results])} |")
    lines.append(f"| Cost per session (mean) | {_dollars(mean(costs)) if costs else '–'} |")
    lines.append(f"| Cost of the run | {_dollars(sum(costs)) if costs else '–'} |")

    # B. Rules
    lines += ["", "## B. Rules", "", "| Rule | Passed | Meaning |", "|---|---|---|"]
    for rule, meaning in RULES.items():
        applied = [result["rules"][rule] for result in results if result["rules"][rule] is not None]
        lines.append(f"| `{rule}` | {_share(sum(applied), len(applied))} | {meaning} |")

    # By mode
    lines += ["", "## By mode", "", "| Mode | Sessions | Parts (mean) | Share that are questions | Extra parts |", "|---|---|---|---|---|"]
    for mode in MODES:
        chosen = [result for result in results if result["job"]["mode"] == mode]
        if not chosen:
            continue
        shares = [r["numbers"]["question_share"] for r in chosen if r["numbers"]["question_share"] is not None]
        lines.append(
            f"| {mode} | {len(chosen)} | {mean(r['numbers']['parts'] for r in chosen):.1f} | "
            f"{f'{100 * mean(shares):.0f}%' if shares else '–'} | {sum(r['numbers']['extras'] for r in chosen)} |"
        )

    # After a wrong answer
    missed = sum(r["numbers"]["missed"] for r in results)
    followed = sum(r["numbers"]["missed_then_extra"] for r in results)
    lines += ["", "## After a wrong answer", ""]
    lines.append(f"Parts answered wrong at least once: {missed}. Followed by an extra part: {_share(followed, missed)}. "
                 "The tutor may choose to carry on, so this is a rate to watch, not a rule.")

    # Where the right answer is
    positions = Counter(position for r in results for position in r["numbers"]["right_positions"])
    total = sum(positions.values())
    lines += ["", "## Where the right answer is in multiple-choice questions", ""]
    if total:
        letters = "ABCDE"
        lines += ["| " + " | ".join(letters[i] for i in range(max(positions) + 1)) + " |", "|" + "---|" * (max(positions) + 1)]
        lines.append("| " + " | ".join(_share(positions[i], total) for i in range(max(positions) + 1)) + " |")
        lines.append("")
        lines.append(f"{total} questions. With the options shuffled, each place should get about its fair share (a third each with three options).")
    else:
        lines.append("No multiple-choice questions in this run.")

    lines += animation_section(results)
    lines += unverified_section(folder, results)
    lines += quality_section(folder)

    # Problems
    lines += ["", "## Problems, session by session", ""]
    with_problems = [result for result in results if result["problems"]]
    if not with_problems:
        lines.append("None.")
    for result in with_problems:
        lines.append(f"- **{result['file']}**")
        lines += [f"  - {problem}" for problem in result["problems"]]
    return "\n".join(lines) + "\n"


def animation_section(results: list[dict[str, Any]]) -> list[str]:
    """Code animations: how often the tutor made one, what building it took, and whether the code runs."""
    numbers = [result["numbers"] for result in results]
    made = sum(n["animations"] for n in numbers)
    lines = ["", "## Code animations", ""]
    if not made and not sum(n["animations_planned"] for n in numbers):
        return lines + ["None planned in this run."]
    seconds = [value for n in numbers for value in n["animation_seconds"]]
    steps = [value for n in numbers for value in n["animation_steps"]]
    tried = sum(n["animations_tried"] for n in numbers)
    running = sum(n["animations_tried"] for result, n in zip(results, numbers) if result["rules"]["animations_run"])
    lines += ["| | |", "|---|---|"]
    lines.append(f"| Sessions with one | {_share(sum(n['animations'] > 0 for n in numbers), len(results))} |")
    lines.append(f"| Planned / given to the student / given up on | {sum(n['animations_planned'] for n in numbers)} / {made} / {sum(n['animations_dropped'] for n in numbers)} |")
    lines.append(f"| Steps (median) | {median(steps):.0f} |" if steps else "| Steps (median) | – |")
    lines.append(f"| Time to build one (median, Claude plus checks) | {median(seconds):.0f} s |" if seconds else "| Time to build one | – |")
    lines.append(f"| Hand-ins sent back because the code failed its trial | {sum(n['animation_code_sent_back'] for n in numbers)} (of {sum(n['animation_sent_back'] for n in numbers)} sent back for any reason) |")
    lines.append(f"| Rewritten after stopping in the browser | {sum(n['animations_repaired'] for n in numbers)} |")
    lines.append(f"| Run again here in Node, without an error | {_share(running, tried) if tried else 'not tried (Node or frontend packages missing)'} |")
    step_count = sum(n["animation_step_count"] for n in numbers)
    unshown = [(result, step) for result in results for step in result["unshown"]]
    if tried:
        lines.append(f"| Steps whose notes name structures the step doesn't show | {_share(len(unshown), step_count)} |")
    lines += ["", "The runner has no browser, so a fault only the real viewer shows is not seen here. "
              "A step counts as showing a structure if it tints, labels, frames or notes it in a way not every step does; "
              "dots are not matched to structures, and other names for a structure than the atlas's may be missed. Logged only: the backend doesn't send these back."]
    if unshown:
        lines += ["", "Steps flagged:", ""]
        for result, step in unshown:
            lines.append(f"- **{step['title']}**, step {step['step']} \"{step['step_title']}\" ({result['file']}): the notes name {', '.join(step['named'])}; "
                         f"the step shows {', '.join(step['shown']) or 'nothing of its own'}" + (" (it draws dots, which may follow them)" if step["dots"] else "") + ".")
    return lines


def unverified_section(folder: Path, results: list[dict[str, Any]]) -> list[str]:
    """Statements the tutor said from its own knowledge, marked "Unverified" for the student: how much of the session they are."""
    lines = ["", "## Unverified statements (the tutor's own knowledge)", ""]
    said = sum(result["numbers"]["statements"] for result in results)
    if not said:
        return lines + ["No statements in this run."]
    lines += ["| Mode | Statements | Unverified | In questions' feedback |", "|---|---|---|---|"]
    for mode in ("all", *MODES):
        chosen = [result["numbers"] for result in results if mode == "all" or result["job"]["mode"] == mode]
        if not chosen:
            continue
        total, unverified = sum(n["statements"] for n in chosen), sum(n["unverified"] for n in chosen)
        asked, asked_unverified = sum(n["question_statements"] for n in chosen), sum(n["unverified_in_questions"] for n in chosen)
        lines.append(f"| {mode} | {total} | {_share(unverified, total)} | {_share(asked_unverified, asked)} |")
    lines += ["", "Nothing checks these against a text. The judge grades the ones in questions' feedback (`supported`, below); "
              "evaluation/facts.py fact-checks the ones in teaching parts."]
    checked_file = folder / "facts.jsonl"
    if not checked_file.exists():
        return lines + ["", "Teaching parts not fact-checked yet: `python -m evaluation.facts <run folder> --allow-spend`."]
    checked = [json.loads(line) for line in checked_file.read_text().splitlines()]
    verdicts = [(line, verdict) for line in checked for verdict in line["verdicts"]]
    counts = Counter(verdict["verdict"] for _, verdict in verdicts)
    lines += ["", f"Fact-checked by {', '.join(sorted({line['model'] or 'unknown' for line in checked}))}: {len(verdicts)} statements in {len(checked)} teaching parts, "
              f"for ${sum(line['cost'] for line in checked):.2f}.", "", "| Correct | Doubtful | Wrong |", "|---|---|---|"]
    lines.append("| " + " | ".join(_share(counts[name], len(verdicts)) for name in ("correct", "doubtful", "wrong")) + " |")
    flagged = [(line, verdict) for line, verdict in verdicts if verdict["verdict"] != "correct"]
    if flagged:
        lines += ["", "Flagged:", ""]
        lines += [f"- **{verdict['verdict']}**, in {line['title']} ({line['kind']}, {line['topic']}): {verdict['text']}  \n  {verdict['reason']}" for line, verdict in flagged]
    return lines


def quality_section(folder: Path) -> list[str]:
    """Part C, from the judge's grades in grades.jsonl (evaluation/grade.py). Says how to make them if there are none."""
    from evaluation.grade import CHECKS, DEPTHS  # here, not at the top: grade.py imports this module

    graded_file = folder / "grades.jsonl"
    lines = ["", "## C. Quality, as graded by the judge", ""]
    if not graded_file.exists():
        return lines + ["Not graded yet: `python -m evaluation.grade <run folder> --allow-spend`."]
    grades = [json.loads(line) for line in graded_file.read_text().splitlines()]
    models = sorted({grade["model"] or "unknown" for grade in grades})
    lines.append(f"{len(grades)} items graded by {', '.join(models)}, for ${sum(grade['cost'] for grade in grades):.2f}.")
    modes = [mode for mode in MODES if any(grade["mode"] == mode for grade in grades)]
    lines += ["", "| Check | All | " + " | ".join(modes) + " | Meaning |", "|---|---|" + "---|" * len(modes) + "---|"]
    for check, meaning in CHECKS.items():
        cells = [_share(sum(g["grade"][check]["pass"] for g in chosen), len(chosen)) for chosen in [grades, *([g for g in grades if g["mode"] == mode] for mode in modes)]]
        lines.append(f"| `{check}` | " + " | ".join(cells) + f" | {meaning} |")
    every = sum(all(g["grade"][check]["pass"] for check in CHECKS) for g in grades)
    lines += ["", f"Items passing every check: {_share(every, len(grades))}."]

    lines += ["", "Depth of reasoning:", "", "| Mode | " + " | ".join(DEPTHS) + " |", "|---|" + "---|" * len(DEPTHS)]
    for mode in modes:
        chosen = [g for g in grades if g["mode"] == mode]
        lines.append(f"| {mode} | " + " | ".join(_share(sum(g["grade"]["depth"] == depth for g in chosen), len(chosen)) for depth in DEPTHS) + " |")

    failing = [g for g in grades if not all(g["grade"][check]["pass"] for check in CHECKS)]
    if failing:
        lines += ["", "Items with a failed check:", ""]
        for g in failing:
            lines.append(f"- **{g['title']}** ({g['kind']}, {g['topic']}, {g['mode']})")
            lines += [f"  - `{check}`: {g['grade'][check]['reason']}" for check in CHECKS if not g["grade"][check]["pass"]]
    return lines


def latest_run() -> Path:
    runs = sorted(folder for folder in RUNS_DIR.glob("*") if (folder / "runs.jsonl").exists())
    if not runs:
        raise SystemExit(f"No runs in {RUNS_DIR}. Make one with python -m evaluation.run.")
    return runs[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check every session in a run and write report.md.")
    parser.add_argument("folder", nargs="?", type=Path, help="a run folder; the latest in data/eval_runs if left out")
    parser.add_argument("--no-node", action="store_true", help="don't run the animations again in Node")
    args = parser.parse_args(argv)
    folder = args.folder or latest_run()
    report = write_report(folder, load_run(folder, None if args.no_node else node_retrial()))
    (folder / "report.md").write_text(report)
    print(report)
    print(f"Written to {folder / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
