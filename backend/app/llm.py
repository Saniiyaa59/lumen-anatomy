"""The one place the backend talks to Claude.

Everything else asks through `LLM.ask`, so tests can pass a stand-in that
replays scripted replies and no test ever spends money or needs a key.
"""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic

try:  # the HTTP library the Anthropic SDK reads replies with: httpx2 from SDK 2.x, httpx before
    from httpx2 import TransportError
except ImportError:
    from httpx import TransportError

from app.access import SPENT_UP, may_continue, record_spend
from app.config import settings

# Shown in the terminal the backend runs in, next to uvicorn's own lines.
log = logging.getLogger("uvicorn.error")

DEFAULT_MODEL = "claude-opus-5-5"
# Room for one reply, the model's own reasoning included. An animation is the big one: the
# first the agent wrote used 15,200 tokens, and the next was cut off at 21,000 and lost. Above
# about 21,300 the SDK refuses a request that is not streamed, so requests are streamed.
MAX_TOKENS = 40000
# Lets the API hand a request it declines for safety reasons to another model
# instead of failing; a tutor on anatomy should rarely need it.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# A connection dropped partway through a streamed reply (WinError 10054 and the like) is not
# retried by the SDK, which only retries a request that never got going. Nothing of a cut-off
# reply is used, so the request is simply sent again, after waiting this many seconds each time.
STREAM_RETRY_WAITS = (1.0, 3.0)


class LLMError(Exception):
    """A request to Claude failed. The message is fit to show the student."""

    # What the request used, when Claude replied before it failed: a reply that is thrown away is paid for all the same.
    usage: Any = None


# Part builders run on their own threads and share one session's Usage.
_usage_lock = threading.Lock()

KEEP_TIMINGS = 200  # the most recent requests kept per session, so a long one doesn't grow without end


@dataclass
class Usage:
    """Running totals for one session, so its cost and its waiting can be seen."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    claude_seconds: float = 0.0  # time spent waiting for Claude, summed over every request
    # One entry per request, oldest first: see Agent._timed for the fields.
    timings: list[dict[str, Any]] = field(default_factory=list)

    def add(self, usage: Any, seconds: float = 0.0) -> None:
        with _usage_lock:
            self.calls += 1
            self.input_tokens += getattr(usage, "input_tokens", 0) or 0
            self.output_tokens += getattr(usage, "output_tokens", 0) or 0
            self.cache_read_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0
            self.cache_write_tokens += getattr(usage, "cache_creation_input_tokens", 0) or 0
            self.claude_seconds += seconds

    def record(self, timing: dict[str, Any]) -> None:
        with _usage_lock:
            self.timings.append(timing)
            del self.timings[:-KEEP_TIMINGS]

    def snapshot(self) -> dict[str, Any]:
        """A copy safe to save or show while builders may still be adding to it."""
        with _usage_lock:
            return {**self.__dict__, "timings": [dict(t) for t in self.timings]}


class LLM(Protocol):
    def ask(self, *, system: str, messages: list[dict], tools: list[dict] | None = None) -> Any:
        """One request. Returns the SDK's message: `.content` blocks, `.stop_reason`, `.usage`."""
        ...


def forget_missing_certificates() -> list[str]:
    """Drop SSL_CERT_FILE and SSL_CERT_DIR from this process if they point at nothing.

    The HTTP library reads them to find the certificates it trusts and fails
    outright if the path is not there. Conda sets SSL_CERT_FILE when a shell
    starts, and in Git Bash on Windows it writes a path that does not exist
    (`<conda>/ssl/cacert.pem`; the file is in `<conda>/Library/ssl`). Without
    the variable the library uses the certificates the system trusts, which is
    what it does anyway on a machine where the variable was never set.

    Returns the names it dropped.
    """
    dropped = []
    for name, is_there in (("SSL_CERT_FILE", os.path.isfile), ("SSL_CERT_DIR", os.path.isdir)):
        path = os.environ.get(name)
        if path and not is_there(path):
            del os.environ[name]
            log.warning("%s points at %s, which does not exist. Ignoring it and using the system's certificates.", name, path)
            dropped.append(name)
    return dropped


class ClaudeLLM:
    """Claude through the Anthropic SDK."""

    def __init__(self, model: str | None = None, effort: str | None = None, api_key: str | None = None):
        self.model = model or settings.llm_model or DEFAULT_MODEL
        self.effort = effort or settings.llm_effort or "high"
        forget_missing_certificates()
        # The key lives in the repo's .env, which is read into settings but not into
        # the process environment, so it is handed over here. With none, the SDK
        # falls back to its own lookup (environment, then an `ant auth login` profile).
        key = api_key or settings.anthropic_api_key
        self.client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()

    def ask(self, *, system: str, messages: list[dict], tools: list[dict] | None = None) -> Any:
        if not may_continue():
            raise LLMError(SPENT_UP)
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            # The instructions are the same for every call of a session, so they are cached.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": messages,
            # Work on one part takes many turns, each resending the conversation so far. This
            # caches everything up to the latest turn, so only what is new is paid for in full.
            "cache_control": {"type": "ephemeral"},
            "output_config": {"effort": self.effort},
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }
        if tools:
            request["tools"] = tools
        try:
            response = self._stream(request)
        except anthropic.AuthenticationError:
            raise LLMError("The Anthropic API key was not accepted. Check ANTHROPIC_API_KEY in .env.") from None
        except anthropic.RateLimitError:
            raise LLMError("The Claude API is rate-limiting this key, or its credit has run out. Try again shortly.") from None
        except anthropic.APIStatusError as error:
            raise LLMError(f"The Claude API refused the request ({error.status_code}): {error.message}") from None
        except (anthropic.APIConnectionError, TransportError):
            raise LLMError("The connection to the Claude API kept dropping. Check the internet connection and try again.") from None
        record_spend(response.usage)  # before anything below throws the reply away: it is paid for all the same
        if response.stop_reason == "refusal":
            raise LLMError("Claude declined this request.")
        if response.stop_reason == "max_tokens":
            log.warning("Claude's reply was cut off at %s tokens and is lost. It held: %s", f"{MAX_TOKENS:,}", _sizes(response))
            error = LLMError("Claude ran out of room before finishing its reply.")
            error.usage = response.usage
            raise error
        return response

    def _stream(self, request: dict[str, Any]) -> Any:
        """Send one request and read the whole reply, sending it again if the connection drops on the way."""
        for wait in (*STREAM_RETRY_WAITS, None):
            try:
                # Streamed so that a long reply does not hit the time limit of a single read; only the whole message is used.
                with self.client.beta.messages.stream(**request) as stream:
                    return stream.get_final_message()
            except (anthropic.APIConnectionError, TransportError) as error:
                if wait is None:
                    raise
                log.warning("The connection to Claude dropped (%s: %s); asking again in %.0fs.", type(error).__name__, error, wait)
                time.sleep(wait)
        raise AssertionError("unreachable")


def _sizes(response: Any) -> str:
    """What a reply is made of, as characters per block, to see what filled a reply that was cut off."""
    sizes = []
    for block in getattr(response, "content", None) or []:
        kind = getattr(block, "type", "?")
        if kind == "tool_use":
            held = len(json.dumps(getattr(block, "input", None) or {}))
        else:
            held = len(getattr(block, "thinking", None) or getattr(block, "text", None) or "")
        sizes.append(f"{kind} {held:,} chars")
    return ", ".join(sizes) or "nothing"
