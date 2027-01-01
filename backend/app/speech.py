"""Speech for the chat, both run locally on the backend: what the student says, with
Whisper (faster-whisper), and the tutor's voice, with Kokoro (kokoro-onnx).

Speech to text (/api/speech/transcribe): the browser records a short clip (webm/opus
in Chrome and Firefox, mp4 in Safari) and sends it base64-encoded; faster-whisper
decodes any of them itself. The model is loaded on the first request, not at start-up:
the first time, it is downloaded (about 500 MB for "small") and that request takes a while.
Its size is WHISPER_MODEL in .env.

Text to speech (/api/speech/speak): Kokoro, an 82M-parameter neural voice, run with
onnxruntime on the CPU; a sentence takes about half a second. Its two model files
(about 350 MB) are downloaded into KOKORO_DIR on first use. The app asks for a sentence
at a time, so the first one plays while the next is made.
"""

import base64
import binascii
import importlib.util
import io
import logging
import threading
import urllib.request
import wave
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.config import settings

router = APIRouter(prefix="/api/speech")
log = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # about ten minutes of opus; a question is a few seconds

# Whisper spells better when it is told what it is listening to.
PROMPT = (
    "A student asks an anatomy tutor about the heart: the aorta, pulmonary trunk, coronary arteries, "
    "left anterior descending artery, circumflex artery, atrium, ventricle, mitral valve, vena cava."
)


class Transcriber(Protocol):
    def transcribe(self, audio: Any, **options: Any) -> tuple[Any, Any]: ...


_model: Transcriber | None = None
_lock = threading.Lock()


def get_model() -> Transcriber:
    """The Whisper model, loaded once. On the CPU with int8 weights, which is fast enough for short questions."""
    global _model
    with _lock:
        if _model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as error:  # pragma: no cover - only without the dependency
                raise HTTPException(status_code=503, detail="speech to text is not installed (pip install faster-whisper)") from error
            _model = WhisperModel(settings.whisper_model, device="cpu", compute_type="int8")
        return _model


def transcribe(audio: bytes, model: Transcriber | None = None) -> str:
    """What was said in the clip, as one line of text; empty if nothing was."""
    segments, _info = (model or get_model()).transcribe(
        io.BytesIO(audio),
        language="en",
        initial_prompt=PROMPT,
        vad_filter=True,  # skip the silence before and after, so it doesn't invent words for it
        beam_size=5,
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


class TranscribeRequest(BaseModel):
    audio: str  # base64
    mime: str | None = None  # what the browser recorded, for the logs only; Whisper reads the container itself


class TranscribeResponse(BaseModel):
    text: str


@router.post("/transcribe")
def transcribe_clip(body: TranscribeRequest) -> TranscribeResponse:
    try:
        audio = base64.b64decode(body.audio, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="audio is not valid base64") from None
    if not audio:
        raise HTTPException(status_code=422, detail="audio is empty")
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail=f"audio is larger than {MAX_AUDIO_BYTES // (1024 * 1024)} MB")
    try:
        text = transcribe(audio)
    except HTTPException:
        raise
    except Exception as error:  # a clip PyAV can't decode, mostly
        raise HTTPException(status_code=422, detail=f"couldn't read the recording: {error}") from error
    return TranscribeResponse(text=text)


# ---- The tutor's voice: Kokoro ----

KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
MAX_SPEAK_CHARS = 1000  # the app sends a sentence at a time

# The English voices worth offering, best first (Kokoro's own quality grades), with the language each speaks.
VOICES: dict[str, tuple[str, str]] = {
    "af_heart": ("Heart · US female", "en-us"),
    "af_bella": ("Bella · US female", "en-us"),
    "af_nicole": ("Nicole · US female, soft", "en-us"),
    "af_aoede": ("Aoede · US female", "en-us"),
    "af_kore": ("Kore · US female", "en-us"),
    "af_sarah": ("Sarah · US female", "en-us"),
    "am_michael": ("Michael · US male", "en-us"),
    "am_fenrir": ("Fenrir · US male", "en-us"),
    "am_puck": ("Puck · US male", "en-us"),
    "bf_emma": ("Emma · UK female", "en-gb"),
    "bm_george": ("George · UK male", "en-gb"),
    "bm_fable": ("Fable · UK male", "en-gb"),
}
DEFAULT_VOICE = "af_heart"


class Synthesizer(Protocol):
    def create(self, text: str, voice: str, speed: float, lang: str) -> tuple[np.ndarray, int]: ...


_kokoro: Synthesizer | None = None
_kokoro_lock = threading.Lock()


def kokoro_installed() -> bool:
    try:
        import kokoro_onnx  # noqa: F401
    except ImportError:
        return False
    return True


def whisper_installed() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _download(folder: Path) -> None:
    """Fetch Kokoro's model files once, each to a temporary name first so a broken download isn't kept."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in KOKORO_FILES:
        target = folder / name
        if target.exists():
            continue
        log.info("downloading %s for the tutor's voice", name)
        partial = target.with_suffix(target.suffix + ".part")
        urllib.request.urlretrieve(f"{KOKORO_RELEASE}/{name}", partial)
        partial.rename(target)


def get_kokoro() -> Synthesizer:
    global _kokoro
    with _kokoro_lock:
        if _kokoro is None:
            if not kokoro_installed():
                raise HTTPException(status_code=503, detail="the tutor's voice is not installed (pip install kokoro-onnx)")
            from kokoro_onnx import Kokoro

            folder = settings.kokoro_dir
            try:
                _download(folder)
            except OSError as error:
                raise HTTPException(status_code=503, detail=f"couldn't download the voice model: {error}") from error
            _kokoro = Kokoro(str(folder / KOKORO_FILES[0]), str(folder / KOKORO_FILES[1]))
        return _kokoro


def to_wav(samples: np.ndarray, rate: int) -> bytes:
    """16-bit mono WAV, which every browser plays."""
    pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())
    return buffer.getvalue()


def synthesize(text: str, voice: str = DEFAULT_VOICE, speed: float = 1.0, model: Synthesizer | None = None) -> bytes:
    samples, rate = (model or get_kokoro()).create(text, voice=voice, speed=speed, lang=VOICES[voice][1])
    return to_wav(samples, rate)


class Voice(BaseModel):
    id: str
    label: str


class VoicesResponse(BaseModel):
    available: bool  # kokoro-onnx is installed; its model files may still have to be downloaded
    default: str
    voices: list[Voice]
    microphone: bool  # faster-whisper is installed, so the chat can be spoken to


@router.get("/voices")
def voices() -> VoicesResponse:
    available = kokoro_installed()
    return VoicesResponse(
        available=available,
        default=DEFAULT_VOICE,
        voices=[Voice(id=key, label=label) for key, (label, _lang) in VOICES.items()] if available else [],
        microphone=whisper_installed(),
    )


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_SPEAK_CHARS)
    voice: str = DEFAULT_VOICE
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


@router.post("/speak", response_class=Response, responses={200: {"content": {"audio/wav": {}}}})
def speak(body: SpeakRequest) -> Response:
    if body.voice not in VOICES:
        raise HTTPException(status_code=422, detail=f"unknown voice {body.voice!r}")
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="text is empty")
    try:
        audio = synthesize(body.text.strip(), body.voice, body.speed)
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"couldn't make the speech: {error}") from error
    return Response(content=audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})
