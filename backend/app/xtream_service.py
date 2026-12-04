"""Xtream Codes API helpers: categories, live streams, short/full EPG JSON, and header parsing."""

from __future__ import annotations

import base64
import hmac
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .database import get_db
from .m3u_service import (
    _epg_icon_lookup,
    _sort_m3u_output_channels,
    combined_channel_id,
)
from .profiles import profile_paths, validate_profile_id
from .settings import get_settings


def verify_xtream_credentials(username: str, password: str) -> Tuple[bool, Dict[str, Any]]:
    cfg = get_db().get_xtream_config()
    if not cfg["enabled"]:
        return False, cfg
    ok = hmac.compare_digest(username or "", cfg["username"]) and hmac.compare_digest(
        password or "", cfg["password"]
    )
    return ok, cfg


def build_auth_response(
    username: str,
    password: str,
    host: str,
    port: str,
    scheme: str,
) -> Dict[str, Any]:
    now_ts = int(time.time())
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tz = get_settings().timezone
    return {
        "user_info": {
            "username": username,
            "password": password,
            "message": "Gracenote2EPG Portal",
            "auth": 1,
            "status": "Active",
            "exp_date": None,
            "is_trial": "0",
            "active_cons": "0",
            "created_at": "1700000000",
            "max_connections": "10",
            "allowed_output_formats": ["ts", "m3u8"],
        },
        "server_info": {
            "url": host,
            "port": port,
            "https_port": port,
            "server_protocol": scheme,
            "rtmp_port": "1935",
            "timezone": tz,
            "timestamp_now": now_ts,
            "time_now": now_str,
            "process": True,
        },
    }


def _enabled_channels_and_categories() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, str]]:
    db = get_db()
    channels = _sort_m3u_output_channels(
        db.list_m3u_channels(only_enabled_sources=True, only_enabled_channels=True)
    )
    group_names = sorted(
        {
            (ch.get("custom_group") or ch.get("group_title") or ch.get("source_name") or "Uncategorized").strip()
            for ch in channels
        }
    )
    categories: List[Dict[str, Any]] = []
    name_to_id: Dict[str, str] = {}
    for idx, gname in enumerate(group_names, start=1):
        cid = str(idx)
        name_to_id[gname] = cid
        categories.append({"category_id": cid, "category_name": gname, "parent_id": 0})
    return channels, categories, name_to_id


def get_live_categories() -> List[Dict[str, Any]]:
    _, categories, _ = _enabled_channels_and_categories()
    return categories


def get_live_streams(category_id: Optional[str] = None) -> List[Dict[str, Any]]:
    channels, _, name_to_id = _enabled_channels_and_categories()
    mapped_profiles = {
        c["epg_profile_id"] for c in channels if c.get("epg_profile_id") and c.get("epg_channel_id")
    }
    epg_icons = _epg_icon_lookup(mapped_profiles)

    streams: List[Dict[str, Any]] = []
    for idx, ch in enumerate(channels, start=1):
        gname = (
            ch.get("custom_group") or ch.get("group_title") or ch.get("source_name") or "Uncategorized"
        ).strip()
        cat_id = name_to_id.get(gname, "1")
        if category_id and str(category_id) != cat_id:
            continue

        pid = ch.get("epg_profile_id")
        epg_cid = (ch.get("epg_channel_id") or "").strip()
        epg_id = combined_channel_id(pid, epg_cid) if (pid and epg_cid) else (ch.get("tvg_id") or "")

        name = (ch.get("custom_name") or ch.get("name") or f"Channel {ch['id']}").strip()
        chno = (ch.get("custom_chno") or ch.get("tvg_chno") or "").strip()
        logo = (ch.get("custom_logo") or ch.get("tvg_logo") or "").strip()
        if not logo and pid and epg_cid:
            logo = epg_icons.get((pid, epg_cid), "")

        num_val = idx
        if chno:
            try:
                f = float(chno)
                if f.is_integer() and int(f) > 0:
                    num_val = int(f)
            except ValueError:
                pass

        streams.append(
            {
                "num": num_val,
                "name": name,
                "stream_type": "live",
                "stream_id": int(ch["id"]),
                "stream_icon": logo,
                "epg_channel_id": epg_id,
                "added": "1700000000",
                "is_adult": "0",
                "category_id": cat_id,
                "category_ids": [int(cat_id)],
                "custom_sid": chno,
                "tv_archive": 0,
                "direct_source": "",
                "tv_archive_duration": 0,
            }
        )
    return streams


