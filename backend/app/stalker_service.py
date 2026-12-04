"""Stalker / Ministra MAG STB emulator client and dynamic stream link resolver."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse

import requests

from .database import get_db

MAC_HEX_RE = re.compile(r"^[0-9A-Fa-f]{12}$")
CMD_PREFIX_RE = re.compile(
    r"^\s*(?:ffrt\d*|ffmpeg|auto|solution|rtsp|igmp|udp|http_proxy)\s+",
    re.IGNORECASE,
)

MAG_USER_AGENT = (
    "Mozilla/5.0 (QtEmbedded; U; Linux; C) AppleWebKit/533.3 "
    "(KHTML, like Gecko) MAG200 stbapp ver: 2 rev: 250 Safari/533.3"
)
MAG_VER = (
    "ImageDescription: 0.2.18-r14-pub-250; ImageDate: Fri Jan 15 15:20:44 EET 2016; "
    "PORTAL version: 5.1.0; API Version: JS API version: 328; "
    "STB API version: 134; Player Engine version: 0x566"
)

ALLOWED_STB_TYPES = ("MAG250", "MAG254", "MAG256", "MAG322", "MAG324", "MAG424", "MAG520")
TOKEN_TTL_SECONDS = 600.0

_TOKEN_CACHE: Dict[str, Tuple[str, str, float]] = {}
_TOKEN_LOCK = threading.RLock()


class StalkerError(RuntimeError):
    """Raised when a Stalker / Ministra portal handshake, auth, or API call fails."""


def normalize_mac(mac: str) -> str:
    """Validate and normalize a MAC address to uppercase colon format (00:1A:79:XX:XX:XX)."""
    cleaned = re.sub(r"[^0-9A-Fa-f]", "", (mac or "").strip())
    if not MAC_HEX_RE.match(cleaned):
        raise ValueError(
            "Invalid MAC address. Provide 12 hex characters (e.g. 00:1A:79:12:34:56)."
        )
    upper = cleaned.upper()
    return ":".join(upper[i : i + 2] for i in range(0, 12, 2))


def normalize_stalker_config(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and sanitize Stalker portal configuration fields."""
    portal_url = str(raw.get("portal_url") or "").strip()
    if not portal_url:
        raise ValueError("Portal URL is required.")
    if not portal_url.startswith(("http://", "https://")):
        portal_url = f"http://{portal_url}"
    parsed = urlparse(portal_url)
    if not parsed.netloc:
        raise ValueError("Portal URL must include a valid host (e.g. http://example.com:8080/c/).")

    mac = normalize_mac(str(raw.get("mac") or ""))
    stb_type = str(raw.get("stb_type") or "MAG250").strip().upper() or "MAG250"
    if stb_type not in ALLOWED_STB_TYPES:
        stb_type = "MAG250"

    stream_mode = str(raw.get("stream_mode") or "redirect").strip().lower()
    if stream_mode not in ("redirect", "proxy"):
        stream_mode = "redirect"

    timezone = str(raw.get("timezone") or "America/Chicago").strip() or "America/Chicago"

    return {
        "portal_url": portal_url,
        "mac": mac,
        "username": str(raw.get("username") or "").strip(),
        "password": str(raw.get("password") or ""),
        "serial_number": str(raw.get("serial_number") or "").strip(),
        "device_id": str(raw.get("device_id") or "").strip(),
        "device_id2": str(raw.get("device_id2") or "").strip(),
        "signature": str(raw.get("signature") or "").strip(),
        "stb_type": stb_type,
        "timezone": timezone,
        "stream_mode": stream_mode,
        "api_endpoint": str(raw.get("api_endpoint") or "").strip(),
    }


def derive_stb_identifiers(mac: str, cfg: Dict[str, Any]) -> Dict[str, str]:
    """Return explicit or deterministically derived MAG STB hardware identifiers."""
    sn = (cfg.get("serial_number") or "").strip()
    if not sn:
        sn = hashlib.md5(mac.encode("utf-8")).hexdigest()[:13].upper()
    device_id = (cfg.get("device_id") or "").strip()
    if not device_id:
        device_id = hashlib.sha256(mac.encode("utf-8")).hexdigest().upper()
    device_id2 = (cfg.get("device_id2") or "").strip()
    if not device_id2:
        device_id2 = hashlib.sha256(sn.encode("utf-8")).hexdigest().upper()
    signature = (cfg.get("signature") or "").strip()
    if not signature:
        signature = hashlib.sha256(f"{sn}{mac}".encode("utf-8")).hexdigest().upper()
    return {
        "sn": sn,
        "device_id": device_id,
        "device_id2": device_id2,
        "signature": signature,
    }


