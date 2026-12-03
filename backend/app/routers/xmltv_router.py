"""Public HTTP XMLTV feed endpoints and authenticated EPG inspector API."""

from __future__ import annotations

import gzip
from email.utils import formatdate
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse

from ..auth import require_auth, require_xmltv_access
from ..database import get_db
from ..profiles import profile_paths, validate_profile_id
from ..xmltv_service import (
    browse_xmltv_channels,
    browse_xmltv_programmes,
    get_xmltv_summary,
)

feed_router = APIRouter(tags=["xmltv-feed"])
epg_api_router = APIRouter(
    prefix="/api/profiles/{profile_id}/epg",
    tags=["epg-inspector"],
    dependencies=[Depends(require_auth)],
)


def _serve_xmltv(profile_id: str, gzipped: bool = False):
    try:
        clean_id = validate_profile_id(profile_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Profile not found") from exc

    if not get_db().get_profile(clean_id):
        raise HTTPException(status_code=404, detail=f"Profile '{clean_id}' not found")

    xmltv_file = profile_paths(clean_id)["xmltv_file"]
    if not xmltv_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"XMLTV guide not generated yet for profile '{clean_id}'. Run a grab first.",
        )

    st = xmltv_file.stat()
    etag = f'"{st.st_mtime_ns}-{st.st_size}"'
    last_mod = formatdate(st.st_mtime, usegmt=True)
    headers = {
        "ETag": etag,
        "Last-Modified": last_mod,
        "Cache-Control": "no-cache",
    }

    if gzipped:
        compressed = gzip.compress(xmltv_file.read_bytes(), compresslevel=6)
        filename = "xmltv.xml.gz" if clean_id == "default" else f"{clean_id}.xml.gz"
        headers["Content-Disposition"] = f'inline; filename="{filename}"'
        return Response(content=compressed, media_type="application/gzip", headers=headers)

    filename = "xmltv.xml" if clean_id == "default" else f"{clean_id}.xml"
    return FileResponse(
        path=xmltv_file,
        media_type="application/xml; charset=utf-8",
        filename=filename,
        headers=headers,
    )


@feed_router.get("/xmltv.xml", dependencies=[Depends(require_xmltv_access)])
def get_default_xmltv(profile: str = Query(default="default")):
    return _serve_xmltv(profile, gzipped=False)


@feed_router.get("/xmltv.xml.gz", dependencies=[Depends(require_xmltv_access)])
def get_default_xmltv_gz(profile: str = Query(default="default")):
    return _serve_xmltv(profile, gzipped=True)


@feed_router.get("/xmltv/{profile_id}.xml", dependencies=[Depends(require_xmltv_access)])
def get_profile_xmltv(profile_id: str):
    return _serve_xmltv(profile_id, gzipped=False)


@feed_router.get("/xmltv/{profile_id}.xml.gz", dependencies=[Depends(require_xmltv_access)])
def get_profile_xmltv_gz(profile_id: str):
    return _serve_xmltv(profile_id, gzipped=True)


# ----- Authenticated EPG Inspector API -----


def _ensure_profile(profile_id: str) -> None:
    if not get_db().get_profile(profile_id):
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")


@epg_api_router.get("/summary")
def epg_summary(profile_id: str):
    _ensure_profile(profile_id)
    return get_xmltv_summary(profile_id)


@epg_api_router.get("/channels")
def epg_channels(profile_id: str, q: str = Query(default="")):
    _ensure_profile(profile_id)
    return {"channels": browse_xmltv_channels(profile_id, query=q)}


@epg_api_router.get("/programmes")
def epg_programmes(
    profile_id: str,
    channel_id: Optional[str] = Query(default=None),
    q: str = Query(default=""),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    _ensure_profile(profile_id)
    return browse_xmltv_programmes(
        profile_id=profile_id,
        channel_id=channel_id,
        query=q,
        limit=limit,
        offset=offset,
    )
