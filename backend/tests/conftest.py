"""Guards for every backend test.

The tests must never call the Claude API: it costs money and needs a key. Whether
sessions use the agent is a line in the developer's own .env, so without these
guards a test run on a machine with SESSION_SOURCE=agent would start real
sessions. That happened once, on 2026-11-14.
"""

import pytest

from app import sessions, skills, store
from app.llm import ClaudeLLM


@pytest.fixture(autouse=True)
def never_call_claude(monkeypatch):
    """Whatever .env says: sessions come from the sample, and any real request to Claude fails the test."""
    monkeypatch.setattr(sessions.settings, "session_source", "sample")
    monkeypatch.setattr(sessions.settings, "access_password", None)
    monkeypatch.setattr(sessions.settings, "daily_budget_usd", 0)

    def refuse(*args, **kwargs):
        raise AssertionError("A test tried to call the Claude API. Pass scripted replies instead (see tests/test_agent.py).")

    monkeypatch.setattr(ClaudeLLM, "ask", refuse)
    monkeypatch.setattr(sessions, "make_agent", refuse)


@pytest.fixture(autouse=True)
def no_skills_of_the_developers(monkeypatch, tmp_path):
    """Whatever .env says: skills and the critic are off unless a test turns them on, and no skill is read from or saved to the developer's data/skills."""
    monkeypatch.setattr(skills.settings, "animation_skills", False)
    monkeypatch.setattr(skills.settings, "animation_critic", False)
    monkeypatch.setattr(skills.settings, "critic_model", "")
    monkeypatch.setattr(skills.settings, "critic_send_backs", 1)
    monkeypatch.setattr(skills.settings, "skills_dir", tmp_path / "skills")
    skills.get_library.cache_clear()
    yield
    skills.get_library.cache_clear()


@pytest.fixture(autouse=True)
def fresh_session_store(monkeypatch, tmp_path):
    """Each test saves sessions to its own empty database, never the developer's data/lumen.db, and starts with none in memory."""
    monkeypatch.setattr(sessions.settings, "sessions_db", tmp_path / "lumen.db")
    monkeypatch.setattr(sessions.settings, "session_days", 30)
    store.get_store.cache_clear()
    sessions._sessions.clear()
    yield
    store.get_store.cache_clear()
    sessions._sessions.clear()
