"""Asyncio cron scheduler for periodic gracenote2epg profile grabs."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from croniter import croniter

from .database import get_db
from .runner import RunOptions, get_runner

logger = logging.getLogger("portal.scheduler")


def validate_cron(expr: str) -> bool:
    clean = (expr or "").strip()
    parts = clean.split()
    if len(parts) != 5:
        return False
    return croniter.is_valid(clean)


def compute_next_runs(expr: str, count: int = 5, base: Optional[datetime] = None) -> List[str]:
    if not validate_cron(expr):
        return []
    now = base or datetime.now().astimezone()
    itr = croniter(expr.strip(), now)
    return [itr.get_next(datetime).isoformat(timespec="seconds") for _ in range(count)]


class PortalScheduler:
    """Checks per-profile cron schedules every 15 seconds and fires due runs."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._startup_task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._next_fire: Dict[str, datetime] = {}

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self.reload()
        self._task = asyncio.create_task(self._loop())
        self._startup_task = asyncio.create_task(self._trigger_startup_runs())

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        for task in (self._startup_task, self._task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._task = None
        self._startup_task = None
        self._stop_event = None

    def reload(self) -> None:
        """Recompute next scheduled fire timestamps for all enabled profiles."""
        db = get_db()
        now = datetime.now().astimezone()
        new_map: Dict[str, datetime] = {}
        for sched in db.list_schedules():
            if sched["enabled"] and validate_cron(sched["cron_expr"]):
                itr = croniter(sched["cron_expr"].strip(), now)
                new_map[sched["profile_id"]] = itr.get_next(datetime)
        self._next_fire = new_map

    def get_next_run_for_profile(self, profile_id: str) -> Optional[str]:
        dt = self._next_fire.get(profile_id)
        return dt.isoformat(timespec="seconds") if dt else None

    async def _trigger_startup_runs(self) -> None:
        # Small delay so server finishes startup cleanly
        await asyncio.sleep(2.0)
        db = get_db()
        runner = get_runner()
        for sched in db.list_schedules():
            if sched["run_on_startup"]:
                pid = sched["profile_id"]
                if runner.get_active_for_profile(pid):
                    continue
                try:
                    opts = self._build_options(sched)
                    logger.info("Triggering startup EPG grab for profile '%s'", pid)
                    await runner.start_run(pid, trigger="startup", options=opts)
                except Exception as exc:
                    logger.warning("Failed startup grab for '%s': %s", pid, exc)

    def _build_options(self, sched: Dict[str, Any]) -> RunOptions:
        opts = RunOptions(log_level=sched.get("log_level") or "default")
        ov = (sched.get("refresh_override") or "").strip().lower()
        if ov == "norefresh":
            opts.norefresh = True
        elif ov.isdigit():
            opts.refresh_hours = int(ov)
        return opts

    async def _loop(self) -> None:
        stop_event = self._stop_event
        assert stop_event is not None
        while not stop_event.is_set():
            try:
                now = datetime.now().astimezone()
                db = get_db()
                runner = get_runner()
                schedules = {s["profile_id"]: s for s in db.list_schedules()}

                for pid, sched in schedules.items():
                    if not sched["enabled"] or not validate_cron(sched["cron_expr"]):
                        self._next_fire.pop(pid, None)
                        continue
                    next_dt = self._next_fire.get(pid)
                    if next_dt is None:
                        next_dt = croniter(sched["cron_expr"].strip(), now).get_next(datetime)
                        self._next_fire[pid] = next_dt

                    if now >= next_dt:
                        # Advance next_fire before running so we never double-fire
                        self._next_fire[pid] = croniter(sched["cron_expr"].strip(), now).get_next(datetime)
                        if runner.get_active_for_profile(pid):
                            logger.info("Skipping scheduled run for '%s' (already running)", pid)
                            continue
                        try:
                            opts = self._build_options(sched)
                            db.mark_schedule_triggered(pid)
                            logger.info("Starting scheduled grab for profile '%s'", pid)
                            await runner.start_run(pid, trigger="scheduled", options=opts)
                        except Exception as exc:
                            logger.error("Scheduled run error for '%s': %s", pid, exc)
            except Exception as exc:
                logger.exception("Scheduler loop error: %s", exc)

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=15.0)
            except asyncio.TimeoutError:
                pass


_scheduler: Optional[PortalScheduler] = None


def get_scheduler() -> PortalScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = PortalScheduler()
    return _scheduler
