# Changelog

All notable changes to **Gracenote2EPG Web Portal** will be documented in this file.

## [v1.0.0] - 2026-12-02

### Added
- **Dockerized Web Portal** bundling `gracenote2epg[full]` from `jsanderstechnologies/gracenote2epg` with a FastAPI backend and React + Vite + Tailwind CSS v4 frontend.
- **Multi-Profile / Multi-Lineup Support** with isolated configs, caches, schedules, logs, and dedicated HTTP XMLTV URLs (`/xmltv.xml`, `/xmltv.xml.gz`, `/xmltv/<profile>.xml`, `/xmltv/<profile>.xml.gz`).
- **Full `gracenote2epg` v9 Configuration Editor** covering all 25 settings, `<imagesources>` mirror management, a raw XML editor, and automatic config backups with one-click restore.
- **Built-in Lineup Detector & TVheadend Connection Tester**.
- **Interactive Station Picker** to browse lineup channels from cached guide blocks, XMLTV, or a live Gracenote API fetch and manage `slist`.
- **Run Now, Live Streaming Console (SSE), Cancellation & Run History** with parsed station/episode/download statistics.
- **Per-Profile Cron Scheduler** with presets, live cron validation, next-5-run previews, timezone (`TZ`) support, and run-on-startup option.
- **EPG Inspector** to browse channels and search upcoming programmes inside generated `xmltv.xml` files.
- **Cache, Backup & Log Managers** with disk usage breakdown, selective cache clearing, XMLTV backup download/restore/delete, and log tail/search/download.
- **Optional Security** via `PORTAL_USER`/`PORTAL_PASS` session + HTTP Basic auth and `XMLTV_API_KEY` protection for XMLTV feed URLs.
- **Multi-Architecture Container Publishing** (`linux/amd64` and `linux/arm64`) to GitHub Container Registry (`ghcr.io`).