def _parse_xmltv_dt(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    s = raw.strip()
    for fmt in ("%Y%m%d%H%M%S %z", "%Y%m%d%H%M%S"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None


def _b64(text: str) -> str:
    return base64.b64encode((text or "").encode("utf-8")).decode("ascii")


def get_stream_epg_listings(
    stream_id: int,
    limit: Optional[int] = 4,
    only_current_and_future: bool = True,
) -> Dict[str, List[Dict[str, Any]]]:
    """Return Xtream Codes JSON epg_listings for get_short_epg / get_simple_data_table."""
    ch = get_db().get_m3u_channel(stream_id)
    if not ch or not ch.get("epg_profile_id") or not ch.get("epg_channel_id"):
        return {"epg_listings": []}

    pid = ch["epg_profile_id"]
    target_cid = ch["epg_channel_id"]
    try:
        validate_profile_id(pid)
        xml_path = profile_paths(pid)["xmltv_file"]
    except ValueError:
        return {"epg_listings": []}

    if not xml_path.exists():
        return {"epg_listings": []}

    now_ts = int(time.time())
    comb_id = combined_channel_id(pid, target_cid)
    listings: List[Dict[str, Any]] = []
    seq = 1

    try:
        root = None
        for event, elem in ET.iterparse(str(xml_path), events=("start", "end")):
            if event == "start":
                if root is None:
                    root = elem
                continue
            if elem.tag == "programme":
                if elem.attrib.get("channel") == target_cid:
                    start_dt = _parse_xmltv_dt(elem.attrib.get("start"))
                    stop_dt = _parse_xmltv_dt(elem.attrib.get("stop"))
                    if start_dt and stop_dt:
                        start_ts = int(start_dt.timestamp())
                        stop_ts = int(stop_dt.timestamp())
                        if not only_current_and_future or stop_ts >= now_ts:
                            title_el = elem.find("title")
                            desc_el = elem.find("desc")
                            title = (title_el.text or "").strip() if title_el is not None else ""
                            desc = (desc_el.text or "").strip() if desc_el is not None else ""
                            listings.append(
                                {
                                    "id": str(seq),
                                    "epg_id": str(stream_id),
                                    "title": _b64(title),
                                    "lang": "en",
                                    "start": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                                    "end": stop_dt.strftime("%Y-%m-%d %H:%M:%S"),
                                    "description": _b64(desc),
                                    "channel_id": comb_id,
                                    "start_timestamp": str(start_ts),
                                    "stop_timestamp": str(stop_ts),
                                    "now_playing": 1 if start_ts <= now_ts < stop_ts else 0,
                                    "has_archive": 0,
                                }
                            )
                            seq += 1
                            if limit is not None and len(listings) >= limit:
                                elem.clear()
                                if root is not None:
                                    root.clear()
                                break
                elem.clear()
                if root is not None:
                    root.clear()
            elif elem.tag == "channel":
                elem.clear()
                if root is not None:
                    root.clear()
    except ET.ParseError:
        pass

    return {"epg_listings": listings}


def extract_proxy_headers(extra_lines: List[str]) -> Dict[str, str]:
    """Extract optional User-Agent / Referer from #EXTVLCOPT lines for proxy streaming."""
    headers: Dict[str, str] = {}
    for line in extra_lines or []:
        low = line.lower()
        if low.startswith("#extvlcopt:http-user-agent="):
            headers["User-Agent"] = line.split("=", 1)[1].strip()
        elif low.startswith("#extvlcopt:http-referrer="):
            headers["Referer"] = line.split("=", 1)[1].strip()
    return headers