def candidate_portal_endpoints(portal_url: str, preferred_endpoint: str = "") -> List[str]:
    """Build ordered list of candidate Stalker JSON API endpoints from any portal URL format."""
    candidates: List[str] = []

    def _add(u: str) -> None:
        u = u.strip()
        if u and u not in candidates:
            candidates.append(u)

    if preferred_endpoint:
        _add(preferred_endpoint)

    parsed = urlparse(portal_url.strip())
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path or ""

    if path.lower().endswith(".php"):
        _add(f"{origin}{path}")

    # Strip trailing /c or /c/
    base_path = re.sub(r"/c/?$", "", path.rstrip("/"), flags=re.IGNORECASE)
    if base_path:
        _add(f"{origin}{base_path}/portal.php")
        _add(f"{origin}{base_path}/server/load.php")

    _add(f"{origin}/portal.php")
    _add(f"{origin}/server/load.php")
    _add(f"{origin}/stalker_portal/server/load.php")
    return candidates


def strip_cmd_prefix(cmd: str) -> str:
    """Strip Stalker player prefixes like 'ffrt ', 'ffmpeg ', 'auto ' from a cmd string."""
    text = (cmd or "").strip()
    for _ in range(3):
        updated = CMD_PREFIX_RE.sub("", text).strip()
        if updated == text:
            break
        text = updated
    # If there's still a prefix before http:// or https://, extract from the URL onward
    m = re.search(r"https?://\S+", text, flags=re.IGNORECASE)
    if m:
        return m.group(0).strip()
    return text


def build_stalker_stream_uri(
    source_id: str,
    channel_id: str,
    cmd: str,
    use_http_tmp_link: bool = True,
) -> str:
    """Encode a Stalker channel reference into a self-contained stream_url stored in m3u_channels."""
    qs = urlencode(
        {
            "cmd": cmd,
            "tmp": "1" if use_http_tmp_link else "0",
        }
    )
    return f"stalker://{quote(source_id, safe='')}/{quote(str(channel_id), safe='')}?{qs}"


def parse_stalker_stream_uri(uri: str) -> Optional[Dict[str, Any]]:
    """Decode a stalker:// stream_url back into source_id, channel_id, cmd, and tmp flag."""
    if not uri or not uri.startswith("stalker://"):
        return None
    parsed = urlparse(uri)
    source_id = parsed.netloc
    channel_id = parsed.path.lstrip("/")
    qs = parse_qs(parsed.query)
    cmd = (qs.get("cmd") or [""])[0]
    tmp = (qs.get("tmp") or ["1"])[0] != "0"
    if not source_id:
        return None
    return {
        "source_id": source_id,
        "channel_id": channel_id,
        "cmd": cmd,
        "use_http_tmp_link": tmp,
    }


