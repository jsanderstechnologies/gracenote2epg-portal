"""XMLTV inspection, EPG guide browsing, and station discovery services."""

from __future__ import annotations

import gzip
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from .integrations import detect_lineup
from .profiles import ensure_profile_dirs, read_config

GRACENOTE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://tvlistings.gracenote.com/",
}


def _parse_xmltv_time(raw: Optional[str]) -> Optional[str]:
    """Convert XMLTV timestamp (YYYYMMDDHHMMSS +HHMM) to ISO-8601 string."""
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%Y%m%d%H%M%S %z", "%Y%m%d%H%M%S"):
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat(timespec="seconds")
        except ValueError:
            continue
    return raw


def get_xmltv_summary(profile_id: str) -> Dict[str, Any]:
    """Stream-parse xmltv.xml to report channel count, programme count, and time window."""
    paths = ensure_profile_dirs(profile_id)
    xmltv_file = paths["xmltv_file"]
    if not xmltv_file.exists():
        return {
            "exists": False,
            "path": str(xmltv_file),
            "size_bytes": 0,
            "modified_at": None,
            "channels_count": 0,
            "programmes_count": 0,
            "earliest_start": None,
            "latest_stop": None,
        }

    st = xmltv_file.stat()
    channels = 0
    programmes = 0
    earliest: Optional[str] = None
    latest: Optional[str] = None

    try:
        for _, elem in ET.iterparse(str(xmltv_file), events=("end",)):
            tag = elem.tag
            if tag == "channel":
                channels += 1
                elem.clear()
            elif tag == "programme":
                programmes += 1
                start_s = elem.attrib.get("start")
                stop_s = elem.attrib.get("stop")
                if start_s and (earliest is None or start_s < earliest):
                    earliest = start_s
                if stop_s and (latest is None or stop_s > latest):
                    latest = stop_s
                elem.clear()
    except ET.ParseError:
        pass

    return {
        "exists": True,
        "path": str(xmltv_file),
        "size_bytes": st.st_size,
        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        "channels_count": channels,
        "programmes_count": programmes,
        "earliest_start": _parse_xmltv_time(earliest),
        "latest_stop": _parse_xmltv_time(latest),
    }


def _extract_channel_meta(elem: ET.Element) -> Dict[str, Any]:
    cid = elem.attrib.get("id", "")
    names = [dn.text.strip() for dn in elem.findall("display-name") if dn.text and dn.text.strip()]
    icon_el = elem.find("icon")
    icon = icon_el.attrib.get("src", "") if icon_el is not None else ""
    station_id = cid.split(".")[0] if "." in cid else cid

    # gracenote2epg writes: [optional tvh_name], "<num> <callsign>", [affiliate], "<callsign>", "<num>"
    ch_num = ""
    for n in reversed(names):
        if n.replace(".", "", 1).isdigit():
            ch_num = n
            break
    if not ch_num and len(names) > 1:
        ch_num = names[1]

    call_sign = ""
    non_num = [n for n in names if n != ch_num]
    if non_num:
        # Prefer the standalone callsign (typically last non-numeric display-name)
        call_sign = non_num[-1]

    return {
        "channel_id": cid,
        "station_id": station_id,
        "display_names": names,
        "primary_name": names[0] if names else cid,
        "channel_number": ch_num,
        "call_sign": call_sign or (names[0] if names else cid),
        "icon": icon,
    }


def browse_xmltv_channels(profile_id: str, query: str = "") -> List[Dict[str, Any]]:
    """Return channels from xmltv.xml with their programme counts."""
    paths = ensure_profile_dirs(profile_id)
    xmltv_file = paths["xmltv_file"]
    if not xmltv_file.exists():
        return []

    channels: Dict[str, Dict[str, Any]] = {}
    counts: Dict[str, int] = {}

    try:
        for _, elem in ET.iterparse(str(xmltv_file), events=("end",)):
            if elem.tag == "channel":
                meta = _extract_channel_meta(elem)
                channels[meta["channel_id"]] = meta
                elem.clear()
            elif elem.tag == "programme":
                ch = elem.attrib.get("channel", "")
                counts[ch] = counts.get(ch, 0) + 1
                elem.clear()
    except ET.ParseError:
        return []

    q = (query or "").strip().lower()
    result = []
    for cid, meta in channels.items():
        meta["programme_count"] = counts.get(cid, 0)
        if q:
            haystack = " ".join([cid, meta["station_id"], *meta["display_names"]]).lower()
            if q not in haystack:
                continue
        result.append(meta)

    def _sort_key(item: Dict[str, Any]):
        num = item.get("channel_number") or ""
        try:
            return (0, float(num), item.get("primary_name", ""))
        except ValueError:
            return (1, 0.0, item.get("primary_name", ""))

    result.sort(key=_sort_key)
    return result


