"""XMLTV inspection, EPG guide browsing, and station discovery services."""

from __future__ import annotations

import gzip
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

# In-memory cache keyed by str(xmltv_file) -> (mtime_ns, size_bytes, index_dict)
_INDEX_CACHE: Dict[str, Tuple[int, int, Dict[str, Any]]] = {}
_INDEX_LOCKS_GUARD = threading.Lock()
_INDEX_LOCKS: Dict[str, threading.Lock] = {}
_INDEX_SCHEMA_VERSION = 2


def _get_file_lock(key: str) -> threading.Lock:
    with _INDEX_LOCKS_GUARD:
        lock = _INDEX_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _INDEX_LOCKS[key] = lock
        return lock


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


def _empty_summary(xmltv_file: Path) -> Dict[str, Any]:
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


_CHNO_PARSE_RE = re.compile(r"^\s*(\d+)(?:[.\-](\d+))?(.*)$")


def channel_number_sort_key(raw: Optional[str]) -> Tuple[int, int, int, str, str]:
    """Natural numeric sort key for TV channel numbers (e.g. 2 < 2.1 < 2.2 < 2.10 < 5-1 < 10 < 206).

    Unnumbered or non-numeric entries sort cleanly after numbered channels.
    """
    text = str(raw or "").strip()
    if not text:
        return (1, 0, 0, "", "")
    m = _CHNO_PARSE_RE.match(text)
    if m:
        major = int(m.group(1))
        minor = int(m.group(2)) if m.group(2) is not None else 0
        suffix = (m.group(3) or "").strip().lower()
        return (0, major, minor, suffix, text.lower())
    return (1, 0, 0, text.lower(), text.lower())


def _channel_sort_key(item: Dict[str, Any]):
    return (
        channel_number_sort_key(item.get("channel_number")),
        (item.get("primary_name") or "").lower(),
        item.get("channel_id") or "",
    )


def _load_or_build_xmltv_index(profile_id: str) -> Dict[str, Any]:
    """Return cached {summary, channels} for a profile's xmltv.xml.

    Uses a 2-tier cache (in-memory + sidecar `.xmltv_index.json` on disk) keyed
    by `(mtime_ns, size_bytes)` so large XMLTV files (100+ MB) are parsed at
    most once per grab, and page loads/polls complete in <5ms.
    """
    paths = ensure_profile_dirs(profile_id)
    xmltv_file = paths["xmltv_file"]
    cache_key = str(xmltv_file)

    if not xmltv_file.exists():
        _INDEX_CACHE.pop(cache_key, None)
        return {"summary": _empty_summary(xmltv_file), "channels": []}

    st = xmltv_file.stat()
    mtime_ns = st.st_mtime_ns
    size_bytes = st.st_size

    # Fast path: in-memory hit without taking per-file build lock
    cached = _INDEX_CACHE.get(cache_key)
    if cached and cached[0] == mtime_ns and cached[1] == size_bytes:
        return cached[2]

    # Single-flight lock so concurrent requests don't parse the same large XML twice
    with _get_file_lock(cache_key):
        cached = _INDEX_CACHE.get(cache_key)
        if cached and cached[0] == mtime_ns and cached[1] == size_bytes:
            return cached[2]

        sidecar = xmltv_file.parent / ".xmltv_index.json"
        if sidecar.exists():
            try:
                disk = json.loads(sidecar.read_text(encoding="utf-8"))
                if (
                    disk.get("schema_version") == _INDEX_SCHEMA_VERSION
                    and disk.get("mtime_ns") == mtime_ns
                    and disk.get("size_bytes") == size_bytes
                    and isinstance(disk.get("summary"), dict)
                    and isinstance(disk.get("channels"), list)
                ):
                    idx_data = {"summary": disk["summary"], "channels": disk["channels"]}
                    _INDEX_CACHE[cache_key] = (mtime_ns, size_bytes, idx_data)
                    return idx_data
            except Exception:
                pass

        # Single streaming pass computing BOTH summary and sorted channels with root.clear()
        channels_map: Dict[str, Dict[str, Any]] = {}
        counts: Dict[str, int] = {}
        sample_titles: Dict[str, List[str]] = {}
        sample_categories: Dict[str, List[str]] = {}
        programmes = 0
        earliest: Optional[str] = None
        latest: Optional[str] = None

        try:
            root = None
            for event, elem in ET.iterparse(str(xmltv_file), events=("start", "end")):
                if event == "start":
                    if root is None:
                        root = elem
                    continue
                tag = elem.tag
                if tag == "channel":
                    meta = _extract_channel_meta(elem)
                    channels_map[meta["channel_id"]] = meta
                    elem.clear()
                    if root is not None:
                        root.clear()
                elif tag == "programme":
                    programmes += 1
                    ch = elem.attrib.get("channel", "")
                    counts[ch] = counts.get(ch, 0) + 1
                    # Capture up to 3 distinct show titles & categories per channel for richer EPG matching
                    t_list = sample_titles.setdefault(ch, [])
                    if len(t_list) < 3:
                        t_text = (elem.findtext("title") or "").strip()[:60]
                        if t_text and t_text not in t_list:
                            t_list.append(t_text)
                    c_list = sample_categories.setdefault(ch, [])
                    if len(c_list) < 3:
                        for cat_el in elem.findall("category"):
                            c_text = (cat_el.text or "").strip()[:30]
                            if c_text and c_text not in c_list:
                                c_list.append(c_text)
                                if len(c_list) >= 3:
                                    break
                    start_s = elem.attrib.get("start")
                    stop_s = elem.attrib.get("stop")
                    if start_s and (earliest is None or start_s < earliest):
                        earliest = start_s
                    if stop_s and (latest is None or stop_s > latest):
                        latest = stop_s
                    elem.clear()
                    if root is not None:
                        root.clear()
        except ET.ParseError:
            pass

        channels_list: List[Dict[str, Any]] = []
        for cid, meta in channels_map.items():
            meta["programme_count"] = counts.get(cid, 0)
            meta["sample_titles"] = sample_titles.get(cid, [])
            meta["sample_categories"] = sample_categories.get(cid, [])
            channels_list.append(meta)
        channels_list.sort(key=_channel_sort_key)

        summary = {
            "exists": True,
            "path": str(xmltv_file),
            "size_bytes": size_bytes,
            "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(
                timespec="seconds"
            ),
            "channels_count": len(channels_list),
            "programmes_count": programmes,
            "earliest_start": _parse_xmltv_time(earliest),
            "latest_stop": _parse_xmltv_time(latest),
        }

        idx_data = {"summary": summary, "channels": channels_list}
        _INDEX_CACHE[cache_key] = (mtime_ns, size_bytes, idx_data)

        # Persist tiny JSON sidecar so container restarts stay instant too
        try:
            tmp_sidecar = sidecar.with_suffix(".json.tmp")
            tmp_sidecar.write_text(
                json.dumps(
                    {
                        "schema_version": _INDEX_SCHEMA_VERSION,
                        "mtime_ns": mtime_ns,
                        "size_bytes": size_bytes,
                        "summary": summary,
                        "channels": channels_list,
                    }
                ),
                encoding="utf-8",
            )
            tmp_sidecar.replace(sidecar)
        except OSError:
            pass

        return idx_data


