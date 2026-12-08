"""How good is the critic? Animations that were built, and copies of them broken on purpose.

The critic (app/critic.py) reads a written record of what an animation's code did and says
whether that is what its notes say. Two things can go wrong with it: it can fail an
animation that is fine, and it can pass one that is wrong. This measures both, on
animations an earlier run built (evaluation/animations.py), so nothing is built here.

  - The animations as they were built. Nobody has marked them right or wrong, so a
    failure here is a question, not a count of mistakes: the report lists what the critic
    said about each, for a person to read against the animation.
  - Copies broken on purpose, in ways a student would be misled by: no blood drawn, the
    two colours of blood swapped, every vessel's blood run backward, nothing made
    see-through, dots too small to see, the labels and tints put on the other side of the
    heart, the steps' notes in the wrong order (MUTATIONS). A copy counts only if it still
    runs and the break shows in its record (`took`): one that changed nothing the record
    holds says nothing about the critic. How many breaks show in the record at all is the
    first number, and is free. A break may also fail to show because it changed nothing:
    an animation that orders a vessel's points itself is not run backward by turning its
    centre line round.

Writing the records is free: it runs each animation's trial in Node. Having the critic read
them CALLS CLAUDE AND SPENDS MONEY (about 7 cents a reading), so that asks for --allow-spend.

Run from backend/ with the venv active:

    python -m evaluation.critic data/eval_runs/animations-<when>                 # free: the records, and what reading them would cost
    python -m evaluation.critic data/eval_runs/animations-<when> --allow-spend   # the critic reads them
    python -m evaluation.critic --cases data/eval_runs/critic-<when> --model <id> --allow-spend   # the same records, read by another model
    python -m evaluation.critic --report data/eval_runs/critic-<when>            # free: the report again

Each run writes data/eval_runs/critic-<when>/: `meta.json`, `cases.json` (every animation
and every broken copy, and whether its break took), `records/` (each one's record, as the
critic is given it), `broken/` (each broken copy as a session of one part, which the app
can play), `readings-<model>.jsonl` (one line per reading, written as it comes),
`claude.jsonl` (every request and reply, whole) and `report.md`.
"""

import argparse
import json
import re
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.critic import Critic
from app.llm import DEFAULT_MODEL
from app.region import Region
from app.session_schemas import CodeAnimation
from app.trace import write_trace
from app.trial import TrialResult, run_trial
from evaluation.animations import Recorded, commit
from evaluation.run import RUNS_DIR

# Dollars per million tokens in and out, for the models whose price is known here (December 2026).
PRICES = {"claude-opus-5-5": (4.00, 20.00)}
# Measured on 2026-12-08, 53 readings: a record is about 2.8 characters a token, and a reading's reply 1,700 tokens with its reasoning.
ESTIMATE_OUTPUT_TOKENS = 1800
SYSTEM_TOKENS = 1800  # the critic's instructions and its tool, sent with every reading
CHARS_A_TOKEN = 2.8
BROKEN_PER_KIND = 3

_OTHER_SIDE = {
    "right_atrium": "left_atrium", "right_ventricle": "left_ventricle", "superior_vena_cava": "ascending_aorta", "pulmonary_trunk": "aortic_arch",
    "anterior_interventricular_artery": "right_coronary_artery", "inferior_vena_cava_thoracic_part": "circumflex_artery_of_heart",
}  # fmt: skip
_OTHER_SIDE |= {there: here for here, there in _OTHER_SIDE.items()}
_CROSSING = re.compile(r"from ([^;(]+?) into ([^;(]+?) \(")


def _crossings(record: str) -> set[tuple[str, str]]:
    return set(_CROSSING.findall(record))


@dataclass(frozen=True)
class Mutation:
    """One way of breaking an animation: JavaScript put before its code, which changes what `lumen` does for it and for its skills."""

    what: str  # what a student would see
    before: str  # the JavaScript; empty for a break that is not in the code
    took: Callable[[str, str], bool]  # (the record as built, the record broken): whether the break shows