def browse_xmltv_programmes(
    profile_id: str,
    channel_id: Optional[str] = None,
    query: str = "",
    limit: int = 100,
    offset: int = 0,
) -> Dict[str, Any]:
    """Browse or search programmes inside xmltv.xml."""
    paths = ensure_profile_dirs(profile_id)
    xmltv_file = paths["xmltv_file"]
    if not xmltv_file.exists():
        return {"total": 0, "items": []}

    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    q = (query or "").strip().lower()
    ch_names: Dict[str, str] = {}
    matched: List[Dict[str, Any]] = []
    total = 0

    try:
        for _, elem in ET.iterparse(str(xmltv_file), events=("end",)):
            if elem.tag == "channel":
                cid = elem.attrib.get("id", "")
                dn = elem.find("display-name")
                ch_names[cid] = (dn.text or cid).strip() if dn is not None else cid
                elem.clear()
            elif elem.tag == "programme":
                cid = elem.attrib.get("channel", "")
                if channel_id and cid != channel_id:
                    elem.clear()
                    continue

                title_el = elem.find("title")
                sub_el = elem.find("sub-title")
                desc_el = elem.find("desc")
                title = (title_el.text or "").strip() if title_el is not None else ""
                subtitle = (sub_el.text or "").strip() if sub_el is not None else ""
                desc = (desc_el.text or "").strip() if desc_el is not None else ""
                categories = [c.text.strip() for c in elem.findall("category") if c.text and c.text.strip()]

                if q:
                    haystack = f"{title} {subtitle} {desc} {' '.join(categories)} {ch_names.get(cid, cid)}".lower()
                    if q not in haystack:
                        elem.clear()
                        continue

                total += 1
                if offset < total <= offset + limit:
                    icon_el = elem.find("icon")
                    ep_num_el = elem.find("episode-num[@system='onscreen']") or elem.find("episode-num")
                    rating_el = elem.find("rating/value")
                    matched.append(
                        {
                            "channel_id": cid,
                            "channel_name": ch_names.get(cid, cid),
                            "start": _parse_xmltv_time(elem.attrib.get("start")),
                            "stop": _parse_xmltv_time(elem.attrib.get("stop")),
                            "title": title,
                            "subtitle": subtitle,
                            "description": desc,
                            "categories": categories,
                            "episode_num": (ep_num_el.text or "").strip() if ep_num_el is not None else "",
                            "rating": (rating_el.text or "").strip() if rating_el is not None else "",
                            "icon": icon_el.attrib.get("src", "") if icon_el is not None else "",
                            "is_new": elem.find("new") is not None,
                            "is_live": elem.find("live") is not None,
                        }
                    )
                elem.clear()
    except ET.ParseError:
        pass

    return {"total": total, "items": matched}


