"""Runtime environment configuration for the Gracenote2EPG Web Portal."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass
class PortalSettings:
    data_dir: Path
    portal_dir: Path
    profiles_dir: Path
    static_dir: Path
    portal_user: str
    portal_pass: str
    xmltv_api_key: str
    session_secret: str
    host: str
    port: int
    timezone: str
    gracenote_python: str
    default_cron: str

    @property
    def auth_enabled(self) -> bool:
        return bool(self.portal_user and self.portal_pass)

    @property
    def xmltv_key_required(self) -> bool:
        return bool(self.xmltv_api_key)


def _load_or_create_secret(portal_dir: Path) -> str:
    env_secret = os.environ.get("PORTAL_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    portal_dir.mkdir(parents=True, exist_ok=True)
    secret_file = portal_dir / ".session_secret"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_hex(32)
    try:
        secret_file.write_text(generated, encoding="utf-8")
        try:
            os.chmod(secret_file, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return generated


def load_settings() -> PortalSettings:
    data_dir = Path(os.environ.get("DATA_DIR", "/data")).resolve()
    portal_dir = data_dir / "portal"
    profiles_dir = data_dir / "profiles"
    default_static = Path(__file__).resolve().parent.parent / "static"
    static_dir = Path(os.environ.get("STATIC_DIR", str(default_static))).resolve()

    portal_dir.mkdir(parents=True, exist_ok=True)
    profiles_dir.mkdir(parents=True, exist_ok=True)

    return PortalSettings(
        data_dir=data_dir,
        portal_dir=portal_dir,
        profiles_dir=profiles_dir,
        static_dir=static_dir,
        portal_user=os.environ.get("PORTAL_USER", "").strip(),
        portal_pass=os.environ.get("PORTAL_PASS", "").strip(),
        xmltv_api_key=os.environ.get("XMLTV_API_KEY", "").strip(),
        session_secret=_load_or_create_secret(portal_dir),
        host=os.environ.get("PORTAL_HOST", "0.0.0.0"),
        port=int(os.environ.get("PORTAL_PORT", "8080")),
        timezone=os.environ.get("TZ", "UTC"),
        gracenote_python=os.environ.get("GRACENOTE_PYTHON", "").strip(),
        default_cron=os.environ.get("DEFAULT_CRON", "0 3 * * *").strip() or "0 3 * * *",
    )


_settings: PortalSettings | None = None


def get_settings() -> PortalSettings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reset_settings() -> PortalSettings:
    global _settings
    _settings = load_settings()
    return _settings
