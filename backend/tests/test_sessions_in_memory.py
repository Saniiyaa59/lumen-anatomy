"""What the backend holds in memory: idle sessions are let go of, and notes' pages are saved once."""

import json
import sqlite3
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import sessions, store
from app.main import app
from tests.test_agent import PLAN, call, case_draft, demo_draft, reply, scripted_sessions  # noqa: F401 (a fixture)

client = TestClient(app)
HOUR = 3600


def start(request="Prepare me"):
    return client.post("/api/sessions", json={"request": request}).json()["session_id"]


def let_go_of_idle():
    """What every request does first, without starting a session (which would ask the scripted agent)."""
    with sessions._loading:
        sessions._let_go_of_idle(time.monotonic())


def age(session_id, seconds):
    sessions._sessions[session_id].touched -= seconds


def test_a_session_left_alone_is_let_go_of_and_comes_back_from_the_store():
    idle = start()
    client.post(f"/api/sessions/{idle}/next")
    age(idle, sessions.IDLE_SECONDS + 1)
    start()  # any request lets go of idle sessions
    assert idle not in sessions._sessions
    assert client.get(f"/api/sessions/{idle}").json()["parts_sent"] == 1
    assert idle in sessions._sessions


def test_past_the_limit_the_least_recently_used_go_first(monkeypatch):
    monkeypatch.setattr(sessions, "MAX_IN_MEMORY", 2)
    first, second = start(), start()
    client.get(f"/api/sessions/{first}")  # now the second is the least recently used
    third = start()
    assert list(sessions._sessions) == [first, third]
    assert client.get(f"/api/sessions/{second}").status_code == 200


def test_a_session_something_is_running_for_is_kept(monkeypatch):
    monkeypatch.setattr(sessions, "MAX_IN_MEMORY", 1)
    busy = start()
    sessions._sessions[busy].lock.acquire()
    try:
        age(busy, 10 * HOUR)
        start()
        assert busy in sessions._sessions
    finally:
        sessions._sessions[busy].lock.release()


def agent_session(monkeypatch, scripted_sessions, notes=False):
    scripted_sessions(
        notes=[reply(SimpleNamespace(type="text", text="NONE", citations=None))],
        submit_plan=[reply(call("submit_plan", **PLAN))],
        submit_demonstration=[reply(call("submit_demonstration", **demo_draft()))],
        submit_click_case=[reply(call("submit_click_case", **case_draft()))],
    )
    monkeypatch.setattr(sessions, "read_pages", lambda pdf: ["Page one: the LAD is the widow maker.", "Page two."])
    body = {"request": "Prepare me"} | ({"notes": {"filename": "lecture.pdf", "data": "JVBERi0xLjcK"}} if notes else {})
    session_id = client.post("/api/sessions", json=body).json()["session_id"]
    for future in list(sessions._sessions[session_id].tutor.building.values()):
        future.result()  # let the parts built ahead finish
    return session_id


def test_a_session_holding_parts_built_ahead_is_kept_longer_and_its_progress_goes_with_it(monkeypatch, scripted_sessions):
    session_id = agent_session(monkeypatch, scripted_sessions)
    assert sessions._sessions[session_id].tutor.building  # the first parts, ready and not yet asked for
    age(session_id, sessions.IDLE_SECONDS + 1)
    let_go_of_idle()
    assert session_id in sessions._sessions
    age(session_id, sessions.IDLE_WITH_PARTS_SECONDS)
    let_go_of_idle()
    assert session_id not in sessions._sessions and session_id not in sessions._progress


def test_notes_pages_are_saved_once_apart_from_the_session(monkeypatch, scripted_sessions, tmp_path):
    session_id = agent_session(monkeypatch, scripted_sessions, notes=True)
    with sqlite3.connect(sessions.settings.sessions_db) as db:
        saved = json.loads(db.execute("select data from sessions where id = ?", (session_id,)).fetchone()[0])
        kept = json.loads(db.execute("select data from notes where id = ?", (session_id,)).fetchone()[0])
    assert "pages" not in saved["tutor"]["brief"]
    assert kept == {"pages": ["Page one: the LAD is the widow maker.", "Page two."]}

    sessions._sessions.clear()
    assert sessions._find(session_id).tutor.brief.pages == kept["pages"]


def test_a_session_saved_with_its_pages_inside_still_loads(monkeypatch, scripted_sessions):
    session_id = agent_session(monkeypatch, scripted_sessions)
    data = store.get_store().load(session_id)
    data["tutor"]["brief"]["pages"] = ["An old page."]
    store.get_store().save(session_id, data)
    sessions._sessions.clear()
    assert sessions._find(session_id).tutor.brief.pages == ["An old page."]


def test_pages_whose_session_is_gone_are_cleared_when_the_store_opens():
    kept = store.get_store()
    kept.save("gone", {"pages": ["x"]}, table="notes")
    kept.save("here", {"version": 1}, table="sessions")
    kept.save("here", {"pages": ["y"]}, table="notes")
    assert kept.forget_orphans("notes") == 1
    assert kept.load("gone", table="notes") is None and kept.load("here", table="notes") is not None