def _stations_from_guide_json(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    stations: List[Dict[str, Any]] = []
    for ch in data.get("channels", []):
        sid = str(ch.get("channelId") or "").strip()
        if not sid:
            continue
        thumb = str(ch.get("thumbnail") or "").split("?")[0]
        if thumb.startswith("//"):
            thumb = "https:" + thumb
        stations.append(
            {
                "station_id": sid,
                "channel_no": str(ch.get("channelNo") or "").strip(),
                "call_sign": str(ch.get("callSign") or "").strip(),
                "affiliate_name": str(ch.get("affiliateName") or "").strip(),
                "icon": thumb,
                "events_sample": len(ch.get("events") or []),
            }
        )
    return stations


def _sort_stations(stations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _key(st: Dict[str, Any]):
        num = st.get("channel_no") or ""
        try:
            return (0, float(num), st.get("call_sign", ""), st.get("station_id", ""))
        except ValueError:
            return (1, 0.0, st.get("call_sign", ""), st.get("station_id", ""))

    return sorted(stations, key=_key)


def discover_local_stations(profile_id: str) -> Dict[str, Any]:
    """Discover stations from cached guide blocks (preferred, unfiltered) or xmltv.xml."""
    paths = ensure_profile_dirs(profile_id)
    cfg = read_config(profile_id)
    selected_raw = str(cfg["settings"].get("slist") or "")
    selected_ids = [s.strip() for s in selected_raw.split(",") if s.strip()]
    selected_set = set(selected_ids)

    # 1. Try newest cached guide block first (contains ALL lineup stations regardless of slist!)
    guide_files = sorted(paths["guide_dir"].glob("*.json.gz"), reverse=True)
    for gf in guide_files[:3]:
        try:
            with gzip.open(gf, "rb") as f:
                data = json.loads(f.read())
            stations = _stations_from_guide_json(data)
            if stations:
                for st in stations:
                    st["selected"] = st["station_id"] in selected_set
                return {
                    "source": "guide_cache",
                    "source_detail": gf.name,
                    "selected_ids": selected_ids,
                    "filter_active": len(selected_ids) > 0,
                    "stations": _sort_stations(stations),
                }
        except Exception:
            continue

    # 2. Fallback to xmltv.xml
    xmltv_channels = browse_xmltv_channels(profile_id)
    if xmltv_channels:
        stations = []
        for ch in xmltv_channels:
            sid = ch["station_id"]
            stations.append(
                {
                    "station_id": sid,
                    "channel_no": ch["channel_number"],
                    "call_sign": ch["call_sign"],
                    "affiliate_name": ch["primary_name"],
                    "icon": ch["icon"],
                    "events_sample": ch["programme_count"],
                    "selected": sid in selected_set,
                }
            )
        return {
            "source": "xmltv",
            "source_detail": "xmltv.xml",
            "selected_ids": selected_ids,
            "filter_active": len(selected_ids) > 0,
            "stations": _sort_stations(stations),
        }

    return {
        "source": "none",
        "source_detail": "No cached guide blocks or XMLTV file yet. Use 'Fetch Live from Gracenote' or run a grab first.",
        "selected_ids": selected_ids,
        "filter_active": len(selected_ids) > 0,
        "stations": [],
    }


def fetch_live_stations(profile_id: str) -> Dict[str, Any]:
    """Fetch a single 3-hour grid block from Gracenote API to populate the station picker."""
    cfg = read_config(profile_id)
    zipcode = str(cfg["settings"].get("zipcode") or "").strip()
    lineupid = str(cfg["settings"].get("lineupid") or "auto").strip()
    selected_raw = str(cfg["settings"].get("slist") or "")
    selected_ids = [s.strip() for s in selected_raw.split(",") if s.strip()]
    selected_set = set(selected_ids)

    lineup_info = detect_lineup(zipcode, lineupid)
    now_hour = int(time.time() // 3600) * 3600
    params = {
        "aid": "orbebb",
        "country": lineup_info["country"],
        "postalCode": lineup_info["postal_code"],
        "time": str(now_hour),
        "timespan": "3",
        "isOverride": "true",
        "userId": "-",
        "lineupId": lineup_info["api_lineup_id"],
        "headendId": lineup_info.get("headend_id", "lineupId"),
        "device": lineup_info["device_type"],
        "languagecode": "en",
    }

    resp = requests.get(
        "https://tvlistings.gracenote.com/api/grid",
        params=params,
        headers=GRACENOTE_HEADERS,
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Gracenote API returned HTTP {resp.status_code}")

    data = resp.json()
    stations = _stations_from_guide_json(data)
    for st in stations:
        st["selected"] = st["station_id"] in selected_set

    return {
        "source": "live_gracenote",
        "source_detail": lineup_info["api_lineup_id"],
        "selected_ids": selected_ids,
        "filter_active": len(selected_ids) > 0,
        "stations": _sort_stations(stations),
    }
