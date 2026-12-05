"""M3U playlist management, EPG channel mapping API, and combined M3U / XMLTV feed endpoints."""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel

from ..ai_match_service import (
    AiMatchError,
    ai_match_m3u_channels,
    apply_ai_matches,
    deep_match_single_channel,
    list_available_ai_models,
    test_ai_connection,
)
from ..auth import require_auth, require_xmltv_access
from ..database import get_db
from ..m3u_service import (
    auto_match_m3u_channels,
    auto_match_single_channel,
    create_or_update_m3u_source,
    create_or_update_stalker_source,
    delete_m3u_source,
    generate_combined_m3u,
    generate_combined_xmltv,
    get_all_epg_catalog,
    get_combined_summary,
    refresh_m3u_source,
    sort_m3u_channels_by_number,
)
from ..stalker_service import (
    StalkerClient,
    StalkerError,
    invalidate_stalker_token,
    normalize_stalker_config,
    probe_channel_stream,
    proxy_live_stream,
    resolve_stalker_stream_url,
)

api_router = APIRouter(prefix="/api/m3u", tags=["m3u"], dependencies=[Depends(require_auth)])
feed_router = APIRouter(tags=["combined-feeds"])

STREAM_SPEC_RE = re.compile(r"^(\d+)(?:\.[A-Za-z0-9]+)?$")


class M3uUrlSourceRequest(BaseModel):
    id: str
    name: str
    url: str
    auto_match: Optional[bool] = None


class M3uPasteSourceRequest(BaseModel):
    id: str
    name: str
    content: str
    auto_match: Optional[bool] = None


class StalkerTestRequest(BaseModel):
    portal_url: str
    mac: str
    username: str = ""
    password: str = ""
    serial_number: str = ""
    device_id: str = ""
    device_id2: str = ""
    signature: str = ""
    stb_type: str = "MAG250"
    timezone: str = "America/Chicago"
    stream_mode: str = "proxy"


class StalkerSourceRequest(StalkerTestRequest):
    id: str
    name: str
    auto_match: Optional[bool] = None


