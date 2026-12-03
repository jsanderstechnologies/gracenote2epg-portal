"""Optional session & HTTP Basic authentication + XMLTV API key checks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Optional

from fastapi import HTTPException, Request, status

from .settings import PortalSettings, get_settings

SESSION_COOKIE_NAME = "g2epg_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days


def _sign_token(username: str, issued_at: int, secret: str) -> str:
    payload = f"{username}:{issued_at}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def create_session_token(username: str, settings: Optional[PortalSettings] = None) -> str:
    cfg = settings or get_settings()
    return _sign_token(username, int(time.time()), cfg.session_secret)


def verify_session_token(token: str, settings: Optional[PortalSettings] = None) -> Optional[str]:
    cfg = settings or get_settings()
    if not token:
        return None
    parts = token.split(":")
    if len(parts) != 3:
        return None
    username, issued_str, provided_sig = parts
    try:
        issued_at = int(issued_str)
    except ValueError:
        return None
    if time.time() - issued_at > SESSION_TTL_SECONDS:
        return None
    expected = _sign_token(username, issued_at, cfg.session_secret).split(":")[-1]
    if not hmac.compare_digest(provided_sig, expected):
        return None
    if not hmac.compare_digest(username, cfg.portal_user):
        return None
    return username


def verify_credentials(username: str, password: str, settings: Optional[PortalSettings] = None) -> bool:
    cfg = settings or get_settings()
    if not cfg.auth_enabled:
        return True
    user_ok = hmac.compare_digest(username or "", cfg.portal_user)
    pass_ok = hmac.compare_digest(password or "", cfg.portal_pass)
    return user_ok and pass_ok


def _check_basic_auth(request: Request, cfg: PortalSettings) -> Optional[str]:
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Basic "):
        return None
    try:
        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
        username, _, password = decoded.partition(":")
    except Exception:
        return None
    if verify_credentials(username, password, cfg):
        return username
    return None


def get_authenticated_user(request: Request, settings: Optional[PortalSettings] = None) -> Optional[str]:
    cfg = settings or get_settings()
    if not cfg.auth_enabled:
        return "local"
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        user = verify_session_token(cookie_token, cfg)
        if user:
            return user
    return _check_basic_auth(request, cfg)


def require_auth(request: Request) -> str:
    """FastAPI dependency enforcing portal authentication when configured."""
    cfg = get_settings()
    user = get_authenticated_user(request, cfg)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="Gracenote2EPG Portal"'},
        )
    return user


def require_xmltv_access(request: Request) -> None:
    """Protect XMLTV feed endpoints when XMLTV_API_KEY is configured.

    Accepts `?key=<api_key>`, `X-API-Key: <api_key>`, or an authenticated portal session.
    """
    cfg = get_settings()
    if not cfg.xmltv_key_required:
        return
    provided = request.query_params.get("key") or request.headers.get("X-API-Key") or ""
    if provided and hmac.compare_digest(provided, cfg.xmltv_api_key):
        return
    # Also allow logged-in portal users to preview/download XMLTV directly
    if cfg.auth_enabled and get_authenticated_user(request, cfg) is not None:
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid XMLTV API key required (?key=... or X-API-Key header)",
    )
