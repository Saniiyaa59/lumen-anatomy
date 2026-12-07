"""Speech to text for the chat's microphone button, with Whisper run locally (faster-whisper).

The browser records a short clip (webm/opus in Chrome and Firefox, mp4 in Safari) and
sends it base64-encoded; faster-whisper decodes any of them itself. The model is loaded
on the first request, not at start-up: the first time, it is downloaded (about 500 MB
for "small") and that request takes a while. Its size is WHISPER_MODEL in .env.
"""

import base64
import binascii
import io
import threading
from typing import Any, Protocol

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import settings

router = APIRouter(prefix="/api/speech")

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