class M3uSourceUpdateRequest(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    enabled: Optional[bool] = None
    source_config: Optional[Dict[str, Any]] = None


class M3uChannelUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    custom_name: Optional[str] = None
    custom_logo: Optional[str] = None
    custom_chno: Optional[str] = None
    custom_group: Optional[str] = None
    epg_profile_id: Optional[str] = None
    epg_channel_id: Optional[str] = None
    sort_order: Optional[int] = None


class M3uBulkUpdateRequest(BaseModel):
    channel_ids: List[int]
    enabled: Optional[bool] = None
    clear_mapping: bool = False
    epg_profile_id: Optional[str] = None
    custom_group: Optional[str] = None


class M3uGroupsToggleRequest(BaseModel):
    groups: List[str]
    enabled: bool
    source_id: Optional[str] = None


class AutoMatchRequest(BaseModel):
    source_id: Optional[str] = None
    profile_ids: Optional[List[str]] = None
    groups: Optional[List[str]] = None
    match_by_number: bool = True
    overwrite_existing: bool = False


class M3uOutputConfigRequest(BaseModel):
    only_mapped_channels: bool = True
    use_epg_channel_number: bool = True
    use_epg_channel_name: bool = True
    use_epg_logo: bool = True
    epg_name_style: str = "clean"
    auto_match_on_import: bool = True


class AiMatchConfigRequest(BaseModel):
    provider: str = "gemini"
    api_key: Optional[str] = None
    clear_api_key: bool = False
    base_url: str = ""
    model: str = ""
    min_confidence: float = 0.75
    batch_size: int = 20


class AiMatchRunRequest(BaseModel):
    source_id: Optional[str] = None
    profile_ids: Optional[List[str]] = None
    groups: Optional[List[str]] = None
    overwrite_existing: bool = False
    dry_run: bool = True
    min_confidence: Optional[float] = None
    max_channels: int = 250


class AiMatchApplyItem(BaseModel):
    channel_id: int
    epg_profile_id: str
    epg_channel_id: str


class AiMatchApplyRequest(BaseModel):
    matches: List[AiMatchApplyItem]


# ----- Authenticated Management API -----


@api_router.get("/summary")
def m3u_summary():
    return {
        "summary": get_combined_summary(),
        "sources": get_db().list_m3u_sources(),
    }


@api_router.get("/output-config")
def get_output_config():
    return get_db().get_m3u_output_config()


@api_router.put("/output-config")
def put_output_config(payload: M3uOutputConfigRequest):
    try:
        cfg = get_db().save_m3u_output_config(payload.model_dump())
        return {"output_config": cfg, "summary": get_combined_summary()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/sources")
def list_sources():
    return {"sources": get_db().list_m3u_sources()}


@api_router.post("/sources/url", status_code=201)
def add_url_source(payload: M3uUrlSourceRequest):
    try:
        return create_or_update_m3u_source(
            source_id=payload.id,
            name=payload.name,
            source_type="url",
            url=payload.url,
            auto_match=payload.auto_match,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch M3U URL: {exc}") from exc


@api_router.post("/sources/paste", status_code=201)
def add_paste_source(payload: M3uPasteSourceRequest):
    try:
        return create_or_update_m3u_source(
            source_id=payload.id,
            name=payload.name,
            source_type="upload",
            raw_content=payload.content,
            auto_match=payload.auto_match,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.post("/sources/upload", status_code=201)
async def upload_m3u_source(
    id: str = Form(...),
    name: str = Form(...),
    file: UploadFile = File(...),
    auto_match: Optional[bool] = Form(default=None),
):
    raw = await file.read()
    try:
        text = raw.decode("utf-8", errors="replace")
        return create_or_update_m3u_source(
            source_id=id,
            name=name,
            source_type="upload",
            raw_content=text,
            auto_match=auto_match,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.post("/sources/stalker/test")
def test_stalker_source(payload: StalkerTestRequest):
    try:
        client = StalkerClient(payload.model_dump())
        return client.test_connection()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except StalkerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Stalker portal error: {exc}") from exc


@api_router.post("/sources/stalker", status_code=201)
def add_stalker_source(payload: StalkerSourceRequest):
    try:
        cfg = payload.model_dump(exclude={"id", "name", "auto_match"})
        return create_or_update_stalker_source(
            source_id=payload.id,
            name=payload.name,
            stalker_config=cfg,
            auto_match=payload.auto_match,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except StalkerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load Stalker portal: {exc}") from exc


@api_router.put("/sources/{source_id}")
def update_source(source_id: str, payload: M3uSourceUpdateRequest):
    db = get_db()
    existing = db.get_m3u_source(source_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"M3U source '{source_id}' not found")

    new_url = payload.url
    new_cfg = payload.source_config
    if new_cfg is not None and existing["source_type"] == "stalker":
        try:
            existing_cfg = dict(existing.get("source_config") or {})
            preserved_disabled = existing_cfg.get("disabled_groups")
            merged = dict(existing_cfg)
            merged.update(new_cfg)
            new_cfg = normalize_stalker_config(merged)
            if isinstance(preserved_disabled, list) and preserved_disabled:
                new_cfg["disabled_groups"] = preserved_disabled
            new_url = new_cfg["portal_url"]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        invalidate_stalker_token(source_id)

    updated = db.update_m3u_source(
        source_id=source_id,
        name=payload.name,
        url=new_url,
        enabled=payload.enabled,
        source_config=new_cfg,
    )
    return updated


@api_router.post("/sources/{source_id}/refresh")
def refresh_source(source_id: str):
    try:
        return refresh_m3u_source(source_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to refresh M3U URL: {exc}") from exc


@api_router.delete("/sources/{source_id}")
def remove_source(source_id: str):
    try:
        delete_m3u_source(source_id)
        return {"deleted": source_id}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api_router.get("/channels")
def list_channels(
    source_id: Optional[str] = Query(default=None),
    group: str = Query(default=""),
    status: str = Query(default="all"),  # all | mapped | unmapped | disabled
    q: str = Query(default=""),
    include_disabled_groups: bool = Query(default=False),
):
    db = get_db()
    all_ch = db.list_m3u_channels(source_id=source_id)

    disabled_by_source: Dict[str, set[str]] = {}
    if not include_disabled_groups:
        for src in db.list_m3u_sources():
            d_list = (src.get("source_config") or {}).get("disabled_groups") or []
            disabled_by_source[src["id"]] = {str(g).strip() for g in d_list if str(g).strip()}

    visible_pool = []
    for ch in all_ch:
        src_group = (ch.get("group_title") or "").strip() or "Uncategorized"
        if not include_disabled_groups and src_group in disabled_by_source.get(ch["source_id"], set()):
            continue
        visible_pool.append(ch)

    groups = sorted(
        {
            g
            for c in visible_pool
            for g in ((c.get("group_title") or "").strip(), (c.get("custom_group") or "").strip())
            if g
        }
    )
    output_groups = sorted(
        {
            ((c.get("custom_group") or "").strip() or (c.get("group_title") or "").strip())
            for c in visible_pool
            if ((c.get("custom_group") or "").strip() or (c.get("group_title") or "").strip())
        }
    )

    q_low = q.strip().lower()
    grp = group.strip()
    filtered = []
    for ch in visible_pool:
        is_mapped = bool(ch.get("epg_profile_id") and ch.get("epg_channel_id"))
        if status == "mapped" and not is_mapped:
            continue
        if status == "unmapped" and is_mapped:
            continue
        if status == "disabled" and ch["enabled"]:
            continue
        src_group = (ch.get("group_title") or "").strip()
        out_group = (ch.get("custom_group") or "").strip()
        if grp and src_group != grp and out_group != grp:
            continue
        if q_low:
            hay = " ".join(
                [
                    ch.get("name", ""),
                    ch.get("custom_name", ""),
                    ch.get("tvg_id", ""),
                    ch.get("tvg_chno", ""),
                    ch.get("custom_chno", ""),
                    src_group,
                    out_group,
                    ch.get("epg_profile_id") or "",
                    ch.get("epg_channel_id") or "",
                ]
            ).lower()
            if q_low not in hay:
                continue
        filtered.append(ch)

    ordered = sort_m3u_channels_by_number(filtered)

    return {
        "total": len(visible_pool),
        "filtered": len(ordered),
        "groups": groups,
        "output_groups": output_groups,
        "channels": ordered,
        "summary": get_combined_summary(),
    }


@api_router.put("/channels/{channel_id}")
def update_channel(channel_id: int, payload: M3uChannelUpdateRequest):
    updates = payload.model_dump(exclude_unset=True)
    db = get_db()
    existing = db.get_m3u_channel(channel_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"Channel {channel_id} not found")
    # Validate profile exists if setting epg_profile_id
    pid = updates.get("epg_profile_id")
    if pid:
        if not db.get_profile(pid):
            raise HTTPException(status_code=400, detail=f"EPG profile '{pid}' not found")
    auto_matched = False
    # When enabling an unmapped channel via PUT, run local deep search (Stages 1+2) first;
    # only enable if an EPG channel is found (or explicitly supplied).
    if updates.get("enabled") is True:
        eff_pid = updates["epg_profile_id"] if "epg_profile_id" in updates else existing.get("epg_profile_id")
        eff_ecid = updates["epg_channel_id"] if "epg_channel_id" in updates else existing.get("epg_channel_id")
        if not ((eff_pid or "").strip() and (eff_ecid or "").strip()):
            deep_applied = deep_match_single_channel(
                channel_id, use_ai=False, apply_and_enable=True
            )
            if not deep_applied["matched"]:
                raise HTTPException(
                    status_code=400,
                    detail="No automatic EPG match found. Assign an EPG channel to enable this channel.",
                )
            other_updates = {k: v for k, v in updates.items() if k != "enabled"}
            ch_out = db.update_m3u_channel(channel_id, other_updates) if other_updates else deep_applied["channel"]
            return {
                "channel": ch_out,
                "auto_matched": True,
                "match_method": deep_applied["match_method"],
                "match_reason": deep_applied["match_reason"],
                "summary": get_combined_summary(),
            }
    updated = db.update_m3u_channel(channel_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Channel {channel_id} not found")
    return {"channel": updated, "auto_matched": auto_matched, "summary": get_combined_summary()}


class DeepMatchChannelRequest(BaseModel):
    profile_ids: Optional[List[str]] = None
    use_ai: bool = True
    apply_and_enable: bool = True


@api_router.post("/channels/{channel_id}/deep-match")
async def deep_match_channel(
    channel_id: int,
    payload: Optional[DeepMatchChannelRequest] = None,
):
    req = payload or DeepMatchChannelRequest()
    try:
        res = await run_in_threadpool(
            deep_match_single_channel,
            channel_id,
            req.profile_ids,
            req.use_ai,
            req.apply_and_enable,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {**res, "summary": get_combined_summary()}


@api_router.post("/channels/{channel_id}/test-stream")
async def test_channel_stream(channel_id: int):
    ch = get_db().get_m3u_channel(channel_id)
    if not ch:
        raise HTTPException(status_code=404, detail=f"Channel {channel_id} not found")
    return await run_in_threadpool(probe_channel_stream, ch)


@api_router.post("/channels/bulk")
def bulk_update_channels(payload: M3uBulkUpdateRequest):
    updates: Dict[str, Any] = {}
    if payload.enabled is not None:
        updates["enabled"] = payload.enabled
    if payload.custom_group is not None:
        updates["custom_group"] = payload.custom_group.strip()
    if payload.clear_mapping:
        updates["epg_profile_id"] = None
        updates["epg_channel_id"] = ""
    elif payload.epg_profile_id is not None:
        if payload.epg_profile_id and not get_db().get_profile(payload.epg_profile_id):
            raise HTTPException(status_code=400, detail=f"EPG profile '{payload.epg_profile_id}' not found")
        updates["epg_profile_id"] = payload.epg_profile_id or None

    changed = get_db().bulk_update_m3u_channels(payload.channel_ids, updates)
    return {"updated": changed, "summary": get_combined_summary()}


@api_router.get("/groups")
def list_groups(source_id: Optional[str] = Query(default=None)):
    return {
        "groups": get_db().list_m3u_groups(source_id=source_id or None),
        "summary": get_combined_summary(),
    }


@api_router.post("/groups/toggle")
def toggle_groups(payload: M3uGroupsToggleRequest):
    updated = get_db().set_m3u_groups_enabled(
        groups=payload.groups,
        enabled=payload.enabled,
        source_id=payload.source_id or None,
    )
    return {
        "updated": updated,
        "groups": get_db().list_m3u_groups(source_id=payload.source_id or None),
        "summary": get_combined_summary(),
    }


@api_router.post("/auto-match")
def run_auto_match(payload: AutoMatchRequest):
    result = auto_match_m3u_channels(
        source_id=payload.source_id or None,
        profile_ids=payload.profile_ids,
        match_by_number=payload.match_by_number,
        overwrite_existing=payload.overwrite_existing,
        groups=payload.groups,
    )
    return {**result, "summary": get_combined_summary()}


@api_router.get("/ai-config")
def get_ai_config():
    return get_db().get_ai_match_config(include_secret=False)


@api_router.put("/ai-config")
def put_ai_config(payload: AiMatchConfigRequest):
    try:
        return get_db().save_ai_match_config(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.post("/ai-config/models")
async def get_ai_models(payload: Optional[AiMatchConfigRequest] = None):
    try:
        override = payload.model_dump() if payload is not None else None
        return await run_in_threadpool(list_available_ai_models, override)
    except AiMatchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load AI models: {exc}") from exc


@api_router.post("/ai-config/test")
async def test_ai_config(payload: Optional[AiMatchConfigRequest] = None):
    try:
        override = payload.model_dump() if payload is not None else None
        return await run_in_threadpool(test_ai_connection, override)
    except AiMatchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI connection test failed: {exc}") from exc


@api_router.post("/ai-match")
async def run_ai_match(payload: AiMatchRunRequest):
    try:
        result = await run_in_threadpool(
            ai_match_m3u_channels,
            payload.source_id or None,
            payload.profile_ids,
            payload.groups,
            payload.overwrite_existing,
            payload.dry_run,
            payload.min_confidence,
            payload.max_channels,
        )
        return {**result, "summary": get_combined_summary()}
    except AiMatchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI matching failed: {exc}") from exc


@api_router.post("/ai-match/stream")
async def stream_ai_match(payload: AiMatchRunRequest):
    """Stream real-time AI matching action logs + final result as Server-Sent Events (SSE)."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Optional[Tuple[str, Dict[str, Any]]]] = asyncio.Queue()

    def _push(event_type: str, data: Dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, (event_type, data))

    def _log_cb(level: str, message: str) -> None:
        _push(
            "log",
            {
                "ts": datetime.now().strftime("%H:%M:%S"),
                "level": level,
                "message": message,
            },
        )

    def _worker() -> None:
        try:
            res = ai_match_m3u_channels(
                source_id=payload.source_id or None,
                profile_ids=payload.profile_ids,
                groups=payload.groups,
                overwrite_existing=payload.overwrite_existing,
                dry_run=payload.dry_run,
                min_confidence=payload.min_confidence,
                max_channels=payload.max_channels,
                log_cb=_log_cb,
            )
            _push("result", {**res, "summary": get_combined_summary()})
        except AiMatchError as exc:
            _push("error", {"detail": str(exc)})
        except Exception as exc:
            _push("error", {"detail": f"AI matching failed: {exc}"})
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=_worker, daemon=True, name="ai-match-stream").start()

    async def event_gen():
        while True:
            item = await queue.get()
            if item is None:
                break
            ev_type, data = item
            yield f"event: {ev_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@api_router.post("/ai-match/apply")
def apply_ai_match_suggestions(payload: AiMatchApplyRequest):
    applied = apply_ai_matches([m.model_dump() for m in payload.matches])
    return {"applied": applied, "summary": get_combined_summary()}


@api_router.get("/epg-catalog")
def epg_catalog():
    return get_all_epg_catalog()


# ----- Public Combined M3U & Combined XMLTV Feeds -----


def _build_base_url(request: Request) -> str:
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    if forwarded_host:
        scheme = forwarded_proto or request.url.scheme or "http"
        return f"{scheme}://{forwarded_host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _build_epg_url(request: Request) -> str:
    base = _build_base_url(request)
    key = request.query_params.get("key")
    suffix = f"?key={key}" if key else ""
    return f"{base}/xmltv/combined.xml{suffix}"


@feed_router.get("/playlist.m3u", dependencies=[Depends(require_xmltv_access)])
@feed_router.get("/m3u/combined.m3u", dependencies=[Depends(require_xmltv_access)])
def serve_combined_m3u(request: Request):
    base = _build_base_url(request)
    api_key = request.query_params.get("key") or ""
    m3u_text = generate_combined_m3u(
        epg_url=_build_epg_url(request),
        base_url=base,
        api_key=api_key,
    )
    return Response(
        content=m3u_text,
        media_type="audio/x-mpegurl; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="playlist.m3u"',
            "Cache-Control": "no-cache",
        },
    )


@feed_router.api_route(
    "/stalker/play/{stream_spec}",
    methods=["GET", "HEAD"],
    dependencies=[Depends(require_xmltv_access)],
)
async def serve_stalker_stream(
    request: Request,
    stream_spec: str,
    mode: Optional[str] = Query(default=None),
):
    """Resolve a fresh Stalker/Ministra stream link via create_link and redirect or proxy it."""
    m = STREAM_SPEC_RE.match(stream_spec)
    if not m:
        raise HTTPException(status_code=404, detail="Stream not found")

    channel_id = int(m.group(1))
    ch = get_db().get_m3u_channel(channel_id)
    if not ch or not ch["enabled"] or not ch["source_enabled"]:
        raise HTTPException(status_code=404, detail="Channel not found or disabled")

    # VLC/FFmpeg often send HEAD to probe before GET; answer immediately without burning a one-time play_token
    if request.method == "HEAD":
        return Response(
            status_code=200,
            media_type="video/mp2t",
            headers={"Cache-Control": "no-store", "Accept-Ranges": "none"},
        )

    try:
        target_url, mag_headers, stalker_mode = await run_in_threadpool(resolve_stalker_stream_url, ch)
    except StalkerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to resolve Stalker stream: {exc}") from exc

    effective_mode = (mode or stalker_mode or "proxy").strip().lower()
    if effective_mode != "proxy":
        return RedirectResponse(url=target_url, status_code=302)

    return await proxy_live_stream(
        target_url,
        mag_headers,
        try_lavf_fallback=True,
        resolve_fn=lambda: resolve_stalker_stream_url(ch),
        source_id=ch.get("source_id") or "",
    )


@feed_router.get("/xmltv/combined.xml", dependencies=[Depends(require_xmltv_access)])
def serve_combined_xmltv(scope: str = Query(default="mapped")):
    if scope not in ("mapped", "all"):
        raise HTTPException(status_code=400, detail="scope must be 'mapped' or 'all'")
    xml_bytes = generate_combined_xmltv(scope=scope)
    return Response(
        content=xml_bytes,
        media_type="application/xml; charset=utf-8",
        headers={
            "Content-Disposition": 'inline; filename="combined.xml"',
            "Cache-Control": "no-cache",
        },
    )


@feed_router.get("/xmltv/combined.xml.gz", dependencies=[Depends(require_xmltv_access)])
def serve_combined_xmltv_gz(scope: str = Query(default="mapped")):
    if scope not in ("mapped", "all"):
        raise HTTPException(status_code=400, detail="scope must be 'mapped' or 'all'")
    xml_bytes = generate_combined_xmltv(scope=scope)
    compressed = gzip.compress(xml_bytes, compresslevel=6)
    return Response(
        content=compressed,
        media_type="application/gzip",
        headers={
            "Content-Disposition": 'inline; filename="combined.xml.gz"',
            "Cache-Control": "no-cache",
        },
    )
