"""Pytest fixtures for Gracenote2EPG Web Portal backend tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.delenv("PORTAL_USER", raising=False)
    monkeypatch.delenv("PORTAL_PASS", raising=False)
    monkeypatch.delenv("XMLTV_API_KEY", raising=False)

    from app.database import reset_db
    from app.main import create_app
    from app.settings import reset_settings

    reset_settings()
    reset_db()
    app = create_app()
    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data_auth"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("PORTAL_USER", "admin")
    monkeypatch.setenv("PORTAL_PASS", "supersecret")
    monkeypatch.setenv("XMLTV_API_KEY", "feedkey123")

    from app.database import reset_db
    from app.main import create_app
    from app.settings import reset_settings

    reset_settings()
    reset_db()
    app = create_app()
    with TestClient(app) as tc:
        yield tc
