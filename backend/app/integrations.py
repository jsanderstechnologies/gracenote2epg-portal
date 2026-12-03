"""Gracenote2EPG library integrations: lineup detection, geocoding, and TVheadend test."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional

import requests
from requests.auth import HTTPDigestAuth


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
        device_type = mgr.detect_device_type(normalized)
        description = mgr.generate_description(normalized, country)
        validation = mgr.generate_validation_urls(clean, country)
        api_cfg = dict(auto_cfg)
        api_cfg["api_lineup_id"] = normalized
        sample_api_url = mgr.generate_gracenote_api_url(api_cfg, int(time.time()))

        return {
            "country": country,
            "postal_code": clean,
            "resolved_city": auto_cfg.get("resolved_city"),
            "resolved_province": auto_cfg.get("resolved_province"),
            "location_source": auto_cfg.get("location_source", "auto_resolved"),
            "tvtv_lineup_id": auto_cfg.get("tvtv_lineup_id"),
            "api_lineup_id": normalized,
            "device_type": device_type,
            "description": description,
            "tvtv_url": auto_cfg.get("tvtv_url"),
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
                f"&userId=-&lineupId={normalized}&headendId=lineupId"
            ),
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
