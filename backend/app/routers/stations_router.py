"""Interactive station discovery and slist filter endpoints."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import require_auth
from ..database import get_db
from ..profiles import update_station_filter
from ..xmltv_service import discover_local_stations, fetch_live_stations

router = APIRouter(prefix="/api/profiles/{profile_id}/stations", tags=["stations"], dependencies=[Depends(require_auth)])


class StationFilterRequest(BaseModel):
    station_ids: List[str]


def _ensure_profile(profile_id: str) -> None:
    if not get_db().get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")


@router.get("")
def get_stations(profile_id: str):
    _ensure_profile(profile_id)
    return discover_local_stations(profile_id)


@router.post("/fetch-live")
def fetch_stations_live(profile_id: str):
    _ensure_profile(profile_id)
    try:
        return fetch_live_stations(profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Live Gracenote fetch failed: {exc}") from exc


@router.put("/filter")
def save_station_filter(profile_id: str, payload: StationFilterRequest):
    _ensure_profile(profile_id)
    try:
        updated = update_station_filter(profile_id, payload.station_ids)
        return {
            "slist": updated["settings"].get("slist", ""),
            "count": len([s for s in updated["settings"].get("slist", "").split(",") if s.strip()]),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
