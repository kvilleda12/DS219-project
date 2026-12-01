import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .schemas import Note

PROCESSING_LEASE = timedelta(minutes=5)
SESSION_FIELDS = "id, transcript, started_at, ended_at, timezone, status, error_message"
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    transcript TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    timezone TEXT,
    status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    error_message TEXT,
    attempt INTEGER NOT NULL,
    processing_since TEXT
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    tags TEXT NOT NULL,
    source_excerpt TEXT NOT NULL,
    latex TEXT,
    time_phrase TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (session_id, position)
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path)) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys = ON")
            with database:
                yield database

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as database:
            database.executescript(SCHEMA)

    def submit(
        self,
        session_id: str,
        transcript: str,
        timezone: str | None,
        capture_period: tuple[str, str] | None = None,
    ):
        now = datetime.now(UTC).isoformat()
        started_at, ended_at = capture_period or (now, now)
        with self.connection() as database:
            inserted = database.execute(
                """INSERT INTO sessions
                   (id, transcript, started_at, ended_at, timezone, status, attempt, processing_since)
                   VALUES (?, ?, ?, ?, ?, 'processing', 1, ?)
                   ON CONFLICT(id) DO NOTHING""",
                (session_id, transcript, started_at, ended_at, timezone, now),
            ).rowcount
            session = self._get_session(database, session_id)
        return dict(session), 1 if inserted else None

    def claim_retry(self, session_id: str):
        now = datetime.now(UTC)
        with self.connection() as database:
            row = database.execute(
                """UPDATE sessions
                   SET status = 'processing', error_message = NULL,
                       attempt = attempt + 1, processing_since = ?
                   WHERE id = ? AND (
                       status IN ('pending', 'failed') OR
                       (status = 'processing' AND processing_since <= ?)
                   )
                   RETURNING attempt""",
                (now.isoformat(), session_id, (now - PROCESSING_LEASE).isoformat()),
            ).fetchone()
            session = self._get_session(database, session_id)
        return (dict(session) if session else None), (row["attempt"] if row else None)

    def finish(
        self, session_id: str, attempt: int, notes: list[Note], error_message: str | None
    ) -> bool:
        now = datetime.now(UTC).isoformat()
        with self.connection() as database:
            # An expired attempt can return after its replacement has started.
            updated = database.execute(
                """UPDATE sessions
                   SET status = ?, error_message = ?, processing_since = NULL
                   WHERE id = ? AND status = 'processing' AND attempt = ?""",
                ("failed" if error_message else "completed", error_message, session_id, attempt),
            ).rowcount
            if not updated:
                return False
            database.executemany(
                """INSERT INTO notes
                   (session_id, position, title, description, category, tags, source_excerpt,
                    latex, time_phrase, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        session_id, position, note["title"], note["description"], note["category"],
                        json.dumps(note["tags"], ensure_ascii=False), note["source_excerpt"],
                        note["latex"], note["time_phrase"], now, now,
                    )
                    for position, note in enumerate(notes)
                ],
            )
        return True

    @staticmethod
    def _get_session(database: sqlite3.Connection, session_id: str):
        return database.execute(
            f"SELECT {SESSION_FIELDS} FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()

    def get_session(self, session_id: str):
        with self.connection() as database:
            row = self._get_session(database, session_id)
        return dict(row) if row else None

    def unfinished_sessions(self):
        with self.connection() as database:
            return [
                dict(row)
                for row in database.execute(
                    f"""SELECT {SESSION_FIELDS} FROM sessions
                        WHERE status != 'completed' ORDER BY ended_at DESC, id"""
                )
            ]

    def list_notes(self):
        with self.connection() as database:
            notes = [
                dict(row)
                for row in database.execute(
                    """SELECT notes.* FROM notes JOIN sessions ON sessions.id = notes.session_id
                       ORDER BY sessions.ended_at DESC, sessions.id, notes.position"""
                )
            ]
        for note in notes:
            note["tags"] = json.loads(note["tags"])
        return notes
