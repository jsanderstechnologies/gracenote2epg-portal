"""Stalker / Ministra MAG STB emulator client and dynamic stream link resolver."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlparse

import httpx
import requests
from fastapi import HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from .database import get_db

logger = logging.getLogger(__name__)

MAC_HEX_RE = re.compile(r"^[0-9A-Fa-f]{12}$")
CMD_PREFIX_RE = re.compile(
    r"^\s*(?:ffrt\d*|ffmpeg|auto|solution|rtsp|igmp|udp|http_proxy)\s+",
    re.IGNORECASE,
)

MAG_USER_AGENT = (
    "Mozilla/5.0 (QtEmbedded; U; Linux; C) AppleWebKit/533.3 "
    "(KHTML, like Gecko) MAG200 stbapp ver: 2 rev: 250 Safari/533.3"
)
LAVF_USER_AGENT = "Lavf/53.32.100"
VLC_USER_AGENT = "VLC/3.0.20 LibVLC/3.0.20"
MAG_VER = (
    "ImageDescription: 0.2.18-r14-pub-250; ImageDate: Fri Jan 15 15:20:44 EET 2016; "
    "PORTAL version: 5.1.0; API Version: JS API version: 328; "
    "STB API version: 134; Player Engine version: 0x566"
)

ALLOWED_STB_TYPES = ("MAG250", "MAG254", "MAG256", "MAG322", "MAG324", "MAG424", "MAG520")
TOKEN_TTL_SECONDS = 600.0

_TOKEN_CACHE: Dict[str, Dict[str, Any]] = {}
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

    stream_mode = str(raw.get("stream_mode") or "proxy").strip().lower()
    if stream_mode not in ("redirect", "proxy"):
        stream_mode = "proxy"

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


def _has_empty_stream_param(url: str) -> bool:
    """Return True if the URL has a query parameter 'stream=' with an empty value (broken XUI create_link)."""
    qs = parse_qs(urlparse(url).query, keep_blank_values=True)
    if "stream" in qs:
        return not any((v or "").strip() for v in qs["stream"])
    return False


def _extract_stream_id(cmd: str, channel_id: str = "") -> str:
    """Extract numeric stream/channel ID from Stalker cmd string or channel_id."""
    text = (cmd or "").strip()
    if text:
        m = re.search(r"[?&]stream=(\d+)", text)
        if m:
            return m.group(1)
        m = re.search(r"/ch/(\d+)", text)
        if m:
            return m.group(1)
        m = re.search(r"/(\d+)(?:_)?(?:\.(?:ts|m3u8))?(?:\?|$)", text)
        if m:
            return m.group(1)
    cid = re.sub(r"[^0-9]", "", str(channel_id or "").strip())
    return cid


def _inject_stream_id(url: str, stream_id: str) -> str:
    """Fill an empty 'stream=' query parameter with the known stream_id."""
    if not stream_id or not _has_empty_stream_param(url):
        return url
    return re.sub(r"([?&]stream=)(?=&|$)", rf"\g<1>{stream_id}", url, count=1)


def _is_playable_stream_url(url: str, portal_url: str = "") -> bool:
    """Return True if url is a real HTTP(S) stream URL (not localhost and not missing stream=)."""
    if not url or not url.startswith(("http://", "https://")):
        return False
    if _has_empty_stream_param(url):
        return False
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        portal_host = (urlparse(portal_url).hostname or "").lower() if portal_url else ""
        return portal_host in ("localhost", "127.0.0.1", "::1")
    return True


def _normalize_stream_url(raw_url: str, portal_url: str) -> str:
    """Strip Stalker prefixes and resolve relative stream paths against portal origin."""
    cleaned = strip_cmd_prefix(raw_url)
    if not cleaned:
        return ""
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    if cleaned.startswith("//"):
        scheme = urlparse(portal_url).scheme or "http"
        return f"{scheme}:{cleaned}"
    if cleaned.startswith("/"):
        parsed = urlparse(portal_url)
        return f"{parsed.scheme}://{parsed.netloc}{cleaned}"
    return cleaned


def rewrite_hls_playlist(text: str, final_url: str) -> str:
    """Rewrite relative segment/variant URIs inside an HLS .m3u8 playlist to absolute URLs."""
    out_lines: List[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            out_lines.append(line)
            continue
        if stripped.startswith("#"):
            # Rewrite URI="..." attributes inside #EXT-X-KEY / #EXT-X-MEDIA / #EXT-X-MAP
            def _repl_uri(match: re.Match[str]) -> str:
                rel = match.group(1)
                if rel.startswith(("http://", "https://")):
                    return match.group(0)
                return f'URI="{urljoin(final_url, rel)}"'

            out_lines.append(re.sub(r'URI="([^"]+)"', _repl_uri, line))
        elif stripped.startswith(("http://", "https://")):
            out_lines.append(stripped)
        else:
            out_lines.append(urljoin(final_url, stripped))
    return "\n".join(out_lines) + "\n"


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
        self.encode_mac_cookie: bool = True
        self.pass_token_in_query: bool = False
        self.profile_info: Dict[str, Any] = {}
        self.session = requests.Session()

    def _portal_referer(self) -> str:
        parsed = urlparse(self.config["portal_url"])
        origin = f"{parsed.scheme}://{parsed.netloc}"
        path = parsed.path or ""
        if path.lower().endswith(".php"):
            base_path = re.sub(r"/(?:server/load\.php|portal\.php)$", "", path, flags=re.IGNORECASE)
            return f"{origin}{base_path}/c/"
        if not path or path == "/":
            return f"{origin}/c/"
        if path.rstrip("/").lower().endswith("/c"):
            return f"{origin}{path.rstrip('/')}/"
        return self.config["portal_url"]

    def build_headers(self, include_auth: bool = True) -> Dict[str, str]:
        mac_val = quote(self.config["mac"], safe="") if self.encode_mac_cookie else self.config["mac"]
        tz_val = quote(self.config["timezone"], safe="") if self.encode_mac_cookie else self.config["timezone"]

        # Preserve server-issued session cookies (e.g. PHPSESSID) alongside MAG cookies!
        cookie_pairs: Dict[str, str] = {}
        for c in self.session.cookies:
            cookie_pairs[c.name] = c.value
        cookie_pairs["mac"] = mac_val
        cookie_pairs["stb_lang"] = "en"
        cookie_pairs["timezone"] = tz_val
        cookie_header = "; ".join(f"{k}={v}" for k, v in cookie_pairs.items())

        headers = {
            "User-Agent": MAG_USER_AGENT,
            "X-User-Agent": f"Model: {self.config['stb_type']}; Link: WiFi",
            "Cookie": cookie_header,
            "Referer": self._portal_referer(),
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Connection": "keep-alive",
        }
        if include_auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _parse_json_body(self, text: str, action: str, endpoint: str, status_code: int) -> Dict[str, Any]:
        cleaned = (text or "").lstrip("\ufeff").strip()
        if not cleaned:
            raise StalkerError(
                f"Portal returned an empty response during '{action}' at {endpoint} (HTTP {status_code})."
            )
        if cleaned.lower().startswith("authorization failed"):
            raise StalkerError(
                f"Portal returned 'Authorization failed' during '{action}' — verify your MAC address or account status."
            )
        try:
            data = json.loads(cleaned)
        except ValueError as exc:
            # Handle occasional JSONP / comment wrappers around JSON
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if m:
                try:
                    data = json.loads(m.group(0))
                except ValueError:
                    snippet = cleaned[:160].replace("\n", " ")
                    raise StalkerError(
                        f"Portal did not return JSON during '{action}' (HTTP {status_code}: {snippet})"
                    ) from exc
            else:
                snippet = cleaned[:160].replace("\n", " ")
                raise StalkerError(
                    f"Portal did not return JSON during '{action}' (HTTP {status_code}: {snippet})"
                ) from exc
        if not isinstance(data, dict):
            raise StalkerError(f"Unexpected non-object JSON response during '{action}'.")
        return data

    def _request_json(
        self,
        endpoint: str,
        params: Dict[str, Any],
        include_auth: bool = True,
        method: str = "GET",
    ) -> Dict[str, Any]:
        action = str(params.get("action") or "request")
        req_params = dict(params)
        req_params.setdefault("JsHttpRequest", "1-xml")
        if include_auth and self.token and self.pass_token_in_query:
            req_params.setdefault("token", self.token)

        def _do_req(p: Dict[str, Any]):
            hdrs = self.build_headers(include_auth=include_auth)
            if method.upper() == "POST":
                return self.session.post(
                    endpoint,
                    data=p,
                    headers=hdrs,
                    timeout=self.timeout,
                    allow_redirects=True,
                )
            return self.session.get(
                endpoint,
                params=p,
                headers=hdrs,
                timeout=self.timeout,
                allow_redirects=True,
            )

        resp = _do_req(req_params)
        resp.raise_for_status()
        text = (resp.text or "").strip()

        # Many Apache/FastCGI Stalker portals strip the Authorization header and require token in query params
        if (
            include_auth
            and self.token
            and not self.pass_token_in_query
            and (not text or text.lower().startswith("authorization failed"))
        ):
            retry_params = dict(req_params)
            retry_params["token"] = self.token
            resp2 = _do_req(retry_params)
            resp2.raise_for_status()
            text2 = (resp2.text or "").strip()
            if text2 and not text2.lower().startswith("authorization failed"):
                self.pass_token_in_query = True
                return self._parse_json_body(text2, action, endpoint, resp2.status_code)

        return self._parse_json_body(text, action, endpoint, resp.status_code)

    def _warmup_portal_session(self) -> None:
        """Fetch portal landing page once so PHP/WAF session cookies (PHPSESSID) are established."""
        try:
            self.session.get(
                self._portal_referer(),
                headers=self.build_headers(include_auth=False),
                timeout=min(self.timeout, 10),
                allow_redirects=True,
            )
        except Exception:
            pass

    def handshake(self) -> Tuple[str, str]:
        """Discover working endpoint and obtain bearer token via stb/handshake."""
        errors: List[str] = []
        endpoints = candidate_portal_endpoints(
            self.config["portal_url"], preferred_endpoint=self.endpoint
        )

        # Pass 1: standard URL-encoded MAC cookie; Pass 2: warm up /c/ + raw MAC cookie
        for attempt_idx, enc_mac in enumerate((True, False)):
            self.encode_mac_cookie = enc_mac
            if attempt_idx == 1:
                self._warmup_portal_session()
            for ep in endpoints:
                try:
                    data = self._request_json(
                        ep,
                        {"type": "stb", "action": "handshake", "token": "", "prehash": "0"},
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
        """Perform handshake + get_profile + optional username/password do_auth."""
        self.handshake()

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

        # Call get_profile first (standard MAG flow); tolerate empty responses on minimal portals
        for step_flag in ("0", "1"):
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
                        "auth_second_step": step_flag,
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
                    if js.get("id") or js.get("mac") or js.get("status") is not None:
                        break
            except StalkerError as exc:
                if "Portal profile error:" in str(exc):
                    raise
                # Empty / unsupported get_profile on minimal or Xtream-UI Stalker portals: keep going
                continue
            except Exception:
                continue

        # Optional username/password login (do_auth) — try GET, then POST; tolerate empty on MAC-only portals
        username = self.config.get("username") or ""
        password = self.config.get("password") or ""
        if username or password:
            auth_params = {
                "type": "stb",
                "action": "do_auth",
                "login": username,
                "password": password,
                "device_id": self.ids["device_id"],
                "device_id2": self.ids["device_id2"],
            }
            auth_data: Optional[Dict[str, Any]] = None
            for method in ("GET", "POST"):
                try:
                    auth_data = self._request_json(self.endpoint, auth_params, method=method)
                    break
                except Exception:
                    continue
            if auth_data is not None:
                auth_js = auth_data.get("js")
                if auth_js is False or (isinstance(auth_js, dict) and auth_js.get("status") is False):
                    raise StalkerError("Portal rejected the provided username/password.")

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
            try:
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
            except Exception:
                break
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
        last_ch_error = ""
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
        except Exception as exc:
            last_ch_error = str(exc)
            raw_channels = []

        if not raw_channels:
            raw_channels = self._fetch_channels_paginated()

        if not raw_channels:
            detail = f" ({last_ch_error})" if last_ch_error else ""
            raise StalkerError(
                "Connected to Stalker portal, but no live TV channels were returned"
                f"{detail}. Verify that this MAC address / account is active on the portal."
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

    def create_link(self, cmd: str, channel_id: str = "") -> str:
        """Call itv/create_link to obtain a fresh playable stream URL."""
        stripped_cmd = strip_cmd_prefix(cmd)
        stream_id = _extract_stream_id(cmd, channel_id)

        attempts: List[Tuple[str, str]] = []

        def _add_attempt(c: str, fs: str) -> None:
            pair = (c, fs)
            if c and pair not in attempts:
                attempts.append(pair)

        # Xtream-UI / XUI.ONE portals return '/play/live.php?...&play_token=' in get_all_channels;
        # their create_link expects 'ffrt http://localhost/ch/<stream_id>' first to avoid wasting tokens.
        if stream_id and "/play/live.php" in (cmd or "").lower():
            _add_attempt(f"ffrt http://localhost/ch/{stream_id}", "")
            _add_attempt(f"ffrt http://localhost/ch/{stream_id}", "undefined")

        _add_attempt(cmd, "undefined")
        _add_attempt(cmd, "")
        if stream_id:
            _add_attempt(f"ffrt http://localhost/ch/{stream_id}", "undefined")
            _add_attempt(f"ffrt http://localhost/ch/{stream_id}", "")
            _add_attempt(f"ffmpeg http://localhost/ch/{stream_id}", "")
            _add_attempt(f"ffrt http://localhost/ch/{stream_id}_", "")
        if stripped_cmd and stripped_cmd != cmd:
            _add_attempt(stripped_cmd, "")

        token_url_missing_stream = ""
        last_candidate = ""
        for cmd_arg, forced_storage in attempts:
            try:
                data = self._request_json(
                    self.endpoint,
                    {
                        "type": "itv",
                        "action": "create_link",
                        "cmd": cmd_arg,
                        "series": "",
                        "forced_storage": forced_storage,
                        "disable_ad": "0",
                        "download": "0",
                    },
                )
            except Exception:
                continue
            js = data.get("js")
            raw_url = ""
            if isinstance(js, dict):
                raw_url = str(js.get("cmd") or "").strip()
            elif isinstance(js, str) and js.strip():
                raw_url = js.strip()
            if not raw_url:
                continue
            normalized = _normalize_stream_url(raw_url, self.config["portal_url"])
            if _is_playable_stream_url(normalized, self.config["portal_url"]):
                return normalized
            if _has_empty_stream_param(normalized) and not token_url_missing_stream:
                token_url_missing_stream = normalized
            last_candidate = normalized

        if token_url_missing_stream and stream_id:
            repaired = _inject_stream_id(token_url_missing_stream, stream_id)
            if _is_playable_stream_url(repaired, self.config["portal_url"]):
                return repaired
        return last_candidate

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
    channel_id = parsed["channel_id"]
    cmd = parsed["cmd"]
    use_tmp = parsed["use_http_tmp_link"]

    source = get_db().get_m3u_source(source_id)
    if not source:
        raise StalkerError(f"Stalker source '{source_id}' not found.")
    cfg = source.get("source_config") or {}
    client = StalkerClient(cfg, timeout=15)
    stream_mode = client.config["stream_mode"]
    portal_url = client.config["portal_url"]

    def _stream_headers() -> Dict[str, str]:
        hdrs = client.build_headers(include_auth=False)
        return {
            "User-Agent": hdrs["User-Agent"],
            "X-User-Agent": hdrs["X-User-Agent"],
            "Cookie": hdrs["Cookie"],
            "Referer": hdrs["Referer"],
            "Accept": "*/*",
        }

    # Direct fallback only if cmd itself is a real non-localhost HTTP(S) URL
    direct_fallback = _normalize_stream_url(cmd, portal_url)

    # Check cached session (endpoint, token, PHP cookies, auth quirks)
    now = time.monotonic()
    cached_session: Optional[Dict[str, Any]] = None
    with _TOKEN_LOCK:
        entry = _TOKEN_CACHE.get(source_id)
        if entry and (now - entry["ts"]) < TOKEN_TTL_SECONDS:
            cached_session = dict(entry)

    for attempt in range(2):
        try:
            if attempt == 0 and cached_session:
                client.endpoint = cached_session["endpoint"]
                client.token = cached_session["token"]
                client.encode_mac_cookie = cached_session["encode_mac_cookie"]
                client.pass_token_in_query = cached_session["pass_token_in_query"]
                for ck, cv in (cached_session.get("cookies") or {}).items():
                    client.session.cookies.set(ck, cv)
            else:
                client.authenticate()
                with _TOKEN_LOCK:
                    _TOKEN_CACHE[source_id] = {
                        "endpoint": client.endpoint,
                        "token": client.token,
                        "encode_mac_cookie": client.encode_mac_cookie,
                        "pass_token_in_query": client.pass_token_in_query,
                        "cookies": {c.name: c.value for c in client.session.cookies},
                        "ts": time.monotonic(),
                    }

            resolved = client.create_link(cmd, channel_id=channel_id)
            if _is_playable_stream_url(resolved, portal_url):
                return resolved, _stream_headers(), stream_mode
            # If cached token yielded empty/localhost link, retry once with fresh handshake
            if attempt == 0 and cached_session:
                invalidate_stalker_token(source_id)
                continue
            break
        except Exception:
            if attempt == 0 and cached_session:
                invalidate_stalker_token(source_id)
                continue
            if not use_tmp and _is_playable_stream_url(direct_fallback, portal_url):
                return direct_fallback, _stream_headers(), stream_mode
            raise

    if _is_playable_stream_url(direct_fallback, portal_url):
        return direct_fallback, _stream_headers(), stream_mode
    raise StalkerError(
        "Stalker portal did not return a playable stream URL for this channel "
        f"(cmd={cmd[:80]})."
    )


def _build_stream_ua_variants(
    mag_headers: Dict[str, str],
    preferred_ua: str = "",
) -> List[Tuple[str, Dict[str, str]]]:
    """Return ordered (label, headers) attempts for live Stalker stream playback."""
    variants: Dict[str, Dict[str, str]] = {
        "Lavf": {
            "User-Agent": LAVF_USER_AGENT,
            "Accept": "*/*",
            "Connection": "keep-alive",
        },
        "MAG200": {k: v for k, v in mag_headers.items() if v},
        "VLC": {
            "User-Agent": VLC_USER_AGENT,
            "Accept": "*/*",
            "Connection": "keep-alive",
        },
    }
    order = ["Lavf", "MAG200", "VLC"]
    if preferred_ua in order:
        order = [preferred_ua] + [k for k in order if k != preferred_ua]
    return [(label, variants[label]) for label in order]


def _get_preferred_stream_ua(source_id: str) -> str:
    with _TOKEN_LOCK:
        entry = _TOKEN_CACHE.get(source_id)
        return str((entry or {}).get("stream_ua") or "")


def _set_preferred_stream_ua(source_id: str, ua_label: str) -> None:
    if not source_id or not ua_label:
        return
    with _TOKEN_LOCK:
        entry = _TOKEN_CACHE.get(source_id)
        if entry is not None:
            entry["stream_ua"] = ua_label


def probe_channel_stream(channel: Dict[str, Any]) -> Dict[str, Any]:
    """Resolve and probe a channel's live stream (reads up to 4 KB) with fresh tokens per UA retry."""
    stream_url = (channel.get("stream_url") or "").strip()
    parsed = parse_stalker_stream_uri(stream_url)
    raw_cmd = parsed["cmd"] if parsed else ""
    source_id = parsed["source_id"] if parsed else ""
    stream_mode = "redirect"

    if parsed:
        try:
            first_url, mag_headers, stream_mode = resolve_stalker_stream_url(channel)
        except Exception as exc:
            return {
                "ok": False,
                "is_stalker": True,
                "raw_cmd": raw_cmd,
                "resolved_url": "",
                "stream_mode": stream_mode,
                "http_status": None,
                "content_type": "",
                "bytes_read": 0,
                "used_user_agent": "",
                "error": str(exc),
            }
        pref_ua = _get_preferred_stream_ua(source_id)
        header_variants = _build_stream_ua_variants(mag_headers, preferred_ua=pref_ua)
    else:
        first_url = stream_url
        header_variants = [("Default", {"User-Agent": LAVF_USER_AGENT, "Accept": "*/*"})]

    last_url = first_url
    last_status = None
    last_ct = ""
    last_ua = ""
    attempt_notes: List[str] = []
    body_snippet = ""

    for idx, (ua_label, hdrs) in enumerate(header_variants):
        last_ua = ua_label
        # For Stalker portals with single-use play_tokens, always mint a fresh URL on retry!
        if parsed and idx > 0:
            try:
                cur_url, fresh_mag, _ = resolve_stalker_stream_url(channel)
                if ua_label == "MAG200":
                    hdrs = {k: v for k, v in fresh_mag.items() if v}
            except Exception as exc:
                attempt_notes.append(f"{ua_label}:resolve_err({exc})")
                continue
        else:
            cur_url = first_url
        last_url = cur_url

        try:
            with requests.get(
                cur_url,
                headers={k: v for k, v in hdrs.items() if v},
                stream=True,
                timeout=12,
                allow_redirects=True,
            ) as resp:
                last_status = resp.status_code
                last_ct = resp.headers.get("content-type", "")
                if resp.status_code < 400:
                    sample = b""
                    for chunk in resp.iter_content(chunk_size=4096):
                        if chunk:
                            sample = chunk
                            break
                    if source_id:
                        _set_preferred_stream_ua(source_id, ua_label)
                    return {
                        "ok": True,
                        "is_stalker": bool(parsed),
                        "raw_cmd": raw_cmd,
                        "resolved_url": cur_url,
                        "stream_mode": stream_mode,
                        "http_status": resp.status_code,
                        "content_type": last_ct,
                        "bytes_read": len(sample),
                        "used_user_agent": ua_label,
                        "error": "",
                    }
                # Capture any short diagnostic text returned by the server
                if not body_snippet and ("text" in last_ct.lower() or "json" in last_ct.lower()):
                    try:
                        raw_b = next(resp.iter_content(chunk_size=256), b"")
                        txt = raw_b.decode("utf-8", errors="ignore").strip()
                        txt = re.sub(r"<[^>]+>", " ", txt)
                        txt = re.sub(r"\s+", " ", txt).strip()[:120]
                        if txt:
                            body_snippet = txt
                    except Exception:
                        pass
                attempt_notes.append(f"{ua_label}:{resp.status_code}")
        except Exception as exc:
            attempt_notes.append(f"{ua_label}:{exc}")

    hint = ""
    if last_status == 456:
        hint = " (HTTP 456 on Stalker/XUI usually means this MAC is active on another device/max connections, or requires a matching Serial Number/Device ID in Creds)"
    body_note = f' — "{body_snippet}"' if body_snippet else ""
    summary_err = (
        f"Upstream failed [{', '.join(attempt_notes)}]{body_note}{hint}"
        if attempt_notes
        else "Stream probe failed"
    )

    return {
        "ok": False,
        "is_stalker": bool(parsed),
        "raw_cmd": raw_cmd,
        "resolved_url": last_url,
        "stream_mode": stream_mode,
        "http_status": last_status,
        "content_type": last_ct,
        "bytes_read": 0,
        "used_user_agent": last_ua,
        "error": summary_err,
    }


