"""Who may use a copy of Lumen that is on the internet, and how much it may spend in a day.

Both are off unless set, so nothing changes on a developer's own machine:

  ACCESS_PASSWORD   one password shared by everyone who is let in. Without it a
                    visitor gets a sign-in page, and every request but the health
                    check is refused.
  DAILY_BUDGET_USD  about how much may be spent on Claude in a day (UTC). Once it is
                    reached no new session starts. Sessions already under way may go
                    on until GRACE times the budget, so a student isn't cut off mid-part.

The spend is worked out from the tokens of every request (app/llm.py), at the prices
below. It is a brake, not a bill: the limit set in the Anthropic console is the one
that holds whatever goes wrong here.
"""

import hashlib
import hmac
import html
import threading
import time
from typing import Any
from urllib.parse import parse_qs

from fastapi import Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.config import settings
from app.store import get_store

COOKIE = "lumen_access"
COOKIE_SECONDS = 30 * 86400
OPEN_PATHS = {"/api/health"}  # the host asks this to see whether the app is up
MAX_FORM_BYTES = 4096

# Dollars per million tokens of the default model (app/llm.py). A cheaper or dearer LLM_MODEL is counted at these too.
PRICES = {"input_tokens": 4.00, "output_tokens": 20.00, "cache_read_input_tokens": 0.20, "cache_creation_input_tokens": 5.00}
GRACE = 1.5
SPENT_UP = "Lumen has reached its limit for today. Please try again tomorrow."

_spending = threading.Lock()  # part builders add to the day's total from their own threads


# ---- The password ----


def _token(password: str) -> str:
    """What the cookie holds: proof of knowing the password, without the password. A new password signs everyone out."""
    return hmac.new(password.encode(), b"lumen access", hashlib.sha256).hexdigest()


def _signed_in(request: Request, password: str) -> bool:
    return hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), _token(password).encode())


def _sign_in_page(problem: str = "", status: int = 200) -> HTMLResponse:
    said = f'<p role="alert">{html.escape(problem)}</p>' if problem else ""
    return HTMLResponse(PAGE.replace("<!--problem-->", said), status_code=status, headers={"Cache-Control": "no-store"})


async def gate(request: Request, call_next: Any) -> Response:
    """Let through only those who have given the password, when there is one."""
    password = settings.access_password
    if not password or request.url.path in OPEN_PATHS:
        return await call_next(request)
    if request.url.path == "/login" and request.method == "POST":
        return await _sign_in(request, password)
    if _signed_in(request, password):
        return RedirectResponse("/", status_code=303) if request.url.path == "/login" else await call_next(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "You are signed out. Reload the page to sign in again."}, status_code=401)
    return _sign_in_page(status=200 if request.url.path == "/login" else 401)


async def _sign_in(request: Request, password: str) -> Response:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            return _sign_in_page("That is too long to be the password.", 413)
    given = parse_qs(body.decode("utf-8", "replace")).get("password", [""])[0]
    if not hmac.compare_digest(given.strip().encode(), password.encode()):
        return _sign_in_page("That isn't the password.", 401)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(COOKIE, _token(password), max_age=COOKIE_SECONDS, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return response


def check_settings() -> None:
    """Refuse to start a public copy that would let anyone spend the key's credit."""
    if settings.require_password and settings.session_source == "agent" and not settings.access_password:
        raise RuntimeError("SESSION_SOURCE is agent but ACCESS_PASSWORD is not set, so anyone could spend the API key's credit. Set ACCESS_PASSWORD.")


# ---- The daily budget ----


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def spent_today() -> float:
    return float((get_store().load(_today(), table="spending") or {}).get("usd", 0.0))


def record_spend(usage: Any) -> None:
    """Add one request to Claude to the day's total."""
    if settings.daily_budget_usd <= 0:
        return
    usd = sum((getattr(usage, name, 0) or 0) * price for name, price in PRICES.items()) / 1_000_000
    with _spending:
        get_store().save(_today(), {"usd": spent_today() + usd}, table="spending")


def may_start() -> bool:
    """Whether a new session may start."""
    return settings.daily_budget_usd <= 0 or spent_today() < settings.daily_budget_usd


def may_continue() -> bool:
    """Whether a session under way may ask Claude for more."""
    return settings.daily_budget_usd <= 0 or spent_today() < settings.daily_budget_usd * GRACE


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lumen</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; font: 16px/1.5 system-ui, sans-serif; background: light-dark(#f6f6f4, #17181a); color: light-dark(#1d1e20, #ececec); }
  form { width: min(20rem, calc(100vw - 3rem)); display: grid; gap: .75rem; }
  h1 { margin: 0; font-size: 1.5rem; }
  p { margin: 0; }
  [role=alert] { color: light-dark(#a3231b, #ff9d94); }
  input, button { font: inherit; padding: .6rem .75rem; border-radius: .5rem; border: 1px solid light-dark(#b9b9b5, #55585c); box-sizing: border-box; width: 100%; }
  button { background: light-dark(#1d1e20, #ececec); color: light-dark(#fff, #17181a); border-color: transparent; cursor: pointer; }
</style>
</head>
<body>
<form method="post" action="/login">
  <h1>Lumen</h1>
  <p>A 3D anatomy tutor for the heart. Enter the password you were given.</p>
  <!--problem-->
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
  <button>Sign in</button>
</form>
</body>
</html>
"""
