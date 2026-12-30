"""SQLite storage for applications and the email events behind them."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path

from .models import Application, Classification, Email, Stage, utcnow

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL,
    company_key TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    role_key TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    first_response_at TEXT,
    thread_id TEXT,
    last_message_id_header TEXT,
    last_sender TEXT,
    last_subject TEXT,
    next_step TEXT,
    deadline TEXT,
    followup_drafted_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    message_id TEXT NOT NULL,
    at TEXT NOT NULL,
    stage TEXT NOT NULL,
    subject TEXT
);
CREATE TABLE IF NOT EXISTS processed (
    message_id TEXT PRIMARY KEY,
    relevant INTEGER NOT NULL,
    processed_at TEXT NOT NULL
);
"""

_SUFFIXES = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|company|group|lp|llp)\b\.?", re.I)


def normalize(text: str | None) -> str:
    """Key used to match the same company or role across emails."""
    if not text:
        return ""
    text = _SUFFIXES.sub("", text.lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


class Store:
    def __init__(self, path: str | Path = "tracker.db"):
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # --- processed-message bookkeeping -------------------------------------------------

    def is_processed(self, message_id: str) -> bool:
        row = self.db.execute("SELECT 1 FROM processed WHERE message_id = ?", (message_id,))
        return row.fetchone() is not None

    def mark_processed(self, message_id: str, relevant: bool) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO processed VALUES (?, ?, ?)",
            (message_id, int(relevant), utcnow().isoformat()),
        )
        self.db.commit()

    # --- applications ------------------------------------------------------------------

    def _find(self, company_key: str, role_key: str) -> sqlite3.Row | None:
        rows = self.db.execute(
            "SELECT * FROM applications WHERE company_key = ?", (company_key,)
        ).fetchall()
        exact = [r for r in rows if r["role_key"] == role_key]
        if exact:
            return exact[0]
        # A later email often names only the company ("Your Citadel interview").
        # Attach it when there's exactly one application there, or when one side has no role.
        if len(rows) == 1 and (not role_key or not rows[0]["role_key"]):
            return rows[0]
        if not role_key:
            open_rows = [r for r in rows if not Stage(r["stage"]).is_closed]
            if len(open_rows) == 1:
                return open_rows[0]
        return None

    def record(self, email: Email, c: Classification) -> int | None:
        """Apply one classified email. Returns the application id, or None if skipped."""
        if not c.is_application_update or not c.company or not c.stage:
            return None
        company_key, role_key = normalize(c.company), normalize(c.role)
        at = email.date.isoformat()
        row = self._find(company_key, role_key)

        if row is None:
            cur = self.db.execute(
                """INSERT INTO applications (company, company_key, role, role_key, stage,
                   applied_at, updated_at, first_response_at, thread_id,
                   last_message_id_header, last_sender, last_subject, next_step, deadline)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    c.company,
                    company_key,
                    c.role or "",
                    role_key,
                    c.stage.value,
                    at,
                    at,
                    None if c.stage == Stage.APPLIED else at,
                    email.thread_id,
                    email.message_id_header,
                    email.sender,
                    email.subject,
                    c.next_step,
                    c.deadline,
                ),
            )
            app_id = cur.lastrowid
        else:
            app_id = row["id"]
            current = Stage(row["stage"])
            new_stage = current
            # Move forward only. A closed application stays closed.
            if not current.is_closed and c.stage.rank > current.rank:
                new_stage = c.stage
            first_response = row["first_response_at"]
            if first_response is None and c.stage != Stage.APPLIED:
                first_response = at
            applied_at = min(row["applied_at"], at)
            self.db.execute(
                """UPDATE applications SET stage = ?, updated_at = MAX(updated_at, ?),
                   applied_at = ?, first_response_at = ?, role = CASE WHEN role = '' THEN ?
                   ELSE role END, role_key = CASE WHEN role_key = '' THEN ? ELSE role_key END,
                   next_step = COALESCE(?, next_step), deadline = COALESCE(?, deadline),
                   last_message_id_header = ?, last_sender = ?, last_subject = ?,
                   thread_id = COALESCE(thread_id, ?)
                   WHERE id = ?""",
                (
                    new_stage.value,
                    at,
                    applied_at,
                    first_response,
                    c.role or "",
                    role_key,
                    c.next_step,
                    c.deadline,
                    email.message_id_header,
                    email.sender,
                    email.subject,
                    email.thread_id,
                    app_id,
                ),
            )

        self.db.execute(
            "INSERT INTO events (application_id, message_id, at, stage, subject) "
            "VALUES (?, ?, ?, ?, ?)",
            (app_id, email.id, at, c.stage.value, email.subject),
        )
        self.db.commit()
        return app_id

    def mark_followup_drafted(self, app_id: int, when: datetime | None = None) -> None:
        when = when or utcnow()
        self.db.execute(
            "UPDATE applications SET followup_drafted_at = ? WHERE id = ?",
            (when.isoformat(), app_id),
        )
        self.db.commit()

    def message_id_header(self, app_id: int) -> str | None:
        row = self.db.execute(
            "SELECT last_message_id_header FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        return row[0] if row else None

    def applications(self) -> list[Application]:
        rows = self.db.execute("SELECT * FROM applications ORDER BY updated_at DESC").fetchall()
        apps = []
        for r in rows:
            events = [
                (datetime.fromisoformat(e["at"]), Stage(e["stage"]))
                for e in self.db.execute(
                    "SELECT at, stage FROM events WHERE application_id = ? ORDER BY at",
                    (r["id"],),
                )
            ]
            apps.append(
                Application(
                    id=r["id"],
                    company=r["company"],
                    role=r["role"],
                    stage=Stage(r["stage"]),
                    applied_at=datetime.fromisoformat(r["applied_at"]),
                    updated_at=datetime.fromisoformat(r["updated_at"]),
                    first_response_at=_dt(r["first_response_at"]),
                    thread_id=r["thread_id"],
                    last_sender=r["last_sender"],
                    last_subject=r["last_subject"],
                    next_step=r["next_step"],
                    deadline=r["deadline"],
                    followup_drafted_at=_dt(r["followup_drafted_at"]),
                    events=events,
                )
            )
        return apps


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
