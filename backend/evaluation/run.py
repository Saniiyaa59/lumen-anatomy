"""Run study sessions against a running backend, with a simulated student, and save each one.

It talks to the backend over HTTP exactly as the browser does: start, reply if the
tutor asks something first, then fetch parts one by one, send the student's
answers, and finish. Every reply is saved, so the checks and the grader (later
steps) can read the sessions without running them again.

WITH SESSION_SOURCE=agent THIS SPENDS API CREDIT: each session is a full
session's worth of Claude calls. With SESSION_SOURCE=sample it is free, and
every session is the same hand-written sample, which is what the dry run uses.

Run from backend/ with the backend already running:

    python -m evaluation.run --base http://localhost:8001 --modes teach --topics blood-supply
    python -m evaluation.run --base http://localhost:8001 --modes teach quiz exam --student slips

Writes data/eval_runs/<when>/: one JSON file per session and runs.jsonl, one line per session.
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx2

from app.config import REPO_ROOT
from app.region import Region, get_region
from evaluation.student import PROFILES, Student

TOPICS_FILE = Path(__file__).with_name("topics.json")
RUNS_DIR = REPO_ROOT / "data" / "eval_runs"
MODES = ("teach", "quiz", "exam")
LENGTHS = ("short", "standard", "long")
MAX_QUESTIONS = 3  # the tutor asks at most two before it must plan; one more is allowed for safety
MAX_PARTS = 30  # a session with more parts than this is stuck in a loop


@dataclass
class Job:
    """One session to run: a topic, how it is run, and how the student answers."""

    topic: dict[str, str]
    mode: str
    length: str
    student: str

    @property
    def name(self) -> str:
        return f"{self.topic['id']}--{self.mode}-{self.length}--{self.student}"


def load_topics(chosen: list[str] | None = None) -> list[dict[str, str]]:
    topics = json.loads(TOPICS_FILE.read_text())["topics"]
    if not chosen:
        return topics
    unknown = set(chosen) - {topic["id"] for topic in topics}
    if unknown:
        raise SystemExit(f"unknown topics: {', '.join(sorted(unknown))}")
    return [topic for topic in topics if topic["id"] in chosen]


def run_session(client: httpx2.Client, job: Job, region: Region) -> dict[str, Any]:
    """Run one session from start to summary. Never raises: a failure is recorded in the result with how far it got."""
    record: dict[str, Any] = {
        "job": {"topic": job.topic["id"], "request": job.topic["request"], "mode": job.mode, "length": job.length, "student": job.student},
        "questions": [],  # what the tutor asked before planning, and what the student replied
        "start": None,
        "parts": [],  # each part with the answers sent and the plan after them
        "summary": None,
        "state": None,  # the backend's own record: Claude calls, tokens, timings, parts dropped
        "seconds": {},
        "error": None,
    }
    began = time.monotonic()
    student = Student(job.student)
    try:
        reply = _post(client, "/api/sessions", {"request": job.topic["request"], "mode": job.mode, "length": job.length})
        while "question" in reply:
            if len(record["questions"]) >= MAX_QUESTIONS:
                raise RuntimeError(f"the tutor asked more than {MAX_QUESTIONS} questions before planning")
            said = job.topic.get("reply") or (reply["question"]["options"] or ["Everything on this topic"])[0]
            record["questions"].append({"question": reply["question"], "reply": said})
            reply = _post(client, f"/api/sessions/{reply['session_id']}/reply", {"text": said})
        record["start"] = reply
        record["seconds"]["to_plan"] = round(time.monotonic() - began, 1)
        session_id = reply["session_id"]

        while True:
            if len(record["parts"]) >= MAX_PARTS:
                raise RuntimeError(f"more than {MAX_PARTS} parts")
            asked = time.monotonic()
            got = _post(client, f"/api/sessions/{session_id}/next", None)
            if not record["parts"]:
                record["seconds"]["to_first_part"] = round(time.monotonic() - began, 1)
            if got["part"] is None:
                break
            entry = {"part": got["part"], "waited": round(time.monotonic() - asked, 1), "answers": [], "plan_after": got["plan"]}
            record["parts"].append(entry)
            for answer in student.answers_for(got["part"], region):
                entry["answers"].append(answer)
                entry["plan_after"] = _post(client, f"/api/sessions/{session_id}/answers", answer)["plan"]

        record["summary"] = _post(client, f"/api/sessions/{session_id}/finish", None)
    except Exception as error:  # noqa: BLE001  (any failure is a result worth recording, not a reason to stop the run)
        record["error"] = f"{type(error).__name__}: {error}"
    finally:
        record["seconds"]["total"] = round(time.monotonic() - began, 1)
        if record["start"]:
            try:
                record["state"] = client.get(f"/api/sessions/{record['start']['session_id']}").json()
            except Exception:  # noqa: BLE001
                pass
    return record


def _post(client: httpx2.Client, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
    response = client.post(path, json=body)
    if response.status_code >= 400:
        raise RuntimeError(f"POST {path} gave {response.status_code}: {response.text[:300]}")
    return response.json()


def one_line(job: Job, record: dict[str, Any], file: str) -> dict[str, Any]:
    """What runs.jsonl keeps about a session: enough to list the runs without opening each file."""
    state = record["state"] or {}
    return {
        **record["job"],
        "file": file,
        "ok": record["error"] is None,
        "error": record["error"],
        "parts": len(record["parts"]),
        "kinds": [entry["part"]["kind"] for entry in record["parts"]],
        "source": state.get("source"),
        "claude_calls": state.get("claude_calls"),
        "input_tokens": state.get("input_tokens"),
        "output_tokens": state.get("output_tokens"),
        "seconds": record["seconds"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run study sessions against a running backend with a simulated student.")
    parser.add_argument("--base", default="http://localhost:8000", help="the backend's address")
    parser.add_argument("--topics", nargs="*", help="topic ids from evaluation/topics.json; all of them if left out")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=["teach"])
    parser.add_argument("--lengths", nargs="+", choices=LENGTHS, default=["standard"])
    parser.add_argument("--student", nargs="+", choices=PROFILES, default=["right"])
    parser.add_argument("--repeat", type=int, default=1, help="run each combination this many times")
    parser.add_argument("--out", type=Path, help="where to write the run; a new folder under data/eval_runs if left out")
    parser.add_argument("--allow-spend", action="store_true", help="needed when the backend builds sessions with Claude, which costs money")
    args = parser.parse_args(argv)

    jobs = [Job(topic, mode, length, student) for topic in load_topics(args.topics) for mode in args.modes for length in args.lengths for student in args.student] * args.repeat
    out = args.out or RUNS_DIR / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    region = get_region()

    with httpx2.Client(base_url=args.base, timeout=900) as client:
        source = _tutor_source(client)
        if source == "agent" and not args.allow_spend:
            print(f"The backend at {args.base} builds sessions with Claude: {len(jobs)} sessions would spend API credit. Add --allow-spend to run them.")
            return 2
        out.mkdir(parents=True, exist_ok=True)
        print(f"{len(jobs)} sessions against {args.base} (tutor: {source}) into {out}")
        if source == "agent":
            print("The tutor is Claude: this run spends API credit.")
        failed = 0
        with (out / "runs.jsonl").open("a") as index:
            for number, job in enumerate(jobs, start=1):
                record = run_session(client, job, region)
                file = f"{number:03d}--{job.name}.json"
                (out / file).write_text(json.dumps(record, indent=2))
                line = one_line(job, record, file)
                index.write(json.dumps(line) + "\n")
                index.flush()
                failed += not line["ok"]
                print(f"[{number}/{len(jobs)}] {job.name}: {'ok' if line['ok'] else 'FAILED'}, {line['parts']} parts, {record['seconds']['total']} s" + (f" ({line['error']})" if line["error"] else ""))
    print(f"Done: {len(jobs) - failed} ok, {failed} failed.")
    return 1 if failed else 0


def _tutor_source(client: httpx2.Client) -> str:
    """Whether the backend builds sessions with Claude ("agent") or hands out its sample. Stops the run if it can't be reached."""
    try:
        return client.get("/api/tutor").json().get("source", "unknown")
    except httpx2.HTTPError as error:
        raise SystemExit(f"The backend at {client.base_url} can't be reached ({error}). Start it first.") from None


if __name__ == "__main__":
    sys.exit(main())
