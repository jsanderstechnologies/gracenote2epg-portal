"""Configuration, lineup detection, TVheadend test, and config backup endpoints."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..auth import require_auth
from ..database import get_db
from ..integrations import detect_lineup, search_lineups, test_tvheadend_connection
from ..profiles import (
    create_manual_config_backup,
    delete_config_backup,
    ensure_profile_dirs,
    get_config_backup_path,
    list_config_backups,
    read_config,
    restore_config_backup,
    save_config,
    save_raw_config_xml,
)

router = APIRouter(prefix="/api", tags=["config"], dependencies=[Depends(require_auth)])


class ImageSourceItem(BaseModel):
    url: str
    enabled: bool = False


class ConfigUpdateRequest(BaseModel):
    settings: Dict[str, Any]
    image_sources: List[ImageSourceItem]


class RawXmlUpdateRequest(BaseModel):
    raw_xml: str


class LineupDetectRequest(BaseModel):
    postal_code: str
    lineupid: str = "auto"


class TvhTestRequest(BaseModel):
    url: str = "127.0.0.1"
    port: str = "9981"
    username: Optional[str] = None
    password: Optional[str] = None


def _ensure_profile(profile_id: str) -> None:
    if not get_db().get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")


@router.get("/profiles/{profile_id}/config")
def get_profile_config(profile_id: str):
    _ensure_profile(profile_id)
    data = read_config(profile_id)
    data["backups"] = list_config_backups(profile_id)
    return data


@router.put("/profiles/{profile_id}/config")
def put_profile_config(profile_id: str, payload: ConfigUpdateRequest):
    _ensure_profile(profile_id)
    try:
        updated = save_config(
            profile_id,
            payload.settings,
            [item.model_dump() for item in payload.image_sources],
        )
        updated["backups"] = list_config_backups(profile_id)
        return updated
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/profiles/{profile_id}/config/raw")
def put_profile_raw_config(profile_id: str, payload: RawXmlUpdateRequest):
    _ensure_profile(profile_id)
    try:
        updated = save_raw_config_xml(profile_id, payload.raw_xml)
        updated["backups"] = list_config_backups(profile_id)
        return updated
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/profiles/{profile_id}/config/download")
def download_active_config(profile_id: str):
    _ensure_profile(profile_id)
    cfg_file = ensure_profile_dirs(profile_id)["config_file"]
    filename = "gracenote2epg.xml" if profile_id == "default" else f"gracenote2epg-{profile_id}.xml"
    return FileResponse(cfg_file, media_type="application/xml", filename=filename)


@router.post("/profiles/{profile_id}/config/import")
async def import_xml_config(profile_id: str, file: UploadFile = File(...)):
    _ensure_profile(profile_id)
    raw = await file.read()
    try:
        raw_xml = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded XML") from exc
    try:
        updated = save_raw_config_xml(profile_id, raw_xml)
        updated["backups"] = list_config_backups(profile_id)
        return updated
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/profiles/{profile_id}/config/backups", status_code=201)
def create_backup_snapshot(profile_id: str):
    _ensure_profile(profile_id)
    created = create_manual_config_backup(profile_id)
    return {"created": created, "backups": list_config_backups(profile_id)}


@router.get("/profiles/{profile_id}/config/backups/{filename}/download")
def download_config_backup(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    try:
        path = get_config_backup_path(profile_id, filename)
        return FileResponse(path, media_type="application/xml", filename=filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/profiles/{profile_id}/config/backups/{filename}/restore")
def restore_backup(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    try:
        updated = restore_config_backup(profile_id, filename)
        updated["backups"] = list_config_backups(profile_id)
        return updated
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/profiles/{profile_id}/config/backups/{filename}")
def remove_config_backup(profile_id: str, filename: str):
    _ensure_profile(profile_id)
    try:
        delete_config_backup(profile_id, filename)
        return {"deleted": filename, "backups": list_config_backups(profile_id)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class LineupSearchRequest(BaseModel):
    postal_code: str


@router.post("/tools/detect-lineup")
def tool_detect_lineup(payload: LineupDetectRequest):
    try:
        return detect_lineup(payload.postal_code, payload.lineupid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tools/search-lineups")
def tool_search_lineups(payload: LineupSearchRequest):
    try:
        return search_lineups(payload.postal_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Lineup search failed: {exc}") from exc


@router.post("/tools/test-tvh")
def tool_test_tvh(payload: TvhTestRequest):
    return test_tvheadend_connection(
        url=payload.url,
        port=payload.port,
        username=payload.username or None,
        password=payload.password or None,
    )