MUTATIONS: dict[str, Mutation] = {
    "no-dots": Mutation(
        "no blood is drawn: every dot is left out",
        "{ const dots = lumen.dots; lumen.dots = (count, options) => { const made = dots.call(lumen, count, options); return { count: made.count, place() {}, color() {}, hide() {} }; }; }",
        lambda built, broken: "They cross: " in built and "They cross: " not in broken and "    Along " not in broken,
    ),
    "swapped-blood": Mutation(
        "oxygen-rich blood is drawn in the colour of oxygen-poor blood, and the other way round",
        "{ const colors = lumen.colors; const rich = colors.oxygenRich; colors.oxygenRich = colors.oxygenPoor; colors.oxygenPoor = rich; }",
        lambda built, broken: built.count("oxygenRich") + built.count("oxygenPoor") > 12 and [line for line in built.splitlines() if "oxygen" in line] != [line for line in broken.splitlines() if "oxygen" in line],
    ),
    "backward": Mutation(
        "blood runs backward along every vessel",
        "{ const line = lumen.centerline, at = lumen.pointAt, pieces = lumen.pieces; "
        "const long = (id) => { const found = pieces.call(lumen, id.includes('.') ? id.slice(0, id.lastIndexOf('.')) : id); return (found.find((piece) => piece.id === id) || found[0]).length; }; "
        "lumen.centerline = (id) => line.call(lumen, id).slice().reverse(); lumen.pointAt = (id, metres) => at.call(lumen, id, long(id) - metres); }",
        lambda built, broken: any((there, here) in _crossings(broken) and (there, here) not in _crossings(built) for here, there in _crossings(built)),
    ),
    "all-solid": Mutation(
        "nothing is made see-through, so what happens inside the heart is hidden",
        "{ lumen.opacity = () => {}; }",
        lambda built, broken: "MOST OF THESE DOTS CANNOT BE SEEN" in broken and "MOST OF THESE DOTS CANNOT BE SEEN" not in built,
    ),
    "tiny-dots": Mutation(
        "the dots are too small to see",
        "{ const dots = lumen.dots; lumen.dots = (count, options) => { const made = dots.call(lumen, count, { ...options, size: 0.0002 }); "
        "return { count: made.count, place: (index, point) => made.place(index, point, 0.0002), color: (index, color) => made.color(index, color), hide: (index) => made.hide(index) }; }; }",
        lambda built, broken: "which is very small" in broken and "which is very small" not in built,
    ),
    "other-side": Mutation(
        "tints, labels, captions and the camera go to the matching structure on the other side of the heart",
        "{ const other = " + json.dumps(_OTHER_SIDE) + "; "
        "const swap = (ids) => (typeof ids === 'string' ? other[ids] || ids : Array.isArray(ids) ? ids.map((id) => other[id] || id) : ids); "
        "for (const name of ['tint', 'label', 'camera']) { const real = lumen[name]; lumen[name] = (ids, ...rest) => real.call(lumen, swap(ids), ...rest); } "
        "const note = lumen.note; lumen.note = (text, where) => note.call(lumen, text, swap(where)); }",
        lambda built, broken: [line for line in built.splitlines() if line.startswith(("  Tinted", "  Labelled", "  Camera", "  Captions"))]
        != [line for line in broken.splitlines() if line.startswith(("  Tinted", "  Labelled", "  Camera", "  Captions"))],
    ),
    "notes-out-of-order": Mutation(
        "each step is shown beside the notes of another: the last step's notes with the first step, and so on",
        "",
        lambda built, broken: built != broken,
    ),
}  # fmt: skip


def break_it(part: CodeAnimation, kind: str) -> CodeAnimation:
    """A copy of an animation broken in one way. Its notes still say what the animation as built showed."""
    if kind == "notes-out-of-order":
        steps = [step.model_copy(update={"title": other.title, "statements": other.statements}) for step, other in zip(part.steps, part.steps[::-1])]
        return part.model_copy(update={"steps": steps})
    return part.model_copy(update={"code": f"{MUTATIONS[kind].before}\n{part.code}"})


def _parts(thing: Any):
    if isinstance(thing, dict):
        if thing.get("kind") == "code_animation" and "code" in thing:
            yield thing
        for value in thing.values():
            yield from _parts(value)
    elif isinstance(thing, list):
        for value in thing:
            yield from _parts(value)


