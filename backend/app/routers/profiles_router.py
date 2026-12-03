"""Profile CRUD and dashboard overview endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import require_auth
from ..cache_service import get_cache_overview
from ..database import get_db
from ..profiles import (
    create_new_profile,
    delete_existing_profile,
    read_config,
)
from ..runner import get_runner
from ..scheduler import get_scheduler
from ..xmltv_service import get_xmltv_summary

router = APIRouter(prefix="/api/profiles", tags=["profiles"], dependencies=[Depends(require_auth)])


class ProfileCreateRequest(BaseModel):
    id: str
    name: str
    description: str = ""
    clone_from: Optional[str] = None


class ProfileUpdateRequest(BaseModel):
    name: str
    description: str = ""


def _enrich_profile(prof: dict) -> dict:
    pid = prof["id"]
    db = get_db()
    runner = get_runner()
    sched_mgr = get_scheduler()

    cfg = read_config(pid)
    xmltv = get_xmltv_summary(pid)
    sched = db.get_schedule(pid)
    recent = db.list_runs(pid, limit=1)
    active = runner.get_active_for_profile(pid)

    return {
        **prof,
        "zipcode": cfg["settings"].get("zipcode", ""),
        "lineupid": cfg["settings"].get("lineupid", "auto"),
        "days": cfg["settings"].get("days", 7),
        "xmltv": xmltv,
        "schedule": {
            **(sched or {}),
            "next_run_at": sched_mgr.get_next_run_for_profile(pid),
        },
        "last_run": recent[0] if recent else None,
        "is_running": active is not None,
        "active_run_id": active.run_id if active else None,
        "xmltv_url": "/xmltv.xml" if pid == "default" else f"/xmltv/{pid}.xml",
        "xmltv_gz_url": "/xmltv.xml.gz" if pid == "default" else f"/xmltv/{pid}.xml.gz",
    }


@router.get("")
def list_profiles():
    db = get_db()
    profiles = db.list_profiles()
    return {"profiles": [_enrich_profile(p) for p in profiles]}


@router.post("", status_code=201)
def create_profile(payload: ProfileCreateRequest):
    try:
        prof = create_new_profile(
            profile_id=payload.id,
            name=payload.name,
            description=payload.description,
            clone_from=payload.clone_from,
        )
        get_scheduler().reload()
        return _enrich_profile(prof)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{profile_id}/dashboard")
def profile_dashboard(profile_id: str):
    db = get_db()
    prof = db.get_profile(profile_id)
    if not prof:
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")
    enriched = _enrich_profile(prof)
    enriched["recent_runs"] = db.list_runs(profile_id, limit=8)
    enriched["cache"] = get_cache_overview(profile_id)
    return enriched


@router.put("/{profile_id}")
def update_profile(profile_id: str, payload: ProfileUpdateRequest):
    db = get_db()
    if not db.get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")
    updated = db.update_profile(profile_id, payload.name.strip() or profile_id, payload.description.strip())
    return _enrich_profile(updated)  # type: ignore[arg-type]


@router.delete("/{profile_id}")
def delete_profile(profile_id: str):
    if get_runner().get_active_for_profile(profile_id):
        raise HTTPException(status_code=409, detail="Cannot delete profile while a grab is running")
    try:
        delete_existing_profile(profile_id)
        get_scheduler().reload()
        return {"deleted": profile_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
