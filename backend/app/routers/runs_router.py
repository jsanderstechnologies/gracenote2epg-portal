"""Manual run trigger, cancellation, history, and live SSE streaming."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import require_auth
from ..database import get_db
from ..runner import RunOptions, get_runner

router = APIRouter(prefix="/api", tags=["runs"], dependencies=[Depends(require_auth)])


class RunStartRequest(BaseModel):
    days: Optional[int] = Field(default=None, ge=1, le=14)
    offset: Optional[int] = Field(default=None, ge=0, le=14)
    refresh_hours: Optional[int] = Field(default=None, ge=0, le=168)
    norefresh: bool = False
    log_level: str = "default"  # default | debug | warning
    langdetect: Optional[bool] = None


@router.get("/runs/active")
def list_active_runs():
    return {"active": get_runner().list_active()}


@router.get("/profiles/{profile_id}/runs")
def list_profile_runs(profile_id: str, limit: int = Query(default=30, ge=1, le=200)):
    db = get_db()
    if not db.get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")
    active = get_runner().get_active_for_profile(profile_id)
    return {
        "profile_id": profile_id,
        "active_run_id": active.run_id if active else None,
        "runs": db.list_runs(profile_id, limit=limit),
    }


@router.post("/profiles/{profile_id}/runs", status_code=202)
async def start_profile_run(profile_id: str, payload: RunStartRequest):
    db = get_db()
    if not db.get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")
    if payload.log_level not in ("default", "debug", "warning"):
        raise HTTPException(status_code=400, detail="log_level must be default, debug, or warning")

    opts = RunOptions(
        days=payload.days,
        offset=payload.offset,
        refresh_hours=payload.refresh_hours,
        norefresh=payload.norefresh,
        log_level=payload.log_level,
        langdetect=payload.langdetect,
    )
    try:
        return await get_runner().start_run(profile_id=profile_id, trigger="manual", options=opts)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/profiles/{profile_id}/runs/cancel")
async def cancel_profile_run(profile_id: str):
    cancelled = await get_runner().cancel_run(profile_id)
    if not cancelled:
        raise HTTPException(status_code=404, detail=f"No active run for profile '{profile_id}'")
    return {"cancelled": True, "profile_id": profile_id}


@router.get("/runs/{run_id}")
def get_run_detail(run_id: int):
    record = get_db().get_run(run_id)
    if not record:
        raise HTTPException(status_code=404, detail="Run not found")
    return record


@router.delete("/runs/{run_id}")
def delete_run_record(run_id: int):
    if not get_db().delete_run(run_id):
        raise HTTPException(status_code=400, detail="Run not found or currently running")
    return {"deleted": run_id}


@router.get("/runs/{run_id}/stream")
async def stream_run_logs(run_id: int):
    runner = get_runner()

    async def event_generator():
        async for event in runner.stream_run(run_id):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
