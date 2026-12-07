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


# ---- The tutor's voice ----

import io as _io  # noqa: E402
import wave as _wave  # noqa: E402

import numpy as np  # noqa: E402


class FakeKokoro:
    def __init__(self):
        self.calls = []

    def create(self, text, voice, speed, lang):
        self.calls.append((text, voice, speed, lang))
        return np.array([0.0, 0.5, -0.5, 2.0], dtype=np.float32), 24000


def test_speak_returns_a_wav_in_the_voice_asked_for(monkeypatch):
    fake = FakeKokoro()
    monkeypatch.setattr(speech, "get_kokoro", lambda: fake)
    response = client.post("/api/speech/speak", json={"text": " The aorta. ", "voice": "bf_emma", "speed": 0.9})
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert fake.calls == [("The aorta.", "bf_emma", 0.9, "en-gb")]
    with _wave.open(_io.BytesIO(response.content)) as clip:
        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate(), clip.getnframes()) == (1, 2, 24000, 4)
        frames = np.frombuffer(clip.readframes(4), dtype="<i2")
    assert list(frames) == [0, 16383, -16383, 32767]  # loud samples are clipped, not wrapped


def test_speak_refuses_unknown_voices_and_bad_text(monkeypatch):
    monkeypatch.setattr(speech, "get_kokoro", lambda: FakeKokoro())
    assert client.post("/api/speech/speak", json={"text": "Hi", "voice": "am_santa"}).status_code == 422
    assert client.post("/api/speech/speak", json={"text": "   "}).status_code == 422
    assert client.post("/api/speech/speak", json={"text": "x" * (speech.MAX_SPEAK_CHARS + 1)}).status_code == 422
    assert client.post("/api/speech/speak", json={"text": "Hi", "speed": 3}).status_code == 422


def test_voices_lists_the_curated_english_voices_best_first(monkeypatch):
    monkeypatch.setattr(speech, "kokoro_installed", lambda: True)
    reply = client.get("/api/speech/voices").json()
    assert reply["available"] is True and reply["default"] == "af_heart"
    assert reply["voices"][0] == {"id": "af_heart", "label": "Heart · US female"}
    monkeypatch.setattr(speech, "kokoro_installed", lambda: False)
    assert client.get("/api/speech/voices").json()["voices"] == []
