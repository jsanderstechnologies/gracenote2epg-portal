"""Full portal backup export, preview, and restore endpoints."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile

from ..auth import require_auth
from ..backup_service import (
    export_portal_backup,
    preview_portal_backup,
    restore_portal_backup,
)

router = APIRouter(prefix="/api/backup", tags=["backup"], dependencies=[Depends(require_auth)])


@router.get("/export")
def download_portal_backup(profile_id: Optional[str] = Query(default=None)):
    try:
        bundle = export_portal_backup(profile_id=profile_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = f"-{profile_id}" if profile_id else "-full"
    filename = f"gracenote2epg-backup{suffix}-{ts}.json"
    content = json.dumps(bundle, indent=2) + "\n"
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/preview")
async def preview_backup_upload(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        return preview_portal_backup(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/restore")
async def restore_backup_upload(
    file: UploadFile = File(...),
    mode: str = Form(default="merge"),
):
    raw = await file.read()
    try:
        return restore_portal_backup(raw, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
