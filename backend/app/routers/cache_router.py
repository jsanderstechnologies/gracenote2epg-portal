"""Cache inspection, selective clear, and XMLTV backup management endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..auth import require_auth
from ..cache_service import (
    clear_cache,
    delete_xmltv_backup,
    get_cache_overview,
    get_xmltv_backup_path,
    restore_xmltv_backup,
)
from ..database import get_db
from ..runner import get_runner

router = APIRouter(prefix="/api/profiles/{profile_id}/cache", tags=["cache"], dependencies=[Depends(require_auth)])


class ClearCacheRequest(BaseModel):
    scope: str  # guide | details | backups | all


def _ensure_profile(profile_id: str) -> None:
    if not get_db().get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")


@router.get("")
def cache_overview(profile_id: str):
    _ensure_profile(profile_id)
    return get_cache_overview(profile_id)


@router.post("/clear")
def clear_profile_cache(profile_id: str, payload: ClearCacheRequest):
    _ensure_profile(profile_id)
    if get_runner().get_active_for_profile(profile_id):
        raise HTTPException(status_code=409, detail="Cannot clear cache while a grab is running")
    try:
        result = clear_cache(profile_id, payload.scope)
        return {**result, "overview": get_cache_overview(profile_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/backups/{filename}/download")
def download_xmltv_backup(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    try:
        path = get_xmltv_backup_path(profile_id, filename)
        return FileResponse(path, media_type="application/xml", filename=filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/backups/{filename}/restore")
def restore_backup(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    if get_runner().get_active_for_profile(profile_id):
        raise HTTPException(status_code=409, detail="Cannot restore XMLTV backup while a grab is running")
    try:
        res = restore_xmltv_backup(profile_id, filename)
        return {**res, "overview": get_cache_overview(profile_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/backups/{filename}")
def remove_backup(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    try:
        delete_xmltv_backup(profile_id, filename)
        return {"deleted": filename, "overview": get_cache_overview(profile_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
