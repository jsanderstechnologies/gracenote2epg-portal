"""SQLite persistence layer for profiles, schedules, and run history."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .settings import get_settings


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Thread-safe SQLite store for portal metadata and run history."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS schedules (
                    profile_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    cron_expr TEXT NOT NULL DEFAULT '0 3 * * *',
                    run_on_startup INTEGER NOT NULL DEFAULT 0,
                    log_level TEXT NOT NULL DEFAULT 'default',
                    refresh_override TEXT NOT NULL DEFAULT '',
                    last_scheduled_at TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (profile_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL,
                    trigger TEXT NOT NULL DEFAULT 'manual',
                    status TEXT NOT NULL DEFAULT 'running',
                    command TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    duration_seconds REAL,
                    exit_code INTEGER,
                    stations_count INTEGER,
                    episodes_count INTEGER,
                    guide_downloaded INTEGER,
                    guide_cached INTEGER,
                    guide_failed INTEGER,
                    series_downloaded INTEGER,
                    series_cached INTEGER,
                    series_failed INTEGER,
                    network_requests INTEGER,
                    rate_limited INTEGER,
                    error_message TEXT,
                    log_output TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (profile_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_runs_profile_started
                    ON runs(profile_id, started_at DESC);
                """
            )
            # Mark any orphaned 'running' rows from an abrupt container stop as failed
            conn.execute(
                """
                UPDATE runs
                SET status = 'interrupted',
                    finished_at = COALESCE(finished_at, ?),
                    error_message = COALESCE(error_message, 'Container restarted while run was in progress')
                WHERE status = 'running'
                """,
                (utc_now_iso(),),
            )

    # ----- Profiles -----

    def list_profiles(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, name, description, created_at, updated_at FROM profiles ORDER BY CASE WHEN id = 'default' THEN 0 ELSE 1 END, id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, name, description, created_at, updated_at FROM profiles WHERE id = ?",
                (profile_id,),
            ).fetchone()
            return dict(row) if row else None

    def create_profile(
        self,
        profile_id: str,
        name: str,
        description: str = "",
        default_cron: str = "0 3 * * *",
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO profiles (id, name, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (profile_id, name, description, now, now),
            )
            conn.execute(
                """
                INSERT INTO schedules (profile_id, enabled, cron_expr, run_on_startup, log_level, refresh_override, updated_at)
                VALUES (?, 0, ?, 0, 'default', '', ?)
                """,
                (profile_id, default_cron, now),
            )
        return self.get_profile(profile_id)  # type: ignore[return-value]

    def update_profile(self, profile_id: str, name: str, description: str) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                "UPDATE profiles SET name = ?, description = ?, updated_at = ? WHERE id = ?",
                (name, description, now, profile_id),
            )
        return self.get_profile(profile_id)

    def delete_profile(self, profile_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
            return cur.rowcount > 0

    # ----- Schedules -----

    def get_schedule(self, profile_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM schedules WHERE profile_id = ?", (profile_id,)).fetchone()
            if not row:
                return None
            data = dict(row)
            data["enabled"] = bool(data["enabled"])
            data["run_on_startup"] = bool(data["run_on_startup"])
            return data

    def list_schedules(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM schedules ORDER BY profile_id ASC").fetchall()
            out = []
            for row in rows:
                data = dict(row)
                data["enabled"] = bool(data["enabled"])
                data["run_on_startup"] = bool(data["run_on_startup"])
                out.append(data)
            return out

    def upsert_schedule(
        self,
        profile_id: str,
        enabled: bool,
        cron_expr: str,
        run_on_startup: bool,
        log_level: str,
        refresh_override: str,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO schedules (profile_id, enabled, cron_expr, run_on_startup, log_level, refresh_override, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    cron_expr = excluded.cron_expr,
                    run_on_startup = excluded.run_on_startup,
                    log_level = excluded.log_level,
                    refresh_override = excluded.refresh_override,
                    updated_at = excluded.updated_at
                """,
                (
                    profile_id,
                    1 if enabled else 0,
                    cron_expr,
                    1 if run_on_startup else 0,
                    log_level,
                    refresh_override,
                    now,
                ),
            )
        return self.get_schedule(profile_id)  # type: ignore[return-value]

    def mark_schedule_triggered(self, profile_id: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE schedules SET last_scheduled_at = ? WHERE profile_id = ?",
                (utc_now_iso(), profile_id),
            )

    # ----- Runs -----

    def create_run(self, profile_id: str, trigger: str, command: str) -> int:
        now = utc_now_iso()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO runs (profile_id, trigger, status, command, started_at, log_output)
                VALUES (?, ?, 'running', ?, ?, '')
                """,
                (profile_id, trigger, command, now),
            )
            return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        status: str,
        exit_code: Optional[int],
        duration_seconds: float,
        log_output: str,
        stats: Optional[Dict[str, Any]] = None,
        error_message: Optional[str] = None,
    ) -> None:
        st = stats or {}
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = ?,
                    finished_at = ?,
                    duration_seconds = ?,
                    exit_code = ?,
                    stations_count = ?,
                    episodes_count = ?,
                    guide_downloaded = ?,
                    guide_cached = ?,
                    guide_failed = ?,
                    series_downloaded = ?,
                    series_cached = ?,
                    series_failed = ?,
                    network_requests = ?,
                    rate_limited = ?,
                    error_message = ?,
                    log_output = ?
                WHERE id = ?
                """,
                (
                    status,
                    utc_now_iso(),
                    round(duration_seconds, 2),
                    exit_code,
                    st.get("stations_count"),
                    st.get("episodes_count"),
                    st.get("guide_downloaded"),
                    st.get("guide_cached"),
                    st.get("guide_failed"),
                    st.get("series_downloaded"),
                    st.get("series_cached"),
                    st.get("series_failed"),
                    st.get("network_requests"),
                    st.get("rate_limited"),
                    error_message,
                    log_output,
                    run_id,
                ),
            )
            # Prune old history per profile keeping the most recent 100 runs
            row = conn.execute("SELECT profile_id FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row:
                conn.execute(
                    """
                    DELETE FROM runs
                    WHERE profile_id = ?
                      AND id NOT IN (
                          SELECT id FROM runs WHERE profile_id = ? ORDER BY id DESC LIMIT 100
                      )
                    """,
                    (row["profile_id"], row["profile_id"]),
                )

    def list_runs(self, profile_id: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with self._conn() as conn:
            cols = (
                "id, profile_id, trigger, status, command, started_at, finished_at, "
                "duration_seconds, exit_code, stations_count, episodes_count, "
                "guide_downloaded, guide_cached, guide_failed, "
                "series_downloaded, series_cached, series_failed, "
                "network_requests, rate_limited, error_message"
            )
            if profile_id:
                rows = conn.execute(
                    f"SELECT {cols} FROM runs WHERE profile_id = ? ORDER BY id DESC LIMIT ?",
                    (profile_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {cols} FROM runs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_run(self, run_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row else None

    def delete_run(self, run_id: int) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM runs WHERE id = ? AND status != 'running'", (run_id,))
            return cur.rowcount > 0


_db: Optional[Database] = None


def get_db() -> Database:
    global _db
    if _db is None:
        settings = get_settings()
        _db = Database(settings.portal_dir / "portal.db")
    return _db


def reset_db() -> Database:
    global _db
    settings = get_settings()
    _db = Database(settings.portal_dir / "portal.db")
    return _db