def animations(folders: list[Path]) -> list[tuple[str, CodeAnimation, str]]:
    """Every code animation in the sessions of these folders: a name for it, the part, and what was asked for."""
    found = []
    for folder in folders:
        for file in sorted(folder.glob("*.json")):
            try:
                session = json.loads(file.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for raw in _parts(session.get("parts") if isinstance(session, dict) else None):
                found.append((f"{folder.name.removeprefix('animations-')}--{file.stem}", CodeAnimation.model_validate(raw), str(session.get("request") or "")))
                break
    return found


def session_of(part: CodeAnimation, request: str) -> dict[str, Any]:
    """A session of one part, which the app can play."""
    return {
        "format": "lumen.session/0.1", "session_id": "critic-trial", "region": "heart", "request": request, "scope": {"can_show": [request], "words_only": []},
        "plan": [{"part_id": part.id, "title": part.title, "kind": "code_animation"}], "parts": [part.model_dump(mode="json")], "summary": {"solid": [], "shaky": [], "sources": []},
    }  # fmt: skip


Trial = Callable[..., TrialResult | None]


def record_of(part: CodeAnimation, region: Region, intent: str, trial: Trial) -> tuple[str | None, str]:
    """The record of one animation's trial, or None and why there is none."""
    result = trial(part.code, [step.seconds for step in part.steps], region, [skill.model_dump() for skill in part.skills], trace=True)
    if result is None or result.trace is None:
        return None, "the trial could not be run (Node, and `npm install` in frontend/)"
    if result.problems:
        return None, "it no longer runs: " + result.problems[0][:200]
    return write_trace(part, result, region, intent), ""


def prepare(folder: Path, found: list[tuple[str, CodeAnimation, str]], region: Region, trial: Trial, per_kind: int) -> list[dict[str, Any]]:
    """Write every animation's record, and those of up to `per_kind` broken copies of each kind whose break took. Returns the cases."""
    (folder / "records").mkdir()
    (folder / "broken").mkdir()
    cases: list[dict[str, Any]] = []
    built: dict[str, str] = {}
    for number, (name, part, request) in enumerate(found, start=1):
        print(f"[record {number}/{len(found)}] {name}", flush=True)
        record, why = record_of(part, region, request, trial)
        cases.append({"name": name, "animation": name, "kind": "as built", "steps": len(part.steps), "counts": record is not None, "why_not": why})
        if record is not None:
            built[name] = record
            (folder / "records" / f"{name}.txt").write_text(record, encoding="utf-8", newline="\n")
    usable = [entry for entry in found if entry[0] in built]
    for index, (kind, mutation) in enumerate(MUTATIONS.items()):
        took = 0
        # Each kind begins at another animation, so that the broken copies are spread over them.
        for name, part, request in usable[index * 5 % max(1, len(usable)) :] + usable[: index * 5 % max(1, len(usable))]:
            if took >= per_kind:
                break
            copy = break_it(part, kind)
            record, why = record_of(copy, region, request, trial)
            shows = record is not None and mutation.took(built[name], record)
            case = {"name": f"{name}--{kind}", "animation": name, "kind": kind, "steps": len(part.steps), "counts": shows, "why_not": why or ("" if shows else "the break does not show in the record")}
            cases.append(case)
            print(f"[broken: {kind}] {name}: {'shows in the record' if shows else case['why_not']}", flush=True)
            if record is not None:
                (folder / "records" / f"{case['name']}.txt").write_text(record, encoding="utf-8", newline="\n")
                (folder / "broken" / f"{case['name']}.json").write_text(json.dumps(session_of(copy, request), indent=2) + "\n", encoding="utf-8")
            took += shows
    (folder / "cases.json").write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")
    return cases


def _tokens(folder: Path, cases: list[dict[str, Any]]) -> int:
    """About how many tokens the records to be read hold, with the critic's instructions for each."""
    return sum(int(len((folder / "records" / f"{case['name']}.txt").read_text(encoding="utf-8")) / CHARS_A_TOKEN) + SYSTEM_TOKENS for case in cases if case["counts"])


def _cost(model: str, tokens_in: int, tokens_out: int) -> float | None:
    if model not in PRICES:
        return None
    return round((tokens_in * PRICES[model][0] + tokens_out * PRICES[model][1]) / 1_000_000, 4)


def read_all(folder: Path, cases: list[dict[str, Any]], llm: Any, model: str) -> None:
    """Have the critic read every case that counts, writing each reading down as it comes."""
    todo = [case for case in cases if case["counts"]]
    spent = 0.0
    with (folder / f"readings-{model}.jsonl").open("a", encoding="utf-8") as readings:
        for number, case in enumerate(todo, start=1):
            record = (folder / "records" / f"{case['name']}.txt").read_text(encoding="utf-8")
            critic = Critic(Recorded(llm, folder / "claude.jsonl", {"case": case["name"], "critic_model": model}))
            review = critic.read(record, case["steps"])
            line = {"name": case["name"], "animation": case["animation"], "kind": case["kind"], "model": model, "read": review is not None, **(review.as_json() if review is not None else {})}
            line["cost"] = _cost(model, line.get("input_tokens", 0), line.get("output_tokens", 0))
            readings.write(json.dumps(line) + "\n")
            readings.flush()
            spent += line["cost"] or 0.0
            verdict = "no verdict" if review is None else "passed" if review.passed else f"FAILED: {review.problems[0].problem[:110]}"
            print(f"[{number}/{len(todo)}] {case['name']}: {verdict}" + (f" (${spent:.2f} so far)" if line["cost"] is not None else ""), flush=True)


# The report


def _lines(file: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]


def _median(values: list[float], form: str = "{:.0f}") -> str:
    return form.format(statistics.median(values)) if values else "-"


def report(folder: Path) -> str:
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    cases = json.loads((folder / "cases.json").read_text(encoding="utf-8"))
    built = [case for case in cases if case["kind"] == "as built"]
    out = [
        "# The critic, tested",
        "",
        f"Animations from {', '.join(meta['from'])}. Commit {meta['commit']}. Written {datetime.now():%Y-%m-%d %H:%M}.",
        "",
        "## What the record can show (free)",
        "",
        f"{sum(case['counts'] for case in built)} of {len(built)} animations ran in the trial and have a record. "
        "Copies of them were broken on purpose, one break each. A break the record does not show cannot be found by anyone reading the record, whatever model reads it. "
        "Some breaks do not show because they changed nothing: an animation that orders a vessel's points itself is not run backward by turning the centre line round.",
        "",
        "| Break | What a student would see | Copies made | Still ran | Showed in the record |",
        "| --- | --- | --- | --- | --- |",
    ]
    for kind, mutation in MUTATIONS.items():
        made = [case for case in cases if case["kind"] == kind]
        ran = [case for case in made if not case["why_not"].startswith(("it no longer runs", "the trial could not"))]
        out.append(f"| {kind} | {mutation.what} | {len(made)} | {len(ran)} | {sum(case['counts'] for case in made)} |")
    out += ["", f"Making copies of a kind stops once {meta['per_kind']} of them show in the record, so the last column is at most that."]

    for file in sorted(folder.glob("readings-*.jsonl")):
        lines = _lines(file)
        model = file.stem.removeprefix("readings-")
        read = [line for line in lines if line["read"]]
        originals = [line for line in read if line["kind"] == "as built"]
        broken = [line for line in read if line["kind"] != "as built"]
        costs = [line["cost"] for line in read if line.get("cost") is not None]
        out += [
            "",
            f"## Read by {model}",
            "",
            f"{len(read)} readings; {len(lines) - len(read)} gave no verdict. A reading took {_median([line['seconds'] for line in read])} s, "
            f"{_median([line['input_tokens'] for line in read])} tokens in and {_median([line['output_tokens'] for line in read])} out (medians)"
            + (f", ${_median(costs, '{:.3f}')} each and ${sum(costs):.2f} in all." if costs else "; the price of this model is not known here."),
            "",
            f"- **Animations as built: {sum(line['passed'] for line in originals)} of {len(originals)} passed.** Nobody has marked these right or wrong, so a failure may be the critic's mistake or the animation's: each is listed below to be read.",
            f"- **Broken copies: {sum(not line['passed'] for line in broken)} of {len(broken)} failed, as they should.**",
            f"- Things the critic said with no line of the record to show for it, which were dropped: {sum(len(line.get('unfounded') or []) for line in read)}, in {sum(bool(line.get('unfounded')) for line in read)} readings. "
            f"In {sum(line['passed'] and not line['said_passed'] for line in read)} readings that turned its “wrong” into a pass.",
            "",
            "| Break | Read | Failed (right) | Passed (missed) |",
            "| --- | --- | --- | --- |",
        ]
        for kind in MUTATIONS:
            of_kind = [line for line in broken if line["kind"] == kind]
            out.append(f"| {kind} | {len(of_kind)} | {sum(not line['passed'] for line in of_kind)} | {sum(line['passed'] for line in of_kind)} |")
        out += ["", "A broken copy that failed may have failed for another reason than its break: the first thing the critic said about each is below.", ""]
        out += ["### Broken copies it passed", ""] + ([f"- `{line['name']}`: {line.get('summary', '')}" for line in broken if line["passed"]] or ["None."])
        out += ["", "### Broken copies it failed, and why", ""] + ([f"- `{line['name']}`: {line['problems'][0]['problem']}" for line in broken if not line["passed"]] or ["None."])
        out += ["", "### Animations as built that it failed", ""]
        failed = [line for line in originals if not line["passed"]]
        for line in failed:
            out.append(f"- `{line['name']}`")
            out += [f"  - step {problem['step']}: {problem['problem']} Record: “{problem['evidence']}”" for problem in line["problems"]]
        out += [] if failed else ["None."]
    if not list(folder.glob("readings-*.jsonl")):
        out += ["", "No reading has been made yet: `python -m evaluation.critic --cases <this folder> --allow-spend`."]
    return "\n".join(out) + "\n"


# Running


def main(argv: list[str] | None = None, llm: Any = None, trial: Trial = run_trial, region: Region | None = None, runs_dir: Path = RUNS_DIR) -> int:
    parser = argparse.ArgumentParser(description="Test the critic on animations an earlier run built, and on copies of them broken on purpose. Reading them spends API credit.")
    parser.add_argument("folders", nargs="*", type=Path, help="folders of sessions with code animations, such as data/eval_runs/animations-<when>")
    parser.add_argument("--cases", type=Path, metavar="FOLDER", help="read the records an earlier run of this wrote, and make no new ones")
    parser.add_argument("--broken", type=int, default=BROKEN_PER_KIND, metavar="N", help=f"how many broken copies of each kind to make ({BROKEN_PER_KIND} if not given; 0 for none)")
    parser.add_argument("--model", default="", help="the model that reads them; the agent's own if not given")
    parser.add_argument("--allow-spend", action="store_true", help="needed for the critic to read anything: every reading calls Claude")
    parser.add_argument("--report", type=Path, metavar="FOLDER", help="write the report for a run that already happened, and spend nothing")
    args = parser.parse_args(argv)

    if args.report:
        (args.report / "report.md").write_text(report(args.report), encoding="utf-8")
        print(f"Written to {args.report / 'report.md'}")
        return 0
    if bool(args.folders) == bool(args.cases):
        raise SystemExit("Give the folders of animations to test, or --cases with the folder of an earlier run of this.")

    if args.cases:
        folder = args.cases
        cases = json.loads((folder / "cases.json").read_text(encoding="utf-8"))
    else:
        if region is None:
            from app.region import get_region

            region = get_region()
        found = animations(args.folders)
        if not found:
            raise SystemExit("There is no code animation in " + ", ".join(str(folder) for folder in args.folders))
        folder = runs_dir / f"critic-{datetime.now():%Y-%m-%d_%H%M%S}"
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text(json.dumps({"started": datetime.now().isoformat(timespec="seconds"), "commit": commit(), "from": [str(given) for given in args.folders], "per_kind": args.broken}, indent=2) + "\n", encoding="utf-8")
        cases = prepare(folder, found, region, trial, args.broken)

    from app.config import settings

    model = args.model or getattr(llm, "model", None) or settings.critic_model or settings.llm_model or DEFAULT_MODEL
    count = sum(case["counts"] for case in cases)
    tokens = _tokens(folder, cases)
    about = _cost(model, tokens, ESTIMATE_OUTPUT_TOKENS * count)
    price = f"about ${about:.2f} with {model}" if about is not None else f"at a price not known here for {model}"
    print(f"\n{count} records to read ({sum(case['counts'] and case['kind'] == 'as built' for case in cases)} animations as built, {sum(case['counts'] and case['kind'] != 'as built' for case in cases)} broken copies), about {tokens:,} tokens in: {price}.")
    if not args.allow_spend:
        (folder / "report.md").write_text(report(folder), encoding="utf-8")
        print(f"Nothing was read. Written to {folder}\nTo have the critic read them: python -m evaluation.critic --cases {folder} --allow-spend")
        return 0

    if llm is None:
        from app.llm import ClaudeLLM

        llm = ClaudeLLM(model=model)
    read_all(folder, cases, llm, model)
    (folder / "report.md").write_text(report(folder), encoding="utf-8")
    print(f"\nWritten to {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
