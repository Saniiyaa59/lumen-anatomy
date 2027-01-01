"""Where study sessions are kept between requests and across restarts.

One SQLite file (data/lumen.db by default) with four tables, each holding one row
per id: when it last changed, and everything about it as JSON.

  sessions  one row per session; sessions.py decides what goes in the JSON.
  learners  what the tutor remembers about one browser's student from session
            to session; learners.py decides what goes in the JSON.
  notes     the text of each page of a session's notes, under the session's id.
            Saved once, apart from the session, which is saved after every request.
  spending  about what was spent on Claude each day, under the date (access.py).
            Only kept when DAILY_BUDGET_USD is set.

This module only reads and writes rows. Look inside with:

    sqlite3 data/lumen.db "select id, datetime(updated, 'unixepoch'), length(data) from sessions"
    sqlite3 data/lumen.db "select id, datetime(updated, 'unixepoch'), data from learners"
"""

import json
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import REPO_ROOT, settings


TABLES = ("sessions", "learners", "notes", "spending")


class SessionStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            for table in TABLES:
                db.execute(f"create table if not exists {table} (id text primary key, updated real not null, data text not null)")

    def _connect(self) -> sqlite3.Connection:
        # A connection per call: requests and part builders run on different threads.
        return sqlite3.connect(self.path, timeout=10)

    def save(self, session_id: str, data: dict[str, Any], table: str = "sessions") -> None:
        assert table in TABLES
        with self._connect() as db:
            db.execute(
                f"insert into {table} (id, updated, data) values (?, ?, ?) on conflict(id) do update set updated = excluded.updated, data = excluded.data",
                (session_id, time.time(), json.dumps(data)),
            )

    def load(self, session_id: str, table: str = "sessions") -> dict[str, Any] | None:
        assert table in TABLES
        with self._connect() as db:
            row = db.execute(f"select data from {table} where id = ?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def delete(self, row_id: str, table: str) -> bool:
        """Delete one row. Returns whether there was one."""
        assert table in TABLES
        with self._connect() as db:
            return db.execute(f"delete from {table} where id = ?", (row_id,)).rowcount > 0

    def forget_orphans(self, table: str) -> int:
        """Delete rows whose session is gone. Returns how many were deleted."""
        assert table in TABLES and table != "sessions"
        with self._connect() as db:
            return db.execute(f"delete from {table} where id not in (select id from sessions)").rowcount

    def forget_older_than(self, days: float, table: str = "sessions") -> int:
        """Delete rows untouched for this many days. Returns how many were deleted."""
        assert table in TABLES
        with self._connect() as db:
            return db.execute(f"delete from {table} where updated < ?", (time.time() - days * 86400,)).rowcount


@lru_cache
def get_store() -> SessionStore:
    """The store, opened once. Sessions left alone longer than SESSION_DAYS, and learners left alone longer than LEARNER_DAYS, are cleared when it opens."""
    path = settings.sessions_db
    store = SessionStore(path if path.is_absolute() else REPO_ROOT / path)
    store.forget_older_than(settings.session_days)
    store.forget_orphans("notes")
    store.forget_older_than(settings.learner_days, table="learners")
    return store
