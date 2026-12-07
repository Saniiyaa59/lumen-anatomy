"""Speech to text for the chat's microphone (app/speech.py), with a stand-in for Whisper."""

import base64
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import speech
from app.main import app

client = TestClient(app)


class FakeWhisper:
    def __init__(self, *texts):
        self.texts = texts
        self.calls = []

    def transcribe(self, audio, **options):
        self.calls.append((audio.read(), options))
        return (SimpleNamespace(text=text) for text in self.texts), None


def post(audio: bytes | str):
    data = audio if isinstance(audio, str) else base64.b64encode(audio).decode()
    return client.post("/api/speech/transcribe", json={"audio": data, "mime": "audio/webm"})


def test_joins_the_segments_into_one_line(monkeypatch):
    fake = FakeWhisper(" Where does the", " right coronary artery start? ")
    monkeypatch.setattr(speech, "get_model", lambda: fake)
    response = post(b"clip")
    assert response.status_code == 200
    assert response.json() == {"text": "Where does the right coronary artery start?"}
    audio, options = fake.calls[0]
    assert audio == b"clip"
    assert options["language"] == "en" and options["vad_filter"] is True
    assert "coronary" in options["initial_prompt"]


def test_silence_gives_empty_text(monkeypatch):
    monkeypatch.setattr(speech, "get_model", lambda: FakeWhisper())
    assert post(b"clip").json() == {"text": ""}


def test_rejects_bad_or_empty_or_huge_audio(monkeypatch):
    monkeypatch.setattr(speech, "get_model", lambda: FakeWhisper("never"))
    assert post("not base64!").status_code == 422
    assert post(b"").status_code == 422
    assert post(b"x" * (speech.MAX_AUDIO_BYTES + 1)).status_code == 413


def test_a_clip_whisper_cannot_read_is_a_422(monkeypatch):
    class Broken:
        def transcribe(self, audio, **options):
            raise ValueError("Invalid data found when processing input")

    monkeypatch.setattr(speech, "get_model", lambda: Broken())
    response = post(b"clip")
    assert response.status_code == 422
    assert "couldn't read the recording" in response.json()["detail"]
