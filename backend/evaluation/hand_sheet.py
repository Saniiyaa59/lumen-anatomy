"""A sheet for grading a run's items by hand, so the judges can be checked against a person.

Free; it only reads the run. Run from backend/:

    python -m evaluation.hand_sheet data/eval_runs/pilot-2026-12-06

Writes two files into the run's folder:
- hand-sheet.md: every question and click case, written out exactly as the judge reads
  it (what the student sees, every feedback line and what it cites), then the full text
  of each cited article, and the checks. The judges' verdicts are not on it.
- hand-grades.csv: one row per item, to fill in with pass or fail for each check, a
  depth, and a note for anything that fails. A file already there is never overwritten.

Then compare with a judge:

    python -m evaluation.agree data/eval_runs/pilot-2026-12-06/hand-grades.csv data/eval_runs/pilot-2026-12-06/grades.jsonl
"""

import csv
import sys
from pathlib import Path
from typing import Any

from app.articles import get_articles
from app.region import get_region
from evaluation.grade import CHECKS, DEPTHS, cited_articles, describe, items_in_run
from evaluation.report import latest_run

SHEET = "hand-sheet.md"
GRADES = "hand-grades.csv"
COLUMNS = ["number", "title", *CHECKS, "depth", "notes", "file", "part_id"]
PASS = {"pass", "p", "yes", "y", "1", "true"}
FAIL = {"fail", "f", "no", "n", "0", "false"}


def sheet(items: list[dict[str, Any]]) -> str:
    region, articles = get_region(), get_articles()
    lines = [
        "# Grading by hand",
        "",
        f"{len(items)} items. For each one, fill in its row in `{GRADES}`: `pass` or `fail` for each check, a depth, and in `notes` a few words on anything that fails.",
        "Grade what is written, as an anatomy examiner would. Leave a cell empty if you can't decide; that item is then left out of the comparison for that check.",
        "",
        "## The checks",
        "",
        *(f"- **{check}**: {meaning}." for check, meaning in CHECKS.items()),
        "",
        "Notes on the checks, the same ones the judges are given:",
        "- *feedback_accurate*: a wrong option rejected for a false reason fails, even though the option is wrong.",
        "- *supported*: a number or specific claim must be in the article the statement cites; one that is only in another article, or nowhere, fails. A statement \"measured on the 3D model\" can't be checked against an article: pass it if it is plausible.",
        "- *no_giveaway*: a giveaway is a shortcut: the title naming the answer, the answer itself highlighted, the right option worded differently from the rest (longer, or with an abbreviation added), or an option ruled in or out by wording alone. The clinical clues the student is meant to reason from are not giveaways.",
        "",
        f"**Depth**: {', '.join(f'`{depth}`' for depth in DEPTHS)}: a fact remembered; one inference from a fact; two linked inferences (such as finding the lesion and then what else it affects).",
        "",
    ]
    for number, item in enumerate(items, start=1):
        job = item["job"]
        lines += ["---", "", f"## {number}. {item['part']['title']}", "", f"*{job['mode']} session on \"{job['topic']}\", {item['part']['kind'].replace('_', ' ')}*", "", "```text", describe(item, region), "```", ""]
        for name in cited_articles(item["part"]):
            article = articles.get(name)
            text = article.text if article else "(Not found in the atlas.)"
            lines += [f"<details><summary>Atlas article: {name}</summary>", "", text, "", "</details>", ""]
    return "\n".join(lines)


def write(folder: Path) -> list[Path]:
    """Writes the sheet (always) and the grades file (only if there isn't one), and returns what was written."""
    items = items_in_run(folder)
    written = [folder / SHEET]
    (folder / SHEET).write_text(sheet(items))
    grades = folder / GRADES
    if not grades.exists():
        with grades.open("w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=COLUMNS)
            writer.writeheader()
            for number, item in enumerate(items, start=1):
                writer.writerow({"number": number, "title": item["part"]["title"], "file": item["file"], "part_id": item["part"]["id"]})
        written.append(grades)
    return written


def _verdict(cell: str) -> bool | None:
    cell = (cell or "").strip().lower()
    return True if cell in PASS else False if cell in FAIL else None


def load_hand_grades(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """The filled-in CSV, in the same shape as a judge's grades.jsonl lines. A check left empty (or not
    pass or fail) is left out of that item's grade, and agree.py skips it for that check only."""
    grades = {}
    with path.open(newline="") as rows:
        for row in csv.DictReader(rows):
            grade: dict[str, Any] = {}
            for check in CHECKS:
                verdict = _verdict(row.get(check, ""))
                if verdict is not None:
                    grade[check] = {"pass": verdict, "reason": (row.get("notes") or "").strip() or "(no note)"}
            depth = (row.get("depth") or "").strip().lower().replace("-", "_").replace(" ", "_")
            grade["depth"] = depth if depth in DEPTHS else None
            grades[(row["file"], row["part_id"])] = {"file": row["file"], "part_id": row["part_id"], "title": row["title"], "grade": grade}
    return grades


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    folder = Path(args[0]) if args else latest_run()
    written = write(folder)
    for path in written:
        print(f"Wrote {path}")
    if folder / GRADES not in written:
        print(f"Kept {folder / GRADES}, which is already there: delete it first for a blank one.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