async def proxy_live_stream(
    target_url: str,
    headers: Dict[str, str],
    try_lavf_fallback: bool = True,
    resolve_fn: Optional[Callable[[], Tuple[str, Dict[str, str], str]]] = None,
    source_id: str = "",
) -> Response:
    """Proxy a live MPEG-TS or HLS stream with fresh-token Lavf/MAG/VLC fallback and HLS URL rewriting."""
    clean_primary = {k: v for k, v in headers.items() if v}
    if try_lavf_fallback:
        pref_ua = _get_preferred_stream_ua(source_id) if source_id else ""
        attempt_specs = _build_stream_ua_variants(clean_primary, preferred_ua=pref_ua)
    else:
        attempt_specs = [("Primary", clean_primary)]

    client: Optional[httpx.AsyncClient] = None
    upstream: Optional[httpx.Response] = None
    last_error = ""

    for idx, (ua_label, hdrs) in enumerate(attempt_specs):
        cur_url = target_url
        if idx > 0 and resolve_fn is not None:
            try:
                cur_url, fresh_mag, _ = await run_in_threadpool(resolve_fn)
                if ua_label == "MAG200":
                    hdrs = {k: v for k, v in fresh_mag.items() if v}
            except Exception as exc:
                last_error = str(exc)
                continue

        client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(15.0, read=None),
        )
        req = client.build_request("GET", cur_url, headers=hdrs)
        try:
            upstream = await client.send(req, stream=True)
        except Exception as exc:
            last_error = str(exc)
            await client.aclose()
            client = None
            upstream = None
            continue

        if upstream.status_code < 400:
            if source_id:
                _set_preferred_stream_ua(source_id, ua_label)
            break

        last_error = f"Upstream returned HTTP {upstream.status_code} ({ua_label})"
        logger.warning(
            "Stalker/M3U proxy upstream HTTP %s for %s (UA=%s)",
            upstream.status_code,
            cur_url.split("?")[0],
            ua_label,
        )
        await upstream.aclose()
        await client.aclose()
        upstream = None
        client = None

    if upstream is None or client is None:
        raise HTTPException(
            status_code=502,
            detail=f"Upstream stream error: {last_error or 'connection failed'}",
        )

    ct = upstream.headers.get("content-type", "") or "video/mp2t"
    final_url = str(upstream.url)
    is_hls = (
        "mpegurl" in ct.lower()
        or urlparse(final_url).path.lower().endswith(".m3u8")
    )

    if is_hls:
        try:
            body_bytes = await upstream.aread()
        finally:
            await upstream.aclose()
            await client.aclose()
        rewritten = rewrite_hls_playlist(
            body_bytes.decode("utf-8", errors="replace"), final_url
        )
        return Response(
            content=rewritten,
            media_type="application/vnd.apple.mpegurl; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    async def stream_gen():
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        stream_gen(),
        media_type=ct,
        headers={
            "Cache-Control": "no-store",
            "Accept-Ranges": "none",
        },
    )
