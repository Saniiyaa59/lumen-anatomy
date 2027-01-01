"""Settings loaded from the repo-root .env file (see .env.example)."""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # An empty line in .env (SESSION_DAYS=, as .env.example has) means the default, not "".
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore", env_ignore_empty=True)

    frontend_origin: str = "http://localhost:5173"
    # The built frontend (frontend/dist), for the backend to serve itself when deployed. Empty: Vite serves it.
    site_dir: Path | None = None
    # A copy on the internet (app/access.py): the password visitors share, whether the app may run the agent without
    # one, and about how many dollars a day may go on Claude (0 is no limit).
    access_password: str | None = None
    require_password: bool = False
    daily_budget_usd: float = 0
    registry_path: Path = REPO_ROOT / "assets" / "structures.json"

    # Where a study session's parts come from. "sample" is free; "agent" calls Claude and costs money per session.
    session_source: Literal["sample", "agent"] = "sample"
    anthropic_api_key: str | None = None
    llm_model: str = ""  # empty means the default in app/llm.py
    llm_effort: str = ""  # low, medium, high, xhigh or max; empty means high
    # Whether the agent is taught `kit`, the tested helpers for code animations (app/animation_guide.py).
    # Off gives it the guide from before them, with `lumen` alone, to compare the two (evaluation/animations.py).
    animation_kit: bool = True
    # Whether the agent keeps and reuses skills: functions it wrote for one code animation and saved for the next
    # (app/skills.py). With it on, the agent is not taught `kit`, whatever ANIMATION_KIT says: it builds its own.
    animation_skills: bool = False
    # How many strikes retire a saved skill, with nobody's say-so (app/skills.py). A strike is a failure the skill
    # is to blame for: it threw in a student's browser, or the agent gave up calling it. 0 never retires one.
    skill_retire_after: int = 2
    # Whether a code animation that passed every other check is read by a critic before it is accepted: a request to
    # Claude of its own, given only the notes and a written record of what the code did (app/critic.py).
    animation_critic: bool = False
    critic_model: str = ""  # empty means the agent's own model
    # How many times one animation may be sent back to be fixed on the critic's word. After that it is shown as it is.
    critic_send_backs: int = 1
    # Where the skills and the log of what happened to them are kept.
    skills_dir: Path = REPO_ROOT / "data" / "skills"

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
