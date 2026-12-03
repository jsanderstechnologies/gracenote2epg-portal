"""Authentication & system info endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

from .. import __version__ as portal_version
from ..auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    get_authenticated_user,
    verify_credentials,
)
from ..integrations import get_gracenote2epg_version
from ..settings import get_settings

router = APIRouter(prefix="/api", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


@router.get("/health")
def health():
    return {"status": "ok", "portal_version": portal_version}


@router.get("/auth/status")
def auth_status(request: Request):
    cfg = get_settings()
    user = get_authenticated_user(request, cfg)
    return {
        "auth_enabled": cfg.auth_enabled,
        "authenticated": user is not None,
        "username": user if cfg.auth_enabled else None,
        "xmltv_key_required": cfg.xmltv_key_required,
        "timezone": cfg.timezone,
        "portal_version": portal_version,
        "gracenote2epg_version": get_gracenote2epg_version(),
    }


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response):
    cfg = get_settings()
    if not cfg.auth_enabled:
        return {"ok": True, "username": "local"}
    if not verify_credentials(payload.username, payload.password, cfg):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    token = create_session_token(cfg.portal_user, cfg)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    return {"ok": True, "username": cfg.portal_user}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}
