"""Xtream Codes API endpoints (player_api.php, xmltv.php, get.php, /live/...) + config API."""

from __future__ import annotations

import re
import secrets
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from ..auth import require_auth
from ..database import get_db
from ..m3u_service import generate_combined_m3u, generate_combined_xmltv
from ..stalker_service import StalkerError, proxy_live_stream, resolve_stalker_stream_url
from ..xtream_service import (
    build_auth_response,
    extract_proxy_headers,
    get_live_categories,
    get_live_streams,
    get_stream_epg_listings,
    verify_xtream_credentials,
)

config_router = APIRouter(prefix="/api/xtream", tags=["xtream-config"], dependencies=[Depends(require_auth)])
xtream_router = APIRouter(tags=["xtream-codes"])

STREAM_SPEC_RE = re.compile(r"^(\d+)(?:\.[A-Za-z0-9]+)?$")


class XtreamConfigUpdate(BaseModel):
    enabled: bool
    username: str
    password: str
    stream_mode: str = "redirect"


# ----- Authenticated Portal Config API -----


@config_router.get("/config")
def get_xtream_settings():
    return get_db().get_xtream_config()


@config_router.put("/config")
def update_xtream_settings(payload: XtreamConfigUpdate):
    try:
        return get_db().save_xtream_config(
            enabled=payload.enabled,
            username=payload.username,
            password=payload.password,
            stream_mode=payload.stream_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@config_router.post("/regenerate-password")
def regenerate_xtream_password():
    db = get_db()
    cfg = db.get_xtream_config()
    return db.save_xtream_config(
        enabled=cfg["enabled"],
        username=cfg["username"],
        password=secrets.token_hex(6),
        stream_mode=cfg["stream_mode"],
    )


# ----- Standard Xtream Codes Client Endpoints -----


async def _extract_params(request: Request) -> dict:
    params = dict(request.query_params)
    if request.method == "POST":
        try:
            form = await request.form()
            for k, v in form.items():
                if k not in params:
                    params[k] = str(v)
        except Exception:
            pass
    return params


@xtream_router.api_route("/player_api.php", methods=["GET", "POST"])
async def player_api(request: Request):
    params = await _extract_params(request)
    username = params.get("username", "")
    password = params.get("password", "")
    action = (params.get("action") or "").strip().lower()

    ok, _ = verify_xtream_credentials(username, password)
    if not ok:
        return JSONResponse({"user_info": {"auth": 0}}, status_code=200)

    if not action:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
        host_header = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.hostname or "localhost"
        if ":" in host_header and not host_header.endswith("]"):
            host_only, port_str = host_header.rsplit(":", 1)
        else:
            host_only = host_header
            port_str = str(request.url.port or (443 if scheme == "https" else 80))
        return build_auth_response(username, password, host_only, port_str, scheme)

    if action == "get_live_categories":
        return get_live_categories()

    if action == "get_live_streams":
        cat_id = params.get("category_id")
        return get_live_streams(category_id=cat_id)

    if action in ("get_vod_categories", "get_vod_streams", "get_series_categories", "get_series"):
        return []

    if action == "get_short_epg":
        try:
            sid = int(params.get("stream_id", "0"))
            limit = int(params.get("limit", "4"))
        except ValueError:
            return {"epg_listings": []}
        return get_stream_epg_listings(sid, limit=max(1, min(limit, 50)), only_current_and_future=True)

    if action == "get_simple_data_table":
        try:
            sid = int(params.get("stream_id", "0"))
        except ValueError:
            return {"epg_listings": []}
        return get_stream_epg_listings(sid, limit=200, only_current_and_future=False)

    return []


@xtream_router.get("/xmltv.php")
def xtream_xmltv(
    username: str = Query(default=""),
    password: str = Query(default=""),
    scope: str = Query(default="mapped"),
):
    ok, _ = verify_xtream_credentials(username, password)
    if not ok:
        raise HTTPException(status_code=401, detail="Invalid Xtream credentials")
    if scope not in ("mapped", "all"):
        scope = "mapped"
    xml_bytes = generate_combined_xmltv(scope=scope)
    return Response(
        content=xml_bytes,
        media_type="application/xml; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="xmltv.xml"',
            "Cache-Control": "no-cache",
        },
    )


@xtream_router.get("/get.php")
def xtream_get_m3u(
    request: Request,
    username: str = Query(default=""),
    password: str = Query(default=""),
):
    ok, _ = verify_xtream_credentials(username, password)
    if not ok:
        raise HTTPException(status_code=401, detail="Invalid Xtream credentials")
    base = str(request.base_url).rstrip("/")
    epg_url = f"{base}/xmltv.php?username={username}&password={password}"
    m3u_text = generate_combined_m3u(
        epg_url=epg_url,
        base_url=base,
        xtream_creds=(username, password),
    )
    return Response(
        content=m3u_text,
        media_type="audio/x-mpegurl; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="playlist.m3u"',
            "Cache-Control": "no-cache",
        },
    )


async def _serve_live_stream(request: Request, username: str, password: str, stream_spec: str):
    ok, cfg = verify_xtream_credentials(username, password)
    if not ok:
        raise HTTPException(status_code=401, detail="Invalid Xtream credentials")

    m = STREAM_SPEC_RE.match(stream_spec)
    if not m:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_id = int(m.group(1))
    ch = get_db().get_m3u_channel(stream_id)
    if not ch or not ch["enabled"] or not ch["source_enabled"]:
        raise HTTPException(status_code=404, detail="Channel not found or disabled")

    if request.method == "HEAD":
        return Response(
            status_code=200,
            media_type="video/mp2t",
            headers={"Cache-Control": "no-store", "Accept-Ranges": "none"},
        )

    target_url = ch["stream_url"]
    req_headers = extract_proxy_headers(ch.get("extra_lines") or [])
    use_proxy = cfg["stream_mode"] == "proxy"

    if target_url.startswith("stalker://"):
        try:
            resolved_url, mag_headers, stalker_mode = await run_in_threadpool(
                resolve_stalker_stream_url, ch
            )
        except StalkerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Stalker stream resolution error: {exc}") from exc
        target_url = resolved_url
        if stalker_mode == "proxy":
            use_proxy = True
        for hk, hv in mag_headers.items():
            req_headers.setdefault(hk, hv)

    if not use_proxy:
        return RedirectResponse(url=target_url, status_code=302)

    is_stalker = (ch.get("stream_url") or "").startswith("stalker://")
    return await proxy_live_stream(
        target_url,
        req_headers,
        try_lavf_fallback=True,
        resolve_fn=(lambda: resolve_stalker_stream_url(ch)) if is_stalker else None,
        source_id=(ch.get("source_id") or "") if is_stalker else "",
    )


@xtream_router.api_route("/live/{username}/{password}/{stream_spec}", methods=["GET", "HEAD"])
async def xtream_live_stream(request: Request, username: str, password: str, stream_spec: str):
    return await _serve_live_stream(request, username, password, stream_spec)


@xtream_router.api_route("/{username}/{password}/{stream_spec}", methods=["GET", "HEAD"])
async def xtream_compact_stream(request: Request, username: str, password: str, stream_spec: str):
    # Only handle numeric stream IDs (e.g. /user/pass/42 or /user/pass/42.ts)
    if not STREAM_SPEC_RE.match(stream_spec):
        raise HTTPException(status_code=404, detail="Not found")
    return await _serve_live_stream(request, username, password, stream_spec)
