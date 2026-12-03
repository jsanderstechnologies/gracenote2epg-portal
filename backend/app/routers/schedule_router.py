"""Cron schedule management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..auth import require_auth
from ..database import get_db
from ..scheduler import compute_next_runs, get_scheduler, validate_cron
from ..settings import get_settings

router = APIRouter(prefix="/api", tags=["schedule"], dependencies=[Depends(require_auth)])


class ScheduleUpdateRequest(BaseModel):
    enabled: bool
    cron_expr: str
    run_on_startup: bool = False
    log_level: str = "default"
    refresh_override: str = ""


@router.get("/profiles/{profile_id}/schedule")
def get_profile_schedule(profile_id: str):
    db = get_db()
    if not db.get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")
    sched = db.get_schedule(profile_id)
    if not sched:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return {
        **sched,
        "timezone": get_settings().timezone,
        "next_runs": compute_next_runs(sched["cron_expr"], count=5) if sched["enabled"] else [],
        "preview_runs": compute_next_runs(sched["cron_expr"], count=5),
    }


@router.put("/profiles/{profile_id}/schedule")
def update_profile_schedule(profile_id: str, payload: ScheduleUpdateRequest):
    db = get_db()
    if not db.get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")

    expr = payload.cron_expr.strip()
    if not validate_cron(expr):
        raise HTTPException(
            status_code=400,
            detail="Invalid 5-field cron expression (e.g. '0 3 * * *' or '0 */12 * * *')",
        )
    if payload.log_level not in ("default", "debug", "warning"):
        raise HTTPException(status_code=400, detail="log_level must be default, debug, or warning")

    ov = payload.refresh_override.strip().lower()
    if ov not in ("", "norefresh") and not (ov.isdigit() and 0 <= int(ov) <= 168):
        raise HTTPException(
            status_code=400,
            detail="refresh_override must be empty, 'norefresh', or an integer 0-168",
        )

    saved = db.upsert_schedule(
        profile_id=profile_id,
        enabled=payload.enabled,
        cron_expr=expr,
        run_on_startup=payload.run_on_startup,
        log_level=payload.log_level,
        refresh_override=ov,
    )
    get_scheduler().reload()
    return {
        **saved,
        "timezone": get_settings().timezone,
        "next_runs": compute_next_runs(saved["cron_expr"], count=5) if saved["enabled"] else [],
        "preview_runs": compute_next_runs(saved["cron_expr"], count=5),
    }


@router.get("/tools/cron-preview")
def preview_cron(expr: str = Query(...), count: int = Query(default=5, ge=1, le=20)):
    valid = validate_cron(expr)
    return {
        "valid": valid,
        "expr": expr.strip(),
        "timezone": get_settings().timezone,
        "next_runs": compute_next_runs(expr, count=count) if valid else [],
    }
