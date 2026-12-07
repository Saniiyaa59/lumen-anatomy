"""Settings loaded from the repo-root .env file (see .env.example)."""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # An empty line in .env (SESSION_DAYS=, as .env.example has) means the default, not "".
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore", env_ignore_empty=True)

    frontend_origin: str = "http://localhost:5173"
    registry_path: Path = REPO_ROOT / "assets" / "structures.json"

    # Where a study session's parts come from. "sample" is free; "agent" calls Claude and costs money per session.
    session_source: Literal["sample", "agent"] = "sample"
    anthropic_api_key: str | None = None
    llm_model: str = ""  # empty means the default in app/llm.py
    llm_effort: str = ""  # low, medium, high, xhigh or max; empty means high
    # Whether the agent is taught `kit`, the tested helpers for code animations (app/animation_guide.py).
    # Off gives it the guide from before them, with `lumen` alone, to compare the two (evaluation/animations.py).
    animation_kit: bool = True

    # Where study sessions are saved, so they survive a restart, and how many days an untouched one is kept.
    sessions_db: Path = REPO_ROOT / "data" / "lumen.db"
    session_days: float = 30
    # How many days the tutor keeps what it remembers about a student (learners.py) after their last session.
    learner_days: float = 180

    # Whisper model for the chat's microphone (app/speech.py): tiny, base, small, medium or large-v3.
    whisper_model: str = "small"
    # The tutor's voice (app/speech.py): where Kokoro's model files are kept, downloaded there on first use.
    kokoro_dir: Path = REPO_ROOT / "data" / "kokoro"


settings = Settings()