def get_xmltv_summary(profile_id: str) -> Dict[str, Any]:
    """Return cached XMLTV summary (channel count, programme count, size, time window)."""
    return dict(_load_or_build_xmltv_index(profile_id)["summary"])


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

    primary_name = names[0] if names else cid
    affiliate = ""
    for n in non_num:
        if n == primary_name or n.lower() == call_sign.lower():
            continue
        if n.replace(".", "", 1).isdigit():
            continue
        affiliate = n
        break

    return {
        "channel_id": cid,
        "station_id": station_id,
        "display_names": names,
        "primary_name": primary_name,
        "channel_number": ch_num,
        "call_sign": call_sign or primary_name,
        "affiliate": affiliate,
        "icon": icon,
    }


def browse_xmltv_channels(profile_id: str, query: str = "") -> List[Dict[str, Any]]:
    """Return cached channels from xmltv.xml with their programme counts."""
    channels = _load_or_build_xmltv_index(profile_id)["channels"]
    q = (query or "").strip().lower()
    if not q:
        return [dict(c) for c in channels]
    result = []
    for meta in channels:
        haystack = " ".join([meta["channel_id"], meta["station_id"], *meta["display_names"]]).lower()
        if q in haystack:
            result.append(dict(meta))
    return result


def browse_xmltv_programmes(
    profile_id: str,
    channel_id: Optional[str] = None,
    query: str = "",
    limit: int = 100,
    offset: int = 0,
) -> Dict[str, Any]:
    """Browse or search programmes inside xmltv.xml with low-memory streaming & early stop."""
    paths = ensure_profile_dirs(profile_id)
    xmltv_file = paths["xmltv_file"]
    if not xmltv_file.exists():
        return {"total": 0, "items": []}

    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    q = (query or "").strip().lower()

    # Reuse cached channel index for channel names & known totals (allows early exit!)
    idx = _load_or_build_xmltv_index(profile_id)
    ch_names: Dict[str, str] = {c["channel_id"]: c["primary_name"] for c in idx["channels"]}
    known_total: Optional[int] = None
    if not q:
        if channel_id:
            found_ch = next((c for c in idx["channels"] if c["channel_id"] == channel_id), None)
            known_total = found_ch["programme_count"] if found_ch else 0
            if known_total == 0:
                return {"total": 0, "items": []}
        else:
            known_total = idx["summary"]["programmes_count"]

    matched: List[Dict[str, Any]] = []
    total = 0

    try:
        root = None
        for event, elem in ET.iterparse(str(xmltv_file), events=("start", "end")):
            if event == "start":
                if root is None:
                    root = elem
                continue
            tag = elem.tag
            if tag == "channel":
                elem.clear()
                if root is not None:
                    root.clear()
            elif tag == "programme":
                cid = elem.attrib.get("channel", "")
                if channel_id and cid != channel_id:
                    elem.clear()
                    if root is not None:
                        root.clear()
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
                        if root is not None:
                            root.clear()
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
                if root is not None:
                    root.clear()

                # Early exit when browsing without free-text search once page is filled!
                if known_total is not None and total >= offset + limit:
                    break
    except ET.ParseError:
        pass

    return {"total": known_total if known_total is not None else total, "items": matched}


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
        return (
            channel_number_sort_key(st.get("channel_no")),
            (st.get("call_sign") or "").lower(),
            st.get("station_id") or "",
        )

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
