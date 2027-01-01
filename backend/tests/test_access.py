"""The password and the daily budget of a copy on the internet (app/access.py), and serving the built frontend."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import access, llm
from app.access import settings
from app.main import app
from app.site import Site

ONE_DOLLAR = SimpleNamespace(input_tokens=0, output_tokens=50_000, cache_read_input_tokens=0, cache_creation_input_tokens=None)


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def password(monkeypatch):
    monkeypatch.setattr(settings, "access_password", "blue heron")
    return "blue heron"


def test_without_a_password_everything_is_open(client):
    assert client.get("/api/tutor").status_code == 200


def test_with_a_password_only_the_health_check_is_open(client, password):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/tutor").status_code == 401
    assert client.post("/api/sessions", json={"request": "hello"}).status_code == 401
    assert client.get("/docs").status_code == 401
    page = client.get("/")
    assert page.status_code == 401 and 'name="password"' in page.text
    assert client.get("/login").status_code == 200


def test_the_password_lets_a_visitor_in_and_a_new_one_signs_them_out(client, password, monkeypatch):
    assert client.post("/login", data={"password": "wrong"}).status_code == 401
    assert client.get("/api/tutor").status_code == 401
    signed_in = client.post("/login", data={"password": password})
    assert signed_in.status_code == 303 and signed_in.headers["location"] == "/"
    cookie = signed_in.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and password not in cookie
    assert client.get("/api/tutor").status_code == 200
    monkeypatch.setattr(settings, "access_password", "another")
    assert client.get("/api/tutor").status_code == 401


def test_the_cookie_is_only_sent_over_https_when_the_page_is(password):
    client = TestClient(app, base_url="https://lumen.test", follow_redirects=False)
    assert "Secure" in client.post("/login", data={"password": password}).headers["set-cookie"]


def test_a_cookie_or_form_that_makes_no_sense_is_refused(client, password):
    assert client.get("/api/tutor", headers={"Cookie": "lumen_access=caf\xe9".encode("latin-1")}).status_code == 401
    assert client.post("/login", content=b"\xff\xfe").status_code == 401
    assert client.post("/login", content=b"x" * 10_000).status_code == 413


def test_a_public_copy_with_the_agent_wont_start_without_a_password(monkeypatch):
    monkeypatch.setattr(settings, "require_password", True)
    access.check_settings()  # the sample costs nothing
    monkeypatch.setattr(settings, "session_source", "agent")
    with pytest.raises(RuntimeError, match="ACCESS_PASSWORD"):
        access.check_settings()
    monkeypatch.setattr(settings, "access_password", "blue heron")
    access.check_settings()


def test_the_days_spending_stops_new_sessions_first_and_then_everything(monkeypatch):
    monkeypatch.setattr(settings, "daily_budget_usd", 2)
    access.record_spend(ONE_DOLLAR)
    assert access.spent_today() == pytest.approx(1) and access.may_start()
    access.record_spend(ONE_DOLLAR)
    assert not access.may_start() and access.may_continue()
    access.record_spend(ONE_DOLLAR)
    assert not access.may_continue()
    monkeypatch.setattr(access, "_today", lambda: "2999-01-01")
    assert access.may_start()


def test_over_budget_a_new_session_is_refused_with_a_reason(client, monkeypatch):
    monkeypatch.setattr(settings, "daily_budget_usd", 1)
    monkeypatch.setattr(settings, "session_source", "agent")
    access.record_spend(ONE_DOLLAR)
    reply = client.post("/api/sessions", json={"request": "the coronary arteries"})
    assert reply.status_code == 429 and reply.json()["detail"] == access.SPENT_UP


REAL_ASK = llm.ClaudeLLM.ask  # taken before conftest.py replaces it; `_stream` is replaced below, so nothing is sent


def test_every_request_to_claude_is_counted_and_none_is_sent_past_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "daily_budget_usd", 1)
    sent = []

    def reply(self, request):
        sent.append(request)
        return SimpleNamespace(stop_reason="refusal", usage=ONE_DOLLAR, content=[])

    monkeypatch.setattr(llm.ClaudeLLM, "_stream", reply)
    claude = llm.ClaudeLLM(api_key="made-up")
    for said in ("declined", "declined", "limit for today"):  # a declined reply is paid for too
        with pytest.raises(llm.LLMError, match=said):
            REAL_ASK(claude, system="", messages=[])
    assert len(sent) == 2


def test_the_site_is_served_with_its_hashed_files_kept_by_the_browser(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>Lumen</title>")
    (tmp_path / "assets" / "index-abc.js").write_text("1")
    site = FastAPI()
    site.mount("/", Site(directory=tmp_path, html=True))
    client = TestClient(site)
    assert "Lumen" in client.get("/").text and client.get("/").headers["cache-control"] == "no-cache"
    assert "immutable" in client.get("/assets/index-abc.js").headers["cache-control"]
