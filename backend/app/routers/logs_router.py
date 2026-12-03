"""Log file listing, tailing, filtering, and download endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from ..auth import require_auth
from ..database import get_db
from ..logs_service import list_log_files, read_log_tail, resolve_log_file

router = APIRouter(prefix="/api/profiles/{profile_id}/logs", tags=["logs"], dependencies=[Depends(require_auth)])


def _ensure_profile(profile_id: str) -> None:
    if not get_db().get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")


@router.get("")
def get_log_files(profile_id: str):
    _ensure_profile(profile_id)
    return {"files": list_log_files(profile_id)}


@router.get("/tail")
def tail_log(
    profile_id: str,
    filename: str = Query(default="gracenote2epg.log"),
    lines: int = Query(default=500, ge=10, le=5000),
    level: str = Query(default=""),
    search: str = Query(default=""),
):
    _ensure_profile(profile_id)
    try:
        return read_log_tail(profile_id, filename=filename, lines=lines, level=level, search=search)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{filename}/download")
def download_log(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    try:
        path = resolve_log_file(profile_id, filename)
        return FileResponse(path, media_type="text/plain", filename=filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
