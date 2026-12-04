"""Async subprocess runner for gracenote2epg with live SSE log broadcasting."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Set

from .database import get_db
from .profiles import ensure_profile_dirs
from .settings import get_settings

RE_WRITTEN = re.compile(r"(\d+)\s+Stations\s+and\s+(\d+)\s+Episodes\s+written", re.IGNORECASE)
RE_GUIDE_STATS = re.compile(r"Guide blocks:\s*(\d+)\s+downloaded,\s*(\d+)\s+cached,\s*(\d+)\s+failed", re.IGNORECASE)
RE_SERIES_STATS = re.compile(r"Series details:\s*(\d+)\s+downloaded,\s*(\d+)\s+cached,\s*(\d+)\s+failed", re.IGNORECASE)
RE_NET_STATS = re.compile(r"Network requests:\s*(\d+)\s+total,\s*(\d+)\s+rate-limited", re.IGNORECASE)


def parse_run_stats(log_text: str) -> Dict[str, int]:
    stats: Dict[str, int] = {}
    if m := RE_WRITTEN.search(log_text):
        stats["stations_count"] = int(m.group(1))
        stats["episodes_count"] = int(m.group(2))
    if m := RE_GUIDE_STATS.search(log_text):
        stats["guide_downloaded"] = int(m.group(1))
        stats["guide_cached"] = int(m.group(2))
        stats["guide_failed"] = int(m.group(3))
    if m := RE_SERIES_STATS.search(log_text):
        stats["series_downloaded"] = int(m.group(1))
        stats["series_cached"] = int(m.group(2))
        stats["series_failed"] = int(m.group(3))
    if m := RE_NET_STATS.search(log_text):
        stats["network_requests"] = int(m.group(1))
        stats["rate_limited"] = int(m.group(2))
    return stats


@dataclass
class RunOptions:
    days: Optional[int] = None
    offset: Optional[int] = None
    refresh_hours: Optional[int] = None
    norefresh: bool = False
    log_level: str = "default"  # default | debug | warning
    langdetect: Optional[bool] = None


@dataclass
class ActiveRun:
    run_id: int
    profile_id: str
    trigger: str
    command_str: str
    started_monotonic: float
    process: Optional[asyncio.subprocess.Process] = None
    lines: List[str] = field(default_factory=list)
    subscribers: Set[asyncio.Queue] = field(default_factory=set)
    cancelled: bool = False
    done: bool = False
    final_status: str = "running"
    exit_code: Optional[int] = None


class RunManager:
    """Manages active gracenote2epg executions, SSE subscribers, and cancellation."""

    def __init__(self) -> None:
        self._active: Dict[str, ActiveRun] = {}
        self._by_run_id: Dict[int, ActiveRun] = {}
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    def get_active_for_profile(self, profile_id: str) -> Optional[ActiveRun]:
        return self._active.get(profile_id)

    def list_active(self) -> List[Dict[str, Any]]:
        now = time.monotonic()
        return [
            {
                "run_id": r.run_id,
                "profile_id": r.profile_id,
                "trigger": r.trigger,
                "command": r.command_str,
                "elapsed_seconds": round(now - r.started_monotonic, 1),
                "line_count": len(r.lines),
            }
            for r in self._active.values()
        ]

    def build_command(self, profile_id: str, options: RunOptions) -> List[str]:
        settings = get_settings()
        paths = ensure_profile_dirs(profile_id)
        python_exe = settings.gracenote_python or sys.executable

        cmd = [
            python_exe,
            "-u",
            "-m",
            "gracenote2epg",
            "--basedir",
            str(paths["base_dir"]),
            "--config-file",
            str(paths["config_file"]),
            "--output",
            str(paths["xmltv_file"]),
            "--console",
        ]

        if options.log_level == "debug":
            cmd.append("--debug")
        elif options.log_level == "warning":
            cmd.append("--warning")

        if options.days is not None:
            cmd.extend(["--days", str(int(options.days))])
        if options.offset is not None and options.offset != 0:
            cmd.extend(["--offset", str(int(options.offset))])
        if options.norefresh:
            cmd.append("--norefresh")
        elif options.refresh_hours is not None:
            cmd.extend(["--refresh", str(int(options.refresh_hours))])
        if options.langdetect is not None:
            cmd.extend(["--langdetect", "true" if options.langdetect else "false"])

        return cmd

    async def start_run(
        self,
        profile_id: str,
        trigger: str = "manual",
        options: Optional[RunOptions] = None,
    ) -> Dict[str, Any]:
        opts = options or RunOptions()
        async with self._get_lock():
            if profile_id in self._active:
                raise RuntimeError(f"A grab is already running for profile '{profile_id}'")

            cmd = self.build_command(profile_id, opts)
            cmd_str = " ".join(cmd)
            db = get_db()
            run_id = db.create_run(profile_id=profile_id, trigger=trigger, command=cmd_str)

            active = ActiveRun(
                run_id=run_id,
                profile_id=profile_id,
                trigger=trigger,
                command_str=cmd_str,
                started_monotonic=time.monotonic(),
            )
            self._active[profile_id] = active
            self._by_run_id[run_id] = active

            asyncio.create_task(self._execute(active, cmd))
            return {
                "run_id": run_id,
                "profile_id": profile_id,
                "trigger": trigger,
                "status": "running",
                "command": cmd_str,
            }

    async def _broadcast(self, active: ActiveRun, event: Dict[str, Any]) -> None:
        dead: List[asyncio.Queue] = []
        for q in list(active.subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            active.subscribers.discard(q)

    async def _execute(self, active: ActiveRun, cmd: List[str]) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        error_message: Optional[str] = None
        exit_code: Optional[int] = None

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            active.process = proc

            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                active.lines.append(line)
                # Cap in-memory buffer to 20,000 lines for memory safety
                if len(active.lines) > 20000:
                    active.lines = active.lines[-15000:]
                await self._broadcast(active, {"type": "log", "line": line})

            exit_code = await proc.wait()
            if active.cancelled:
                final_status = "cancelled"
                error_message = "Run cancelled by user"
            elif exit_code == 0:
                final_status = "success"
            else:
                final_status = "failed"
                error_message = f"gracenote2epg exited with code {exit_code}"
        except FileNotFoundError as exc:
            final_status = "failed"
            error_message = f"Executable not found: {exc}"
            active.lines.append(f"ERROR: {error_message}")
            await self._broadcast(active, {"type": "log", "line": f"ERROR: {error_message}"})
        except Exception as exc:
            final_status = "failed"
            error_message = str(exc)
            active.lines.append(f"ERROR: {error_message}")
            await self._broadcast(active, {"type": "log", "line": f"ERROR: {error_message}"})

        duration = time.monotonic() - active.started_monotonic
        full_log = "\n".join(active.lines)
        stats = parse_run_stats(full_log)

        db = get_db()
        db.finish_run(
            run_id=active.run_id,
            status=final_status,
            exit_code=exit_code,
            duration_seconds=duration,
            log_output=full_log,
            stats=stats,
            error_message=error_message,
        )

        # Pre-warm the XMLTV index in a worker thread so the UI stays instant
        if final_status == "success":
            from .xmltv_service import get_xmltv_summary

            asyncio.create_task(asyncio.to_thread(get_xmltv_summary, active.profile_id))

        active.done = True
        active.final_status = final_status
        active.exit_code = exit_code

        await self._broadcast(
            active,
            {
                "type": "done",
                "status": final_status,
                "exit_code": exit_code,
                "duration_seconds": round(duration, 2),
                "stats": stats,
                "error_message": error_message,
            },
        )

        async with self._get_lock():
            self._active.pop(active.profile_id, None)
            # Keep finished run in _by_run_id briefly for late SSE joins, then evict
        await asyncio.sleep(30)
        self._by_run_id.pop(active.run_id, None)

    async def cancel_run(self, profile_id: str) -> bool:
        active = self._active.get(profile_id)
        if not active or not active.process:
            return False
        active.cancelled = True
        try:
            if os.name == "nt":
                active.process.terminate()
            else:
                active.process.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
        return True

    async def stream_run(self, run_id: int) -> AsyncIterator[Dict[str, Any]]:
        active = self._by_run_id.get(run_id)
        if active is None:
            # Already finished and evicted -> replay from SQLite
            db = get_db()
            record = db.get_run(run_id)
            if not record:
                yield {"type": "error", "message": "Run not found"}
                return
            for line in (record.get("log_output") or "").splitlines():
                yield {"type": "log", "line": line}
            yield {
                "type": "done",
                "status": record["status"],
                "exit_code": record["exit_code"],
                "duration_seconds": record["duration_seconds"],
                "error_message": record["error_message"],
            }
            return

        queue: asyncio.Queue = asyncio.Queue(maxsize=2000)
        active.subscribers.add(queue)
        try:
            # Replay lines already buffered before subscription
            snapshot = list(active.lines)
            for line in snapshot:
                yield {"type": "log", "line": line}

            if active.done:
                yield {
                    "type": "done",
                    "status": active.final_status,
                    "exit_code": active.exit_code,
                }
                return

            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield event
                    if event.get("type") == "done":
                        break
                except asyncio.TimeoutError:
                    yield {"type": "heartbeat"}
                    if active.done:
                        yield {
                            "type": "done",
                            "status": active.final_status,
                            "exit_code": active.exit_code,
                        }
                        break
        finally:
            active.subscribers.discard(queue)


_runner: Optional[RunManager] = None


def get_runner() -> RunManager:
    global _runner
    if _runner is None:
        _runner = RunManager()
    return _runner
