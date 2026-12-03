"""Gracenote2EPG library integrations: lineup detection, geocoding, and TVheadend test."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional

import requests
from requests.auth import HTTPDigestAuth


GRACENOTE_PROVIDER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://tvlistings.gracenote.com/",
}


def extract_headend_id(normalized_lineup_id: str) -> str:
    """Extract Gracenote headendId (OTA uses 'lineupId'; Cable/Sat uses provider code)."""
    if not normalized_lineup_id or "OTA" in normalized_lineup_id.upper():
        return "lineupId"
    parts = normalized_lineup_id.split("-")
    if len(parts) >= 3 and parts[1] and not parts[1].upper().startswith("OTA"):
        return parts[1]
    return "lineupId"


def _build_tvtv_provider_url(base_tvtv_url: str, tvtv_id: str) -> str:
    """Swap the trailing /lu... segment of an auto-resolved tvtv URL for a specific lineup."""
    if not base_tvtv_url:
        return "https://www.tvtv.us/"
    idx = base_tvtv_url.rfind("/lu")
    if idx != -1 and tvtv_id:
        return f"{base_tvtv_url[:idx]}/lu{tvtv_id}"
    return base_tvtv_url


def detect_lineup(postal_code: str, lineupid: str = "auto") -> Dict[str, Any]:
    """Resolve ZIP/postal code into OTA lineup details, city/province, and validation URLs."""
    raw = (postal_code or "").strip()
    clean = raw.replace(" ", "").upper()

    if clean.isdigit() and len(clean) == 5:
        country = "USA"
    elif re.match(r"^[A-Z][0-9][A-Z][0-9][A-Z][0-9]$", clean):
        country = "CAN"
    else:
        raise ValueError(
            f'Invalid postal/ZIP code "{postal_code}". Expected 5-digit US ZIP (e.g. 92101) or Canadian postal code (e.g. J3B1M4).'
        )

    # Prefer gracenote2epg's built-in LineupManager & Geocoder when installed
    try:
        from gracenote2epg.config.lineup import LineupManager  # type: ignore

        mgr = LineupManager()
        auto_cfg = mgr.get_auto_lineup_config(clean, country)
        normalized = mgr.normalize_lineup_id(lineupid or "auto", country, clean)
        headend_id = extract_headend_id(normalized)
        device_type = mgr.detect_device_type(normalized)
        description = mgr.generate_description(normalized, country)
        validation = mgr.generate_validation_urls(clean, country)
        api_cfg = dict(auto_cfg)
        api_cfg["api_lineup_id"] = normalized
        sample_api_url = mgr.generate_gracenote_api_url(api_cfg, int(time.time()))
        tvtv_id = (
            auto_cfg.get("tvtv_lineup_id")
            if not lineupid or lineupid.lower() == "auto"
            else normalized.removesuffix("-DEFAULT")
        )
        tvtv_url = _build_tvtv_provider_url(auto_cfg.get("tvtv_url", ""), tvtv_id or "")

        return {
            "country": country,
            "postal_code": clean,
            "resolved_city": auto_cfg.get("resolved_city"),
            "resolved_province": auto_cfg.get("resolved_province"),
            "location_source": auto_cfg.get("location_source", "auto_resolved"),
            "tvtv_lineup_id": tvtv_id,
            "api_lineup_id": normalized,
            "headend_id": headend_id,
            "device_type": device_type,
            "description": description,
            "tvtv_url": tvtv_url,
            "validation_base_url": validation.get("base_url"),
            "instructions": validation.get("instructions", []),
            "sample_api_url": sample_api_url,
        }
    except ImportError:
        # Pure fallback if gracenote2epg package isn't installed in dev environment
        tvtv_lineup_id = f"{country}-OTA{clean}"
        if not lineupid or lineupid.lower() == "auto":
            normalized = f"{tvtv_lineup_id}-DEFAULT"
        elif not lineupid.endswith("-DEFAULT") and not lineupid.endswith("-X"):
            normalized = f"{lineupid}-DEFAULT"
        else:
            normalized = lineupid
        headend_id = extract_headend_id(normalized)
        device_type = "X" if normalized.endswith("-X") else "-"
        base_url = "https://www.tvtv.ca/" if country == "CAN" else "https://www.tvtv.us/"
        return {
            "country": country,
            "postal_code": clean,
            "resolved_city": None,
            "resolved_province": None,
            "location_source": "fallback",
            "tvtv_lineup_id": tvtv_lineup_id,
            "api_lineup_id": normalized,
            "headend_id": headend_id,
            "device_type": device_type,
            "description": (
                f"Cable/Satellite Provider ({country})"
                if device_type == "X"
                else f"Local Over the Air Broadcast ({country})"
            ),
            "tvtv_url": base_url,
            "validation_base_url": base_url,
            "instructions": [
                f"1. Visit {base_url}",
                f"2. Enter postal/ZIP code: {clean}",
                f"3. Select your provider or Local Over the Air and copy the lineup ID after 'lu' in the URL.",
            ],
            "sample_api_url": (
                f"https://tvlistings.gracenote.com/api/grid?aid=orbebb&country={country}"
                f"&postalCode={clean}&time={int(time.time())}&timespan=3&isOverride=true"
                f"&userId=-&lineupId={normalized}&headendId={headend_id}"
            ),
        }


def search_lineups(postal_code: str, timeout: int = 12) -> Dict[str, Any]:
    """Query Gracenote for all available OTA, Cable, and Satellite lineups at a ZIP/postal code."""
    base_info = detect_lineup(postal_code, "auto")
    country = base_info["country"]
    clean = base_info["postal_code"]
    ota_tvtv_url = base_info["tvtv_url"]
    ota_tvtv_id = base_info["tvtv_lineup_id"]

    url = (
        f"https://tvlistings.gracenote.com/gapzap_webapi/api/Providers/"
        f"getPostalCodeProviders/{country}/{clean}/gapzap/en"
    )
    resp = requests.get(url, headers=GRACENOTE_PROVIDER_HEADERS, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"Gracenote provider lookup returned HTTP {resp.status_code}")

    payload = resp.json()
    raw_providers = payload.get("Providers", []) if isinstance(payload, dict) else []

    lineups = []
    seen_ids = set()

    for prov in raw_providers:
        ptype = str(prov.get("type") or "").strip().upper()
        name = str(prov.get("name") or "").strip()
        location = str(prov.get("location") or "").strip()
        headend = str(prov.get("headendId") or "").strip()
        device = str(prov.get("device") or "").strip()

        if ptype == "OTA" or headend.lower() == "lineupid":
            config_lineupid = "auto"
            display_id = ota_tvtv_id
            api_id = base_info["api_lineup_id"]
            tvtv_link = ota_tvtv_url
            norm_device = "-"
            norm_headend = "lineupId"
        else:
            if not headend:
                continue
            if device.upper() == "X":
                config_lineupid = f"{country}-{headend}-X"
                display_id = config_lineupid
                api_id = config_lineupid
                norm_device = "X"
            else:
                config_lineupid = f"{country}-{headend}-DEFAULT"
                display_id = f"{country}-{headend}"
                api_id = config_lineupid
                norm_device = "-"
            tvtv_link = _build_tvtv_provider_url(ota_tvtv_url, display_id)
            norm_headend = headend

        dedupe_key = (config_lineupid, name)
        if dedupe_key in seen_ids:
            continue
        seen_ids.add(dedupe_key)

        lineups.append(
            {
                "lineupid": config_lineupid,
                "display_id": display_id,
                "api_lineup_id": api_id,
                "headend_id": norm_headend,
                "device": norm_device,
                "type": ptype or "OTHER",
                "name": name or display_id,
                "location": location or (
                    f"{base_info['resolved_city']}, {base_info['resolved_province']}"
                    if base_info.get("resolved_city")
                    else ""
                ),
                "tvtv_url": tvtv_link,
            }
        )

    return {
        "country": country,
        "postal_code": clean,
        "resolved_city": base_info.get("resolved_city"),
        "resolved_province": base_info.get("resolved_province"),
        "tvtv_url": ota_tvtv_url,
        "lineups": lineups,
    }


def test_tvheadend_connection(
    url: str,
    port: str = "9981",
    username: Optional[str] = None,
    password: Optional[str] = None,
    timeout: int = 5,
) -> Dict[str, Any]:
    """Test connectivity to a TVheadend instance and return channel count + sample channels."""
    host = (url or "127.0.0.1").strip()
    if host.startswith("http://") or host.startswith("https://"):
        base_url = f"{host.rstrip(':')}:{port}" if ":" not in host.split("://", 1)[1] else host.rstrip("/")
    else:
        base_url = f"http://{host}:{port}"

    channels_url = f"{base_url}/api/channel/grid"
    params = {
        "all": "1",
        "limit": "999999",
        "sort": "name",
        "filter": '[{"type":"boolean","value":true,"field":"enabled"}]',
    }

    try:
        auth = HTTPDigestAuth(username, password) if (username and password) else None
        resp = requests.get(channels_url, params=params, auth=auth, timeout=timeout)
        if resp.status_code == 200:
            payload = resp.json()
            entries = payload.get("entries", [])
            channels = [
                {
                    "number": str(ch.get("number", "")),
                    "name": ch.get("name", ""),
                    "enabled": bool(ch.get("enabled", True)),
                }
                for ch in entries
                if ch.get("name")
            ]
            return {
                "ok": True,
                "status_code": 200,
                "base_url": base_url,
                "channel_count": len(channels),
                "sample_channels": channels[:25],
                "message": f"Connected to TVheadend at {base_url} ({len(channels)} enabled channels found).",
            }
        return {
            "ok": False,
            "status_code": resp.status_code,
            "base_url": base_url,
            "channel_count": 0,
            "sample_channels": [],
            "message": f"TVheadend returned HTTP {resp.status_code}. Check credentials or permissions.",
        }
    except requests.exceptions.Timeout:
        return {
            "ok": False,
            "status_code": None,
            "base_url": base_url,
            "channel_count": 0,
            "sample_channels": [],
            "message": f"Connection timed out after {timeout}s reaching {base_url}.",
        }
    except requests.exceptions.RequestException as exc:
        return {
            "ok": False,
            "status_code": None,
            "base_url": base_url,
            "channel_count": 0,
            "sample_channels": [],
            "message": f"Cannot connect to {base_url}: {exc}",
        }


def get_gracenote2epg_version() -> str:
    try:
        import gracenote2epg  # type: ignore

        return getattr(gracenote2epg, "__version__", "unknown")
    except ImportError:
        return "not-installed"
