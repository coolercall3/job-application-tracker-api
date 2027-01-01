"""SQLite repository: parameterized SQL and atomic status history updates."""

from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.models import ALLOWED_TRANSITIONS, Status


class NotFoundError(Exception):
    """No application has the supplied identifier."""


class InvalidTransitionError(Exception):
    """A proposed lifecycle transition violates the finite state machine."""


STATUSES_SQL = ", ".join(f"'{status.value}'" for status in Status)


class Repository:
    def __init__(self, database_path: Path | str):
        self.database_path = Path(database_path)

    @contextmanager
    def connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        # One connection per request/operation avoids thread-sharing pitfalls.
        connection = sqlite3.connect(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            # Reserve the write lock before reading mutable state; readers get a
            # consistent snapshot for pagination and multi-query responses.
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection(write=True) as connection:
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS applications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company TEXT NOT NULL CHECK(length(trim(company)) BETWEEN 1 AND 120),
                    role TEXT NOT NULL CHECK(length(trim(role)) BETWEEN 1 AND 120),
                    location TEXT,
                    notes TEXT,
                    status TEXT NOT NULL CHECK(status IN ({STATUSES_SQL})),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            connection.execute(f"""
                CREATE TABLE IF NOT EXISTS status_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
                    previous_status TEXT CHECK(previous_status IS NULL OR previous_status IN ({STATUSES_SQL})),
                    new_status TEXT NOT NULL CHECK(new_status IN ({STATUSES_SQL})),
                    changed_at TEXT NOT NULL
                )
            """)
            connection.execute("CREATE INDEX IF NOT EXISTS idx_app_status ON applications(status)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_events_app ON status_events(application_id, id)")

    @staticmethod
    def timestamp() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="microseconds")

    @staticmethod
    def _get(connection: sqlite3.Connection, application_id: int) -> dict:
        row = connection.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"Application {application_id} not found")
        return dict(row)

    def create(self, data: dict) -> dict:
        now = self.timestamp()
        with self.connection(write=True) as connection:
            result = connection.execute(
                """INSERT INTO applications(company, role, location, notes, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (data["company"], data["role"], data.get("location"), data.get("notes"), Status.SAVED.value, now, now),
            )
            application_id = result.lastrowid
            connection.execute(
                "INSERT INTO status_events(application_id, previous_status, new_status, changed_at) VALUES (?, NULL, ?, ?)",
                (application_id, Status.SAVED.value, now),
            )
            return self._get(connection, application_id)

    def get(self, application_id: int) -> dict:
        with self.connection() as connection:
            return self._get(connection, application_id)

    def list(self, status: Status | None, company: str | None, query: str | None, limit: int, offset: int) -> dict:
        clauses: list[str] = []
        params: list[str | int] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if company:
            clauses.append("instr(lower(company), lower(?)) > 0")
            params.append(company)
        if query:
            # instr treats %, _ and quotes literally instead of as SQL wildcard syntax.
            clauses.append("(instr(lower(company), lower(?)) > 0 OR instr(lower(role), lower(?)) > 0)")
            params.extend([query, query])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.connection() as connection:
            total = connection.execute("SELECT COUNT(*) FROM applications" + where, params).fetchone()[0]
            rows = connection.execute(
                "SELECT * FROM applications" + where + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
            return {"items": [dict(row) for row in rows], "total": total, "offset": offset, "limit": limit}

    def summary(self) -> dict:
        # One aggregate query gives the current status of every application.
        with self.connection() as connection:
            counts = {status.value: 0 for status in Status}
            for row in connection.execute("SELECT status, COUNT(*) AS count FROM applications GROUP BY status"):
                counts[row["status"]] = row["count"]
            return {"total": sum(counts.values()), "by_status": counts}

    def update(self, application_id: int, data: dict) -> dict:
        # Only schema-controlled column names can be interpolated in this query.
        updates = {name: value for name, value in data.items() if name in {"company", "role", "location", "notes"}}
        with self.connection(write=True) as connection:
            existing = self._get(connection, application_id)
            if not updates:
                return existing
            changes = {name: value for name, value in updates.items() if existing[name] != value}
            if not changes:
                return existing
            assignments = ", ".join(f"{name} = ?" for name in changes)
            connection.execute(
                f"UPDATE applications SET {assignments}, updated_at = ? WHERE id = ?",
                [*changes.values(), self.timestamp(), application_id],
            )
            return self._get(connection, application_id)

    def transition(self, application_id: int, next_status: Status) -> dict:
        with self.connection(write=True) as connection:
            existing = self._get(connection, application_id)
            previous = Status(existing["status"])
            if previous == next_status:
                return existing  # Retrying an already-applied status is idempotent.
            if next_status not in ALLOWED_TRANSITIONS[previous]:
                raise InvalidTransitionError(f"Cannot move from {previous.value} to {next_status.value}")
            now = self.timestamp()
            connection.execute("UPDATE applications SET status = ?, updated_at = ? WHERE id = ?", (next_status.value, now, application_id))
            connection.execute(
                "INSERT INTO status_events(application_id, previous_status, new_status, changed_at) VALUES (?, ?, ?, ?)",
                (application_id, previous.value, next_status.value, now),
            )
            return self._get(connection, application_id)

    def history(self, application_id: int) -> list[dict]:
        with self.connection() as connection:
            self._get(connection, application_id)
            rows = connection.execute("SELECT * FROM status_events WHERE application_id = ? ORDER BY id", (application_id,)).fetchall()
            return [dict(row) for row in rows]

    def delete(self, application_id: int) -> None:
        with self.connection(write=True) as connection:
            self._get(connection, application_id)
            connection.execute("DELETE FROM applications WHERE id = ?", (application_id,))
