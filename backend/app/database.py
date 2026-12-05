"""SQLite persistence layer for profiles, schedules, and run history."""

from __future__ import annotations

import json
import os
import secrets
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

                CREATE TABLE IF NOT EXISTS m3u_sources (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'upload',
                    url TEXT NOT NULL DEFAULT '',
                    source_config TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    channel_count INTEGER NOT NULL DEFAULT 0,
                    last_refreshed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS m3u_channels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT NOT NULL,
                    channel_key TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    name TEXT NOT NULL DEFAULT '',
                    custom_name TEXT NOT NULL DEFAULT '',
                    tvg_id TEXT NOT NULL DEFAULT '',
                    tvg_name TEXT NOT NULL DEFAULT '',
                    tvg_logo TEXT NOT NULL DEFAULT '',
                    custom_logo TEXT NOT NULL DEFAULT '',
                    tvg_chno TEXT NOT NULL DEFAULT '',
                    custom_chno TEXT NOT NULL DEFAULT '',
                    group_title TEXT NOT NULL DEFAULT '',
                    custom_group TEXT NOT NULL DEFAULT '',
                    stream_url TEXT NOT NULL,
                    extra_lines TEXT NOT NULL DEFAULT '[]',
                    epg_profile_id TEXT,
                    epg_channel_id TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    UNIQUE(source_id, channel_key),
                    FOREIGN KEY (source_id) REFERENCES m3u_sources(id) ON DELETE CASCADE,
                    FOREIGN KEY (epg_profile_id) REFERENCES profiles(id) ON DELETE SET NULL
                );

                CREATE INDEX IF NOT EXISTS idx_m3u_channels_source
                    ON m3u_channels(source_id, sort_order ASC);
                CREATE INDEX IF NOT EXISTS idx_m3u_channels_epg
                    ON m3u_channels(epg_profile_id, epg_channel_id);

                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Idempotent schema migrations for existing databases
            m3u_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(m3u_sources)").fetchall()
            }
            if "source_config" not in m3u_cols:
                conn.execute(
                    "ALTER TABLE m3u_sources ADD COLUMN source_config TEXT NOT NULL DEFAULT '{}'"
                )
            # Enforce invariant: channels can only be enabled when assigned to an EPG
            conn.execute(
                """
                UPDATE m3u_channels
                SET enabled = 0
                WHERE enabled = 1
                  AND (
                    epg_profile_id IS NULL
                    OR TRIM(epg_profile_id) = ''
                    OR epg_channel_id IS NULL
                    OR TRIM(epg_channel_id) = ''
                  )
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
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE m3u_channels
                SET enabled = 0, epg_profile_id = NULL, epg_channel_id = '', updated_at = ?
                WHERE epg_profile_id = ?
                """,
                (now, profile_id),
            )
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

    # ----- M3U Sources & Channel Mappings -----

    def _decode_m3u_source_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["enabled"] = bool(d["enabled"])
        raw_cfg = d.get("source_config")
        if isinstance(raw_cfg, str):
            try:
                parsed = json.loads(raw_cfg) if raw_cfg.strip() else {}
                d["source_config"] = parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                d["source_config"] = {}
        elif not isinstance(raw_cfg, dict):
            d["source_config"] = {}
        return d

    def list_m3u_sources(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM m3u_channels c WHERE c.source_id = s.id AND c.enabled = 1) AS enabled_count,
                       (SELECT COUNT(*) FROM m3u_channels c WHERE c.source_id = s.id AND c.enabled = 1 AND c.epg_profile_id IS NOT NULL AND c.epg_channel_id != '') AS mapped_count
                FROM m3u_sources s
                ORDER BY s.created_at ASC, s.id ASC
                """
            ).fetchall()
            return [self._decode_m3u_source_row(r) for r in rows]

    def get_m3u_source(self, source_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM m3u_channels c WHERE c.source_id = s.id AND c.enabled = 1) AS enabled_count,
                       (SELECT COUNT(*) FROM m3u_channels c WHERE c.source_id = s.id AND c.enabled = 1 AND c.epg_profile_id IS NOT NULL AND c.epg_channel_id != '') AS mapped_count
                FROM m3u_sources s
                WHERE s.id = ?
                """,
                (source_id,),
            ).fetchone()
            if not row:
                return None
            return self._decode_m3u_source_row(row)

    def upsert_m3u_source(
        self,
        source_id: str,
        name: str,
        source_type: str,
        url: str = "",
        enabled: bool = True,
        source_config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        cfg_json = json.dumps(source_config if isinstance(source_config, dict) else {})
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO m3u_sources (id, name, source_type, url, source_config, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    source_type = excluded.source_type,
                    url = excluded.url,
                    source_config = excluded.source_config,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (source_id, name, source_type, url, cfg_json, 1 if enabled else 0, now, now),
            )
        return self.get_m3u_source(source_id)  # type: ignore[return-value]

    def update_m3u_source(
        self,
        source_id: str,
        name: Optional[str] = None,
        url: Optional[str] = None,
        enabled: Optional[bool] = None,
        source_config: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        existing = self.get_m3u_source(source_id)
        if not existing:
            return None
        new_name = existing["name"] if name is None else name
        new_url = existing["url"] if url is None else url
        new_enabled = existing["enabled"] if enabled is None else enabled
        new_cfg = existing.get("source_config", {}) if source_config is None else source_config
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                "UPDATE m3u_sources SET name = ?, url = ?, source_config = ?, enabled = ?, updated_at = ? WHERE id = ?",
                (new_name, new_url, json.dumps(new_cfg), 1 if new_enabled else 0, now, source_id),
            )
        return self.get_m3u_source(source_id)

    def delete_m3u_source(self, source_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM m3u_sources WHERE id = ?", (source_id,))
            return cur.rowcount > 0

    def sync_m3u_channels(self, source_id: str, parsed_channels: List[Dict[str, Any]]) -> Dict[str, int]:
        """Sync parsed channels into a source while preserving existing EPG mappings & overrides."""
        now = utc_now_iso()
        added = 0
        updated = 0
        removed = 0

        src = self.get_m3u_source(source_id)
        disabled_groups = {
            str(g).strip()
            for g in ((src or {}).get("source_config") or {}).get("disabled_groups", [])
            if str(g).strip()
        }

        with self._conn() as conn:
            existing_rows = conn.execute(
                "SELECT channel_key, id FROM m3u_channels WHERE source_id = ?",
                (source_id,),
            ).fetchall()
            existing_keys = {r["channel_key"] for r in existing_rows}
            seen_keys = set()

            for idx, ch in enumerate(parsed_channels):
                key = ch["channel_key"]
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                extra_json = json.dumps(ch.get("extra_lines") or [])

                if key in existing_keys:
                    conn.execute(
                        """
                        UPDATE m3u_channels
                        SET sort_order = ?,
                            name = ?,
                            tvg_id = ?,
                            tvg_name = ?,
                            tvg_logo = ?,
                            tvg_chno = ?,
                            group_title = ?,
                            stream_url = ?,
                            extra_lines = ?,
                            enabled = CASE
                                WHEN epg_profile_id IS NOT NULL
                                 AND TRIM(epg_profile_id) != ''
                                 AND epg_channel_id IS NOT NULL
                                 AND TRIM(epg_channel_id) != ''
                                THEN enabled
                                ELSE 0
                            END,
                            updated_at = ?
                        WHERE source_id = ? AND channel_key = ?
                        """,
                        (
                            idx,
                            ch.get("name", ""),
                            ch.get("tvg_id", ""),
                            ch.get("tvg_name", ""),
                            ch.get("tvg_logo", ""),
                            ch.get("tvg_chno", ""),
                            ch.get("group_title", ""),
                            ch["stream_url"],
                            extra_json,
                            now,
                            source_id,
                            key,
                        ),
                    )
                    updated += 1
                else:
                    eff_group = (
                        (ch.get("custom_group") or "").strip()
                        or (ch.get("group_title") or "").strip()
                        or "Uncategorized"
                    )
                    has_epg = bool(
                        (ch.get("epg_profile_id") or "").strip()
                        and (ch.get("epg_channel_id") or "").strip()
                    )
                    ch_enabled = has_epg and bool(ch.get("enabled", True)) and (eff_group not in disabled_groups)
                    conn.execute(
                        """
                        INSERT INTO m3u_channels (
                            source_id, channel_key, enabled, sort_order,
                            name, custom_name, tvg_id, tvg_name, tvg_logo, custom_logo,
                            tvg_chno, custom_chno, group_title, custom_group,
                            stream_url, extra_lines, epg_profile_id, epg_channel_id, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            source_id,
                            key,
                            1 if ch_enabled else 0,
                            idx,
                            ch.get("name", ""),
                            ch.get("custom_name", ""),
                            ch.get("tvg_id", ""),
                            ch.get("tvg_name", ""),
                            ch.get("tvg_logo", ""),
                            ch.get("custom_logo", ""),
                            ch.get("tvg_chno", ""),
                            ch.get("custom_chno", ""),
                            ch.get("group_title", ""),
                            ch.get("custom_group", ""),
                            ch["stream_url"],
                            extra_json,
                            ch.get("epg_profile_id"),
                            ch.get("epg_channel_id", ""),
                            now,
                        ),
                    )
                    added += 1

            stale_keys = existing_keys - seen_keys
            for sk in stale_keys:
                conn.execute(
                    "DELETE FROM m3u_channels WHERE source_id = ? AND channel_key = ?",
                    (source_id, sk),
                )
                removed += 1

            conn.execute(
                "UPDATE m3u_sources SET channel_count = ?, last_refreshed_at = ?, updated_at = ? WHERE id = ?",
                (len(seen_keys), now, now, source_id),
            )

        return {"total": len(seen_keys), "added": added, "updated": updated, "removed": removed}

    def list_m3u_groups(self, source_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return aggregated channel group stats (total, enabled, mapped) for M3U/Stalker sources."""
        where_sql = ""
        params: List[Any] = []
        if source_id:
            where_sql = "WHERE source_id = ?"
            params.append(source_id)

        with self._conn() as conn:
            src_rows = conn.execute(
                "SELECT id, source_config FROM m3u_sources" + (" WHERE id = ?" if source_id else ""),
                (source_id,) if source_id else (),
            ).fetchall()
            disabled_by_source: Dict[str, set[str]] = {}
            for sr in src_rows:
                try:
                    scfg = json.loads(sr["source_config"] or "{}")
                    dlist = scfg.get("disabled_groups") or [] if isinstance(scfg, dict) else []
                except json.JSONDecodeError:
                    dlist = []
                disabled_by_source[sr["id"]] = {str(g).strip() for g in dlist if str(g).strip()}

            rows = conn.execute(
                f"""
                SELECT
                    COALESCE(NULLIF(TRIM(custom_group), ''), NULLIF(TRIM(group_title), ''), 'Uncategorized') AS grp,
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END) AS enabled_count,
                    SUM(CASE WHEN epg_profile_id IS NOT NULL AND TRIM(epg_profile_id) != '' AND epg_channel_id IS NOT NULL AND TRIM(epg_channel_id) != '' THEN 1 ELSE 0 END) AS mapped_count,
                    GROUP_CONCAT(DISTINCT source_id) AS source_ids_csv
                FROM m3u_channels
                {where_sql}
                GROUP BY grp
                ORDER BY LOWER(grp) ASC
                """,
                tuple(params),
            ).fetchall()

        out: List[Dict[str, Any]] = []
        for r in rows:
            total = int(r["total_count"] or 0)
            en = int(r["enabled_count"] or 0)
            mp = int(r["mapped_count"] or 0)
            sids = sorted({s for s in (r["source_ids_csv"] or "").split(",") if s})
            grp_name = r["grp"]
            active_in_any = any(grp_name not in disabled_by_source.get(sid, set()) for sid in sids) if sids else (en > 0)
            active_in_all = all(grp_name not in disabled_by_source.get(sid, set()) for sid in sids) if sids else (en > 0)
            out.append(
                {
                    "group": grp_name,
                    "total_count": total,
                    "enabled_count": en,
                    "mapped_count": mp,
                    "enabled": active_in_any,
                    "all_enabled": active_in_all,
                    "source_ids": sids,
                }
            )
        return out

    def set_m3u_groups_enabled(
        self,
        groups: List[str],
        enabled: bool,
        source_id: Optional[str] = None,
    ) -> int:
        """Enable or disable all channels in the given group(s) and persist disabled_groups for refreshes."""
        clean_groups = sorted({(g or "").strip() for g in groups if (g or "").strip()})
        if not clean_groups:
            return 0

        now = utc_now_iso()
        grp_expr = "COALESCE(NULLIF(TRIM(custom_group), ''), NULLIF(TRIM(group_title), ''), 'Uncategorized')"
        total_updated = 0
        affected_sources: set[str] = set()

        with self._conn() as conn:
            # Chunk IN-clauses to stay safely below SQLite's bind parameter limit
            chunk_size = 400
            for i in range(0, len(clean_groups), chunk_size):
                chunk = clean_groups[i : i + chunk_size]
                placeholders = ",".join("?" for _ in chunk)

                epg_filter = (
                    " AND epg_profile_id IS NOT NULL AND TRIM(epg_profile_id) != ''"
                    " AND epg_channel_id IS NOT NULL AND TRIM(epg_channel_id) != ''"
                    if enabled
                    else ""
                )
                if source_id:
                    affected_sources.add(source_id)
                    cur = conn.execute(
                        f"UPDATE m3u_channels SET enabled = ?, updated_at = ? WHERE source_id = ? AND {grp_expr} IN ({placeholders}){epg_filter}",
                        (1 if enabled else 0, now, source_id, *chunk),
                    )
                else:
                    src_rows = conn.execute(
                        f"SELECT DISTINCT source_id FROM m3u_channels WHERE {grp_expr} IN ({placeholders})",
                        tuple(chunk),
                    ).fetchall()
                    for sr in src_rows:
                        affected_sources.add(sr["source_id"])
                    cur = conn.execute(
                        f"UPDATE m3u_channels SET enabled = ?, updated_at = ? WHERE {grp_expr} IN ({placeholders}){epg_filter}",
                        (1 if enabled else 0, now, *chunk),
                    )
                total_updated += cur.rowcount

            # Persist disabled_groups inside source_config so future refreshes keep them disabled
            for sid in affected_sources:
                row = conn.execute(
                    "SELECT source_config FROM m3u_sources WHERE id = ?",
                    (sid,),
                ).fetchone()
                if not row:
                    continue
                try:
                    cfg = json.loads(row["source_config"] or "{}")
                    if not isinstance(cfg, dict):
                        cfg = {}
                except json.JSONDecodeError:
                    cfg = {}
                existing_disabled = {
                    str(g).strip() for g in (cfg.get("disabled_groups") or []) if str(g).strip()
                }
                if enabled:
                    existing_disabled.difference_update(clean_groups)
                else:
                    existing_disabled.update(clean_groups)
                if existing_disabled:
                    cfg["disabled_groups"] = sorted(existing_disabled)
                else:
                    cfg.pop("disabled_groups", None)
                conn.execute(
                    "UPDATE m3u_sources SET source_config = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(cfg), now, sid),
                )

        return total_updated

    def list_m3u_channels(
        self,
        source_id: Optional[str] = None,
        only_enabled_sources: bool = False,
        only_enabled_channels: bool = False,
    ) -> List[Dict[str, Any]]:
        where = []
        params: List[Any] = []
        if source_id:
            where.append("c.source_id = ?")
            params.append(source_id)
        if only_enabled_sources:
            where.append("s.enabled = 1")
        if only_enabled_channels:
            where.append("c.enabled = 1")
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"""
                SELECT c.*, s.name AS source_name, s.enabled AS source_enabled
                FROM m3u_channels c
                JOIN m3u_sources s ON s.id = c.source_id
                {clause}
                ORDER BY s.created_at ASC, c.sort_order ASC, c.id ASC
                """,
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["enabled"] = bool(d["enabled"])
                d["source_enabled"] = bool(d["source_enabled"])
                try:
                    d["extra_lines"] = json.loads(d.get("extra_lines") or "[]")
                except json.JSONDecodeError:
                    d["extra_lines"] = []
                out.append(d)
            return out

    def update_m3u_channel(self, channel_id: int, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        allowed = {
            "enabled",
            "custom_name",
            "custom_logo",
            "custom_chno",
            "custom_group",
            "epg_profile_id",
            "epg_channel_id",
            "sort_order",
        }
        filtered_updates = {k: v for k, v in updates.items() if k in allowed}
        if not filtered_updates:
            return self.get_m3u_channel(channel_id)

        with self._conn() as conn:
            cur_row = conn.execute(
                """
                SELECT c.enabled, c.epg_profile_id, c.epg_channel_id, c.source_id,
                       c.custom_group, c.group_title, s.source_config
                FROM m3u_channels c
                JOIN m3u_sources s ON s.id = c.source_id
                WHERE c.id = ?
                """,
                (channel_id,),
            ).fetchone()
            if not cur_row:
                return None

            was_mapped = bool(
                (cur_row["epg_profile_id"] or "").strip()
                and (cur_row["epg_channel_id"] or "").strip()
            )
            eff_pid = (
                filtered_updates["epg_profile_id"]
                if "epg_profile_id" in filtered_updates
                else cur_row["epg_profile_id"]
            )
            eff_ecid = (
                filtered_updates["epg_channel_id"]
                if "epg_channel_id" in filtered_updates
                else cur_row["epg_channel_id"]
            )
            is_mapped = bool((eff_pid or "").strip() and (eff_ecid or "").strip())

            # Enforce invariant: channels can only be enabled when assigned to an EPG
            if not is_mapped:
                filtered_updates["enabled"] = False
            elif "enabled" not in filtered_updates and not was_mapped:
                # Newly assigned an EPG -> automatically enable unless its group is disabled
                eff_group = (
                    (
                        filtered_updates.get("custom_group")
                        if "custom_group" in filtered_updates
                        else cur_row["custom_group"]
                    )
                    or cur_row["group_title"]
                    or "Uncategorized"
                ).strip()
                try:
                    scfg = json.loads(cur_row["source_config"] or "{}")
                    disabled_grps = {
                        str(g).strip()
                        for g in (scfg.get("disabled_groups") or [])
                        if str(g).strip()
                    } if isinstance(scfg, dict) else set()
                except json.JSONDecodeError:
                    disabled_grps = set()
                if eff_group not in disabled_grps:
                    filtered_updates["enabled"] = True

            fields = []
            values: List[Any] = []
            for k, v in filtered_updates.items():
                if k == "enabled":
                    fields.append("enabled = ?")
                    values.append(1 if v else 0)
                elif k == "epg_profile_id":
                    fields.append("epg_profile_id = ?")
                    values.append(v if v else None)
                else:
                    fields.append(f"{k} = ?")
                    values.append(v)

            fields.append("updated_at = ?")
            values.append(utc_now_iso())
            values.append(channel_id)
            conn.execute(f"UPDATE m3u_channels SET {', '.join(fields)} WHERE id = ?", values)

        return self.get_m3u_channel(channel_id)

    def get_m3u_channel(self, channel_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT c.*, s.name AS source_name, s.enabled AS source_enabled
                FROM m3u_channels c
                JOIN m3u_sources s ON s.id = c.source_id
                WHERE c.id = ?
                """,
                (channel_id,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["enabled"] = bool(d["enabled"])
            d["source_enabled"] = bool(d["source_enabled"])
            try:
                d["extra_lines"] = json.loads(d.get("extra_lines") or "[]")
            except json.JSONDecodeError:
                d["extra_lines"] = []
            return d

    def bulk_update_m3u_channels(self, channel_ids: List[int], updates: Dict[str, Any]) -> int:
        if not channel_ids:
            return 0
        enabling_only = updates == {"enabled": True}
        count = 0
        for cid in channel_ids:
            updated = self.update_m3u_channel(cid, updates)
            if updated is not None:
                if enabling_only and not updated["enabled"]:
                    continue
                count += 1
        return count

    # ----- Key-Value Portal Settings (Xtream Codes, etc.) -----

    def get_kv(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_kv(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_xtream_config(self) -> Dict[str, Any]:
        raw = self.get_kv("xtream_config")
        if raw:
            try:
                data = json.loads(raw)
                return {
                    "enabled": bool(data.get("enabled", True)),
                    "username": str(data.get("username") or "gracenote"),
                    "password": str(data.get("password") or ""),
                    "stream_mode": (
                        data.get("stream_mode")
                        if data.get("stream_mode") in ("redirect", "proxy")
                        else "redirect"
                    ),
                }
            except json.JSONDecodeError:
                pass

        # Bootstrap defaults (honoring optional XTREAM_USER / XTREAM_PASS env vars)
        default_user = os.environ.get("XTREAM_USER", "").strip() or "gracenote"
        default_pass = os.environ.get("XTREAM_PASS", "").strip() or secrets.token_hex(6)
        cfg = {
            "enabled": True,
            "username": default_user,
            "password": default_pass,
            "stream_mode": "redirect",
        }
        self.set_kv("xtream_config", json.dumps(cfg))
        return cfg

    def save_xtream_config(
        self,
        enabled: bool,
        username: str,
        password: str,
        stream_mode: str = "redirect",
    ) -> Dict[str, Any]:
        clean_user = (username or "").strip()
        clean_pass = (password or "").strip()
        if not clean_user or not clean_pass:
            raise ValueError("Xtream username and password cannot be empty.")
        if "/" in clean_user or "/" in clean_pass:
            raise ValueError("Xtream username and password cannot contain '/' characters.")
        mode = stream_mode if stream_mode in ("redirect", "proxy") else "redirect"
        cfg = {
            "enabled": bool(enabled),
            "username": clean_user,
            "password": clean_pass,
            "stream_mode": mode,
        }
        self.set_kv("xtream_config", json.dumps(cfg))
        return cfg

    def get_m3u_output_config(self) -> Dict[str, Any]:
        raw = self.get_kv("m3u_output_config")
        defaults = {
            "only_mapped_channels": True,
            "use_epg_channel_number": True,
            "use_epg_channel_name": True,
            "use_epg_logo": True,
            "epg_name_style": "clean",  # clean | primary | callsign
            "auto_match_on_import": True,
        }
        if raw:
            try:
                data = json.loads(raw)
                style = data.get("epg_name_style")
                if style not in ("clean", "primary", "callsign"):
                    style = "clean"
                return {
                    "only_mapped_channels": bool(data.get("only_mapped_channels", True)),
                    "use_epg_channel_number": bool(data.get("use_epg_channel_number", True)),
                    "use_epg_channel_name": bool(data.get("use_epg_channel_name", True)),
                    "use_epg_logo": bool(data.get("use_epg_logo", True)),
                    "epg_name_style": style,
                    "auto_match_on_import": bool(data.get("auto_match_on_import", True)),
                }
            except json.JSONDecodeError:
                pass
        return defaults

    def save_m3u_output_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        cur = self.get_m3u_output_config()
        style = updates.get("epg_name_style", cur["epg_name_style"])
        if style not in ("clean", "primary", "callsign"):
            raise ValueError("epg_name_style must be 'clean', 'primary', or 'callsign'")
        cfg = {
            "only_mapped_channels": bool(
                updates.get("only_mapped_channels", cur["only_mapped_channels"])
            ),
            "use_epg_channel_number": bool(
                updates.get("use_epg_channel_number", cur["use_epg_channel_number"])
            ),
            "use_epg_channel_name": bool(
                updates.get("use_epg_channel_name", cur["use_epg_channel_name"])
            ),
            "use_epg_logo": bool(updates.get("use_epg_logo", cur["use_epg_logo"])),
            "epg_name_style": style,
            "auto_match_on_import": bool(
                updates.get("auto_match_on_import", cur["auto_match_on_import"])
            ),
        }
        self.set_kv("m3u_output_config", json.dumps(cfg))
        return cfg

    def get_ai_match_config(self, include_secret: bool = False) -> Dict[str, Any]:
        raw = self.get_kv("ai_match_config")
        env_provider = os.environ.get("AI_PROVIDER", "").strip().lower()
        if env_provider == "xai":
            env_provider = "grok"
        env_keys = {
            "gemini": os.environ.get("GEMINI_API_KEY", "").strip(),
            "grok": os.environ.get("XAI_API_KEY", "").strip(),
            "openai": os.environ.get("OPENAI_API_KEY", "").strip(),
            "openai_compatible": "",
        }
        env_base_url = os.environ.get("AI_BASE_URL", "").strip()
        env_model = os.environ.get("AI_MODEL", "").strip()

        valid_providers = ("gemini", "grok", "openai", "openai_compatible")
        if env_provider in valid_providers:
            default_provider = env_provider
        elif env_keys["grok"] and not env_keys["gemini"] and not env_keys["openai"]:
            default_provider = "grok"
        elif env_keys["openai"] and not env_keys["gemini"]:
            default_provider = "openai"
        else:
            default_provider = "gemini"

        default_models = {
            "gemini": "gemini-3.5-flash-lite",
            "grok": "grok-3-mini",
            "openai": "gpt-4o-mini",
            "openai_compatible": "llama3.2",
        }
        provider_api_keys: Dict[str, str] = dict(env_keys)
        provider_models: Dict[str, str] = dict(default_models)
        if env_model:
            provider_models[default_provider] = env_model

        cfg: Dict[str, Any] = {
            "provider": default_provider,
            "base_url": env_base_url,
            "min_confidence": 0.75,
            "batch_size": 20,
        }
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    prov = str(data.get("provider") or default_provider).strip().lower()
                    if prov == "xai":
                        prov = "grok"
                    if prov not in valid_providers:
                        prov = "gemini"
                    cfg["provider"] = prov
                    cfg["base_url"] = str(data.get("base_url") or "").strip()

                    # Load per-provider keys (and migrate legacy single `api_key` safely to its own provider)
                    saved_keys = data.get("provider_api_keys")
                    if isinstance(saved_keys, dict):
                        for p in valid_providers:
                            if p in saved_keys:
                                provider_api_keys[p] = str(saved_keys.get(p) or "").strip()
                    elif "api_key" in data:
                        # Legacy single-key format belongs ONLY to the saved provider
                        legacy_key = str(data.get("api_key") or "").strip()
                        provider_api_keys[prov] = legacy_key

                    saved_models = data.get("provider_models")
                    if isinstance(saved_models, dict):
                        for p in valid_providers:
                            val = str(saved_models.get(p) or "").strip()
                            if val:
                                provider_models[p] = val
                    if data.get("model"):
                        provider_models[prov] = str(data.get("model") or "").strip() or default_models[prov]

                    try:
                        mc = float(data.get("min_confidence", 0.75))
                        cfg["min_confidence"] = max(0.5, min(0.99, round(mc, 2)))
                    except (TypeError, ValueError):
                        cfg["min_confidence"] = 0.75
                    try:
                        bs = int(data.get("batch_size", 20))
                        cfg["batch_size"] = max(5, min(50, bs))
                    except (TypeError, ValueError):
                        cfg["batch_size"] = 20
            except json.JSONDecodeError:
                pass

        def _mask(k: str) -> str:
            if len(k) >= 8:
                return f"{k[:4]}…{k[-4:]}"
            return "••••" if k else ""

        active_prov = cfg["provider"]
        key_val = provider_api_keys.get(active_prov, "")
        active_model = provider_models.get(active_prov) or default_models[active_prov]

        out: Dict[str, Any] = {
            "provider": active_prov,
            "base_url": cfg["base_url"],
            "model": active_model,
            "min_confidence": cfg["min_confidence"],
            "batch_size": cfg["batch_size"],
            "has_api_key": bool(key_val),
            "api_key_preview": _mask(key_val),
            "provider_key_previews": {p: _mask(provider_api_keys.get(p, "")) for p in valid_providers},
            "provider_models": {p: provider_models.get(p) or default_models[p] for p in valid_providers},
        }
        if include_secret:
            out["api_key"] = key_val
            out["provider_api_keys"] = dict(provider_api_keys)
        return out

    def save_ai_match_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        cur = self.get_ai_match_config(include_secret=True)
        prov = str(updates.get("provider", cur["provider"]) or "gemini").strip().lower()
        if prov == "xai":
            prov = "grok"
        if prov not in ("gemini", "grok", "openai", "openai_compatible"):
            raise ValueError("provider must be 'gemini', 'grok', 'openai', or 'openai_compatible'")

        base_url = str(updates.get("base_url", cur["base_url"]) or "").strip().rstrip("/")
        if prov == "openai_compatible" and base_url and not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")

        default_models = {
            "gemini": "gemini-3.5-flash-lite",
            "grok": "grok-3-mini",
            "openai": "gpt-4o-mini",
            "openai_compatible": "llama3.2",
        }
        provider_models = dict(cur.get("provider_models") or default_models)
        provider_api_keys = dict(cur.get("provider_api_keys") or {})

        # If provider changed and caller didn't pass an explicit model, use that provider's saved/default model
        incoming_model = str(updates.get("model") or "").strip() if "model" in updates else ""
        if incoming_model:
            model = incoming_model
        else:
            model = provider_models.get(prov) or default_models[prov]
        if prov == "gemini" and model.startswith("models/"):
            model = model[len("models/") :]
        provider_models[prov] = model

        # Update ONLY the selected provider's API key (never copy another provider's key!)
        if updates.get("clear_api_key"):
            provider_api_keys[prov] = ""
        elif updates.get("api_key") is not None and str(updates.get("api_key")).strip() != "":
            provider_api_keys[prov] = str(updates["api_key"]).strip()
        api_key = provider_api_keys.get(prov, "")

        try:
            mc = float(updates.get("min_confidence", cur["min_confidence"]))
        except (TypeError, ValueError) as exc:
            raise ValueError("min_confidence must be a number between 0.5 and 0.99") from exc
        mc = max(0.5, min(0.99, round(mc, 2)))

        try:
            bs = int(updates.get("batch_size", cur["batch_size"]))
        except (TypeError, ValueError) as exc:
            raise ValueError("batch_size must be an integer between 5 and 50") from exc
        bs = max(5, min(50, bs))

        stored = {
            "provider": prov,
            "api_key": api_key,
            "provider_api_keys": provider_api_keys,
            "provider_models": provider_models,
            "base_url": base_url,
            "model": model,
            "min_confidence": mc,
            "batch_size": bs,
        }
        self.set_kv("ai_match_config", json.dumps(stored))
        return self.get_ai_match_config(include_secret=False)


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
