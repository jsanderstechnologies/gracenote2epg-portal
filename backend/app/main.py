"""FastAPI application entrypoint for Gracenote2EPG Web Portal."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .database import get_db
from .profiles import ensure_default_profile
from .routers import (
    auth_router,
    backup_router,
    cache_router,
    config_router,
    logs_router,
    m3u_router,
    profiles_router,
    runs_router,
    schedule_router,
    stations_router,
    xmltv_router,
    xtream_router,
)
from .scheduler import get_scheduler
from .settings import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    import threading

    get_settings()
    db = get_db()
    ensure_default_profile()

    # Pre-warm XMLTV indexes in a background thread so UI loads immediately on boot
    def _prewarm():
        from .xmltv_service import get_xmltv_summary

        for prof in db.list_profiles():
            try:
                get_xmltv_summary(prof["id"])
            except Exception:
                pass

    threading.Thread(target=_prewarm, daemon=True, name="xmltv-prewarm").start()

    scheduler = get_scheduler()
    scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Gracenote2EPG Web Portal",
        version=__version__,
        description="Web management portal, scheduler, and XMLTV feed server for gracenote2epg.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router.router)
    app.include_router(backup_router.router)
    app.include_router(profiles_router.router)
    app.include_router(config_router.router)
    app.include_router(runs_router.router)
    app.include_router(schedule_router.router)
    app.include_router(stations_router.router)
    app.include_router(cache_router.router)
    app.include_router(logs_router.router)
    app.include_router(m3u_router.api_router)
    app.include_router(xtream_router.config_router)
    app.include_router(xmltv_router.epg_api_router)
    # Register combined /xmltv/combined.xml and /playlist.m3u BEFORE /xmltv/{profile_id}.xml
    app.include_router(m3u_router.feed_router)
    app.include_router(xmltv_router.feed_router)

    settings = get_settings()
    static_dir = settings.static_dir
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    app.include_router(xtream_router.xtream_router)

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if (
            full_path.startswith("api/")
            or full_path.startswith("xmltv")
            or full_path.startswith("m3u/")
            or full_path.startswith("live/")
            or full_path.startswith("stalker/")
            or full_path in ("playlist.m3u", "player_api.php", "xmltv.php", "get.php")
        ):
            raise HTTPException(status_code=404, detail="Not found")
        if static_dir.is_dir():
            candidate = (static_dir / full_path).resolve()
            if (
                full_path
                and str(candidate).startswith(str(static_dir.resolve()))
                and candidate.is_file()
            ):
                return FileResponse(candidate)
            index_file = static_dir / "index.html"
            if index_file.is_file():
                return FileResponse(index_file)
        return {
            "service": "Gracenote2EPG Web Portal",
            "version": __version__,
            "message": "Frontend static build not found. Run `npm run build` in frontend/ or build via Docker.",
            "docs": "/docs",
        }

    return app


app = create_app()