def _resolve_logo_url(portal_url: str, raw_logo: str) -> str:
    logo = str(raw_logo or "").strip()
    if not logo:
        return ""
    if logo.startswith(("http://", "https://")):
        return logo
    if logo.startswith("//"):
        scheme = urlparse(portal_url).scheme or "http"
        return f"{scheme}:{logo}"
    parsed = urlparse(portal_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if logo.startswith("/"):
        return f"{origin}{logo}"
    return urljoin(f"{origin}/stalker_portal/misc/logos/320/", logo)


def invalidate_stalker_token(source_id: str) -> None:
    with _TOKEN_LOCK:
        _TOKEN_CACHE.pop(source_id, None)


class StalkerClient:
    """MAG Set-Top-Box emulator client for Stalker / Ministra portals."""

    def __init__(self, config: Dict[str, Any], timeout: int = 20):
        self.config = normalize_stalker_config(config)
        self.timeout = timeout
        self.ids = derive_stb_identifiers(self.config["mac"], self.config)
        self.endpoint: str = self.config.get("api_endpoint") or ""
        self.token: str = ""
        self.random: str = ""
        self.profile_info: Dict[str, Any] = {}
        self.session = requests.Session()

    def build_headers(self, include_auth: bool = True) -> Dict[str, str]:
        mac_encoded = quote(self.config["mac"], safe="")
        tz_encoded = quote(self.config["timezone"], safe="")
        headers = {
            "User-Agent": MAG_USER_AGENT,
            "X-User-Agent": f"Model: {self.config['stb_type']}; Link: WiFi",
            "Cookie": f"mac={mac_encoded}; stb_lang=en; timezone={tz_encoded}",
            "Referer": self.config["portal_url"],
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Connection": "keep-alive",
        }
        if include_auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _request_json(
        self,
        endpoint: str,
        params: Dict[str, Any],
        include_auth: bool = True,
    ) -> Dict[str, Any]:
        req_params = dict(params)
        req_params.setdefault("JsHttpRequest", "1-xml")
        resp = self.session.get(
            endpoint,
            params=req_params,
            headers=self.build_headers(include_auth=include_auth),
            timeout=self.timeout,
            allow_redirects=True,
        )
        resp.raise_for_status()
        text = resp.text.strip()
        if not text:
            raise StalkerError("Portal returned an empty response.")
        try:
            data = resp.json()
        except ValueError as exc:
            snippet = text[:160].replace("\n", " ")
            raise StalkerError(f"Portal did not return JSON (got: {snippet})") from exc
        if not isinstance(data, dict):
            raise StalkerError("Unexpected non-object JSON response from portal.")
        return data

    def handshake(self) -> Tuple[str, str]:
        """Discover working endpoint and obtain bearer token via stb/handshake."""
        errors: List[str] = []
        endpoints = candidate_portal_endpoints(
            self.config["portal_url"], preferred_endpoint=self.endpoint
        )
        for ep in endpoints:
            try:
                data = self._request_json(
                    ep,
                    {"type": "stb", "action": "handshake", "token": ""},
                    include_auth=False,
                )
                js = data.get("js")
                if isinstance(js, dict) and js.get("token"):
                    self.endpoint = ep
                    self.token = str(js["token"]).strip()
                    self.random = str(js.get("random") or "").strip()
                    return self.endpoint, self.token
                errors.append(f"{ep}: missing js.token")
            except Exception as exc:
                errors.append(f"{ep}: {exc}")
        raise StalkerError(
            "Stalker handshake failed across candidate endpoints. "
            + " | ".join(errors[:3])
        )

    def authenticate(self) -> Dict[str, Any]:
        """Perform handshake + optional username/password do_auth + get_profile."""
        self.handshake()

        username = self.config.get("username") or ""
        password = self.config.get("password") or ""
        if username or password:
            auth_data = self._request_json(
                self.endpoint,
                {
                    "type": "stb",
                    "action": "do_auth",
                    "login": username,
                    "password": password,
                    "device_id": self.ids["device_id"],
                    "device_id2": self.ids["device_id2"],
                },
            )
            auth_js = auth_data.get("js")
            if auth_js is False or (isinstance(auth_js, dict) and auth_js.get("status") is False):
                raise StalkerError("Portal rejected the provided username/password.")

        metrics = json.dumps(
            {
                "mac": self.config["mac"],
                "sn": self.ids["sn"],
                "model": self.config["stb_type"],
                "type": "STB",
                "uid": "",
                "random": self.random,
            },
            separators=(",", ":"),
        )
        try:
            prof_data = self._request_json(
                self.endpoint,
                {
                    "type": "stb",
                    "action": "get_profile",
                    "hd": "1",
                    "ver": MAG_VER,
                    "num_banks": "2",
                    "sn": self.ids["sn"],
                    "stb_type": self.config["stb_type"],
                    "image_version": "218",
                    "video_out": "hdmi",
                    "device_id": self.ids["device_id"],
                    "device_id2": self.ids["device_id2"],
                    "signature": self.ids["signature"],
                    "auth_second_step": "1",
                    "hw_version": "1.7-BD-00",
                    "not_valid_token": "0",
                    "metrics": metrics,
                    "hw_version_2": hashlib.sha1(self.config["mac"].encode("utf-8")).hexdigest(),
                    "timestamp": str(int(time.time())),
                    "api_signature": "263",
                    "prehash": "",
                },
            )
            js = prof_data.get("js")
            if isinstance(js, dict):
                self.profile_info = js
                if js.get("msg") and not js.get("id") and not js.get("mac"):
                    raise StalkerError(f"Portal profile error: {js['msg']}")
        except StalkerError:
            raise
        except Exception:
            # Some minimal portals skip get_profile and still serve get_all_channels
            self.profile_info = {}

        return self.profile_info

    def get_genres(self) -> Dict[str, str]:
        """Fetch live TV genre ID -> title mapping."""
        try:
            data = self._request_json(self.endpoint, {"type": "itv", "action": "get_genres"})
        except Exception:
            return {}
        js = data.get("js")
        genres: Dict[str, str] = {}
        if isinstance(js, list):
            for item in js:
                if not isinstance(item, dict):
                    continue
                gid = str(item.get("id") or "").strip()
                title = str(item.get("title") or "").strip()
                if gid and title and gid != "*":
                    genres[gid] = title
        return genres

    def _fetch_channels_paginated(self, max_pages: int = 120) -> List[Dict[str, Any]]:
        channels: List[Dict[str, Any]] = []
        page = 1
        while page <= max_pages:
            data = self._request_json(
                self.endpoint,
                {
                    "type": "itv",
                    "action": "get_ordered_list",
                    "genre": "*",
                    "force_ch_link_check": "",
                    "fav": "0",
                    "sortby": "number",
                    "hd": "0",
                    "p": str(page),
                },
            )
            js = data.get("js")
            if not isinstance(js, dict):
                break
            rows = js.get("data") or []
            if not isinstance(rows, list) or not rows:
                break
            channels.extend(r for r in rows if isinstance(r, dict))
            total_items = int(js.get("total_items") or 0)
            if total_items and len(channels) >= total_items:
                break
            page += 1
        return channels

    def fetch_channels(self, source_id: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Authenticate and fetch all live TV channels formatted for m3u_channels sync."""
        self.authenticate()
        genres = self.get_genres()

        raw_channels: List[Dict[str, Any]] = []
        try:
            data = self._request_json(
                self.endpoint,
                {
                    "type": "itv",
                    "action": "get_all_channels",
                    "force_ch_link_check": "",
                },
            )
            js = data.get("js")
            if isinstance(js, dict) and isinstance(js.get("data"), list):
                raw_channels = [r for r in js["data"] if isinstance(r, dict)]
            elif isinstance(js, list):
                raw_channels = [r for r in js if isinstance(r, dict)]
        except Exception:
            raw_channels = []

        if not raw_channels:
            raw_channels = self._fetch_channels_paginated()

        if not raw_channels:
            raise StalkerError(
                "Connected to Stalker portal, but no live TV channels were returned. "
                "Verify that this MAC/account has an active IPTV subscription."
            )

        parsed: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        for idx, ch in enumerate(raw_channels):
            ch_id = str(ch.get("id") or idx + 1).strip()
            name = str(ch.get("name") or f"Channel {ch_id}").strip()
            number = str(ch.get("number") or "").strip()
            genre_id = str(ch.get("tv_genre_id") or "").strip()
            group_title = genres.get(genre_id, "") or "Stalker Live"
            xmltv_id = str(ch.get("xmltv_id") or "").strip()
            logo = _resolve_logo_url(self.config["portal_url"], str(ch.get("logo") or ""))

            cmd = str(ch.get("cmd") or "").strip()
            if not cmd and isinstance(ch.get("cmds"), list) and ch["cmds"]:
                first_cmd = ch["cmds"][0]
                if isinstance(first_cmd, dict):
                    cmd = str(first_cmd.get("url") or "").strip()
            if not cmd:
                continue

            use_tmp = str(ch.get("use_http_tmp_link") or "1").strip() not in ("0", "false", "False")
            key = f"stalker:{ch_id}"
            if key in seen_keys:
                key = f"stalker:{ch_id}:{idx}"
            seen_keys.add(key)

            parsed.append(
                {
                    "channel_key": key,
                    "name": name,
                    "tvg_id": xmltv_id,
                    "tvg_name": name,
                    "tvg_logo": logo,
                    "tvg_chno": number,
                    "group_title": group_title,
                    "stream_url": build_stalker_stream_uri(
                        source_id=source_id,
                        channel_id=ch_id,
                        cmd=cmd,
                        use_http_tmp_link=use_tmp,
                    ),
                    "extra_lines": [],
                }
            )

        meta = {
            "api_endpoint": self.endpoint,
            "genre_count": len(genres),
            "channel_count": len(parsed),
            "account_info": _extract_account_summary(self.profile_info),
        }
        return parsed, meta

    def create_link(self, cmd: str) -> str:
        """Call itv/create_link to obtain a fresh playable stream URL."""
        data = self._request_json(
            self.endpoint,
            {
                "type": "itv",
                "action": "create_link",
                "cmd": cmd,
                "series": "",
                "forced_storage": "undefined",
                "disable_ad": "0",
                "download": "0",
            },
        )
        js = data.get("js")
        if isinstance(js, dict):
            raw_url = str(js.get("cmd") or "").strip()
            if raw_url:
                return strip_cmd_prefix(raw_url)
        elif isinstance(js, str) and js.strip():
            return strip_cmd_prefix(js)
        return ""

    def test_connection(self) -> Dict[str, Any]:
        """Verify handshake, optional credentials, profile, and genres without saving."""
        self.authenticate()
        genres = self.get_genres()
        return {
            "ok": True,
            "api_endpoint": self.endpoint,
            "mac": self.config["mac"],
            "stb_type": self.config["stb_type"],
            "genre_count": len(genres),
            "sample_genres": list(genres.values())[:8],
            "account": _extract_account_summary(self.profile_info),
        }


def _extract_account_summary(profile: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(profile, dict) or not profile:
        return {}
    return {
        "login": str(profile.get("login") or profile.get("fname") or "").strip(),
        "status": str(profile.get("status") if profile.get("status") is not None else "").strip(),
        "expire_date": str(
            profile.get("expire_billing_date")
            or profile.get("phone")
            or profile.get("tariff_expired_date")
            or ""
        ).strip(),
        "mac": str(profile.get("mac") or "").strip(),
    }


def resolve_stalker_stream_url(channel: Dict[str, Any]) -> Tuple[str, Dict[str, str], str]:
    """Resolve a stalker:// m3u_channel into a live HTTP(S) stream URL.

    Returns (playable_url, mag_headers, stream_mode).
    Caches bearer tokens per source_id to keep channel zapping fast and retries
    once with a fresh handshake if a token expires.
    """
    parsed = parse_stalker_stream_uri(channel.get("stream_url") or "")
    if not parsed:
        raise StalkerError("Channel is not a Stalker stream.")

    source_id = parsed["source_id"]
    cmd = parsed["cmd"]
    use_tmp = parsed["use_http_tmp_link"]

    source = get_db().get_m3u_source(source_id)
    if not source:
        raise StalkerError(f"Stalker source '{source_id}' not found.")
    cfg = source.get("source_config") or {}
    client = StalkerClient(cfg, timeout=15)
    stream_mode = client.config["stream_mode"]
    mag_headers = {
        "User-Agent": MAG_USER_AGENT,
        "X-User-Agent": f"Model: {client.config['stb_type']}; Link: WiFi",
        "Referer": client.config["portal_url"],
    }

    # If portal marks channel as static direct HTTP URL and not temporary, try create_link
    # first when possible, or fall back cleanly to stripped cmd.
    direct_fallback = strip_cmd_prefix(cmd)

    # Check cached token
    now = time.monotonic()
    cached_ep = ""
    cached_tok = ""
    with _TOKEN_LOCK:
        entry = _TOKEN_CACHE.get(source_id)
        if entry and (now - entry[2]) < TOKEN_TTL_SECONDS:
            cached_ep, cached_tok = entry[0], entry[1]

    for attempt in range(2):
        try:
            if attempt == 0 and cached_ep and cached_tok:
                client.endpoint = cached_ep
                client.token = cached_tok
            else:
                client.authenticate()
                with _TOKEN_LOCK:
                    _TOKEN_CACHE[source_id] = (client.endpoint, client.token, time.monotonic())

            resolved = client.create_link(cmd)
            if resolved and resolved.startswith(("http://", "https://")):
                return resolved, mag_headers, stream_mode
            # If cached token yielded empty link, retry once with fresh handshake
            if attempt == 0 and cached_tok:
                invalidate_stalker_token(source_id)
                continue
            break
        except Exception:
            if attempt == 0 and cached_tok:
                invalidate_stalker_token(source_id)
                continue
            if not use_tmp and direct_fallback.startswith(("http://", "https://")):
                return direct_fallback, mag_headers, stream_mode
            raise

    if direct_fallback.startswith(("http://", "https://")):
        return direct_fallback, mag_headers, stream_mode
    raise StalkerError("Stalker portal did not return a playable stream URL for this channel.")
