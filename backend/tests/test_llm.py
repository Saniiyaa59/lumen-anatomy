"""The Claude client can be made on a machine whose certificate settings point at nothing, and asks again when a reply is cut off.

None of these tests sends a request: making the client does not contact Claude, and the streams are stand-ins.
"""

import os

from app.llm import ClaudeLLM, forget_missing_certificates

try:
    from httpx2 import ReadError
except ImportError:
    from httpx import ReadError


def test_a_certificate_file_that_is_not_there_is_ignored(monkeypatch, tmp_path):
    """Conda in Git Bash on Windows sets SSL_CERT_FILE to a path that does not exist, and the
    HTTP library then fails before any request is made."""
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ssl" / "cacert.pem"))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    assert ClaudeLLM(api_key="not-a-real-key").client is not None
    assert "SSL_CERT_FILE" not in os.environ


def test_a_certificate_folder_that_is_not_there_is_ignored(monkeypatch, tmp_path):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "certs"))
    assert forget_missing_certificates() == ["SSL_CERT_DIR"]
    assert "SSL_CERT_DIR" not in os.environ


def test_certificate_settings_that_point_at_something_are_kept(monkeypatch, tmp_path):
    bundle = tmp_path / "cacert.pem"
    bundle.write_text("", encoding="utf-8")
    monkeypatch.setenv("SSL_CERT_FILE", str(bundle))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    assert forget_missing_certificates() == []
    assert os.environ["SSL_CERT_FILE"] == str(bundle)
    assert os.environ["SSL_CERT_DIR"] == str(tmp_path)


class _DroppingStreams:
    """Stands in for `client.beta.messages`: each stream drops the connection mid-reply until `drops` have been used up."""

    def __init__(self, drops: int):
        self.drops = drops
        self.opened = 0

    def stream(self, **request):
        import contextlib
        from types import SimpleNamespace

        self.opened += 1
        dropping = self.opened <= self.drops

        class Stream:
            def get_final_message(self):
                if dropping:
                    raise ReadError("[WinError 10054] An existing connection was forcibly closed by the remote host")
                return SimpleNamespace(stop_reason="end_turn", usage=None, content=[])

        return contextlib.nullcontext(Stream())


def _claude_with(monkeypatch, drops: int):
    from app import llm as llm_module

    monkeypatch.setattr(llm_module, "STREAM_RETRY_WAITS", (0.0, 0.0))
    claude = ClaudeLLM(api_key="not-a-real-key")
    streams = _DroppingStreams(drops)
    monkeypatch.setattr(claude, "client", type("Client", (), {"beta": type("Beta", (), {"messages": streams})()})())
    return claude, streams


def test_a_reply_cut_off_by_a_dropped_connection_is_asked_for_again(monkeypatch):
    claude, streams = _claude_with(monkeypatch, drops=2)
    assert claude._stream({}).stop_reason == "end_turn"  # `ask` itself is barred in tests (conftest.py); this is the part that sends
    assert streams.opened == 3


def test_a_connection_that_keeps_dropping_is_given_up_on_after_three_tries(monkeypatch):
    import pytest

    claude, streams = _claude_with(monkeypatch, drops=5)
    with pytest.raises(ReadError):  # `ask` turns this into an LLMError the student can read
        claude._stream({})
    assert streams.opened == 3
