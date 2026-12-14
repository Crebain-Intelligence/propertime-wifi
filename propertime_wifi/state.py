from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Session:
    mode: str
    # Epoch seconds for the current transition, or last input during a return trip.
    since: float


@dataclass(frozen=True)
class DayState:
    work_date: str
    entry_time: Optional[str]
    entry_at: Optional[str]
    active_entry_time: Optional[str]
    latest_exit_time: Optional[str]
    latest_exit_at: Optional[str]
    session: Session = Session("idle", 0)


class StateStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS daily_state (
                work_date TEXT PRIMARY KEY,
                entry_time TEXT,
                entry_at TEXT,
                active_entry_time TEXT,
                latest_exit_time TEXT,
                latest_exit_at TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS work_session (
                work_date TEXT PRIMARY KEY,
                mode TEXT NOT NULL,
                since REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                level TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS handled_starts (request TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS entry_attempts (work_date TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS interval_entry_attempts (
                work_date TEXT NOT NULL,
                after_exit_time TEXT NOT NULL,
                PRIMARY KEY (work_date, after_exit_time)
            );
            """
        )
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(daily_state)")
        }
        if "active_entry_time" not in columns:
            self.connection.execute(
                "ALTER TABLE daily_state ADD COLUMN active_entry_time TEXT"
            )
        self.connection.execute(
            """UPDATE daily_state SET active_entry_time = entry_time
               WHERE active_entry_time IS NULL AND entry_time IS NOT NULL"""
        )
        self.connection.commit()

    def _write_session(self, work_date: str, session: Optional[Session]) -> None:
        if session is not None:
            self.connection.execute(
                "INSERT OR REPLACE INTO work_session VALUES (?, ?, ?)",
                (work_date, session.mode, session.since),
            )

    def change_session(self, day: DayState, session: Session) -> None:
        # Do not overwrite a manual action that won a race with a service poll.
        with self.connection:
            self.connection.execute(
                """INSERT INTO work_session VALUES (?, ?, ?)
                   ON CONFLICT(work_date) DO UPDATE SET mode = excluded.mode, since = excluded.since
                   WHERE mode = ? AND since = ?""",
                (day.work_date, session.mode, session.since, day.session.mode, day.session.since),
            )

    def get_day(self, work_date: str) -> DayState:
        row = self.connection.execute(
            """SELECT d.*, s.mode, s.since FROM (SELECT ? AS day) AS dates
               LEFT JOIN daily_state d ON d.work_date = dates.day
               LEFT JOIN work_session s ON s.work_date = dates.day""", (work_date,)
        ).fetchone()
        # Legacy entries were created by the office-only scheduler.
        mode = row["mode"] or ("office" if row["entry_time"] else "idle")
        return DayState(
            work_date,
            row["entry_time"],
            row["entry_at"],
            row["active_entry_time"],
            row["latest_exit_time"],
            row["latest_exit_at"],
            Session(mode, row["since"] or 0),
        )

    def record_entry(self, work_date: str, entry_time: str, now: datetime,
                     session: Optional[Session] = None) -> None:
        stamp = now.isoformat()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO daily_state(work_date, entry_time, entry_at, active_entry_time, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(work_date) DO UPDATE SET
                    entry_time = excluded.entry_time,
                    entry_at = excluded.entry_at,
                    active_entry_time = excluded.active_entry_time,
                    updated_at = excluded.updated_at
                """,
                (work_date, entry_time, stamp, entry_time, stamp),
            )
            self._write_session(work_date, session)

    def start_pending(self, request: str, work_date: str) -> bool:
        if not request or not request.startswith(work_date + "/"):
            return False
        handled = self.connection.execute(
            "SELECT 1 FROM handled_starts WHERE request = ?", (request,)
        ).fetchone()
        return handled is None

    def _claim_start(self, request: str) -> bool:
        return self.connection.execute(
            "INSERT OR IGNORE INTO handled_starts VALUES (?)", (request,)
        ).rowcount == 1

    def finish_start(self, request: str) -> None:
        with self.connection:
            self._claim_start(request)

    def reserve_entry(self, work_date: str, pending: Optional[Session] = None, *, start_request: str = "") -> bool:
        # Commit the request and punch reservation together before the browser click.
        with self.connection:
            if start_request and not self._claim_start(start_request):
                return False
            result = self.connection.execute(
                """INSERT OR IGNORE INTO entry_attempts (work_date)
                   SELECT ? WHERE NOT EXISTS (
                       SELECT 1 FROM daily_state WHERE work_date = ?
                       AND (entry_time IS NOT NULL OR latest_exit_time IS NOT NULL)
                   )""",
                (work_date, work_date),
            )
            if result.rowcount == 1:
                self._write_session(work_date, pending)
        return result.rowcount == 1

    def reserve_additional_entry(self, work_date: str, after_exit_time: str, pending: Optional[Session] = None, *, start_request: str = "") -> bool:
        with self.connection:
            if start_request and not self._claim_start(start_request):
                return False
            result = self.connection.execute(
                "INSERT OR IGNORE INTO interval_entry_attempts VALUES (?, ?)",
                (work_date, after_exit_time),
            )
            if result.rowcount == 1:
                self._write_session(work_date, pending)
        return result.rowcount == 1

    def record_active_entry(self, work_date: str, entry_time: str, now: datetime,
                            session: Optional[Session] = None, *, exit_time: Optional[str] = None) -> None:
        # Switch the displayed pair together and discard the old interval’s refresh timer.
        stamp = now.isoformat()
        with self.connection:
            self.connection.execute(
                """
                UPDATE daily_state SET entry_at = ?, active_entry_time = ?,
                    latest_exit_time = ?, latest_exit_at = NULL, updated_at = ?
                WHERE work_date = ?
                """,
                (stamp, entry_time, exit_time, stamp, work_date),
            )
            self._write_session(work_date, session)

    def observe_exit(self, work_date: str, exit_time: Optional[str], now: datetime) -> None:
        # A manual punch updates the dashboard without restarting the refresh timer.
        with self.connection:
            self.connection.execute(
                "UPDATE daily_state SET latest_exit_time = ?, updated_at = ? WHERE work_date = ?",
                (exit_time, now.isoformat(), work_date),
            )

    def record_exit(self, work_date: str, exit_time: str, now: datetime,
                    session: Optional[Session] = None) -> None:
        stamp = now.isoformat()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO daily_state(work_date, latest_exit_time, latest_exit_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(work_date) DO UPDATE SET
                    latest_exit_time = excluded.latest_exit_time,
                    latest_exit_at = excluded.latest_exit_at,
                    updated_at = excluded.updated_at
                """,
                (work_date, exit_time, stamp, stamp),
            )
            self._write_session(work_date, session)

    def log(self, level: str, action: str, details: object, now: datetime) -> None:
        self.connection.execute(
            "INSERT INTO event_log(created_at, level, action, details) VALUES (?, ?, ?, ?)",
            (now.isoformat(), level, action, json.dumps(details, ensure_ascii=False)),
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

