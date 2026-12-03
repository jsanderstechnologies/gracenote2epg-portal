# Gracenote2EPG Web Portal

[![CI](https://github.com/jsanderstechnologies/gracenote2epg-portal/actions/workflows/ci.yml/badge.svg)](https://github.com/jsanderstechnologies/gracenote2epg-portal/actions/workflows/ci.yml)
[![Release & Docker](https://github.com/jsanderstechnologies/gracenote2epg-portal/actions/workflows/release.yml/badge.svg)](https://github.com/jsanderstechnologies/gracenote2epg-portal/actions/workflows/release.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

A self-hosted Docker web portal, cron scheduler, and HTTP XMLTV feed server for operating [jsanderstechnologies/gracenote2epg](https://github.com/jsanderstechnologies/gracenote2epg).

Pre-built multi-architecture Docker images (`linux/amd64` and `linux/arm64`) are published automatically to GitHub Container Registry (`ghcr.io`).

---

## Install & Run (Pre-built Image)

### Option 1: Docker Compose (Recommended)

Download [`docker-compose.yml`](https://raw.githubusercontent.com/jsanderstechnologies/gracenote2epg-portal/main/docker-compose.yml) (or copy it from below) and start the container:

```bash
curl -fsSLO https://raw.githubusercontent.com/jsanderstechnologies/gracenote2epg-portal/main/docker-compose.yml
docker compose up -d
```

### Option 2: One-Line `docker run`

```bash
docker run -d \
  --name gracenote2epg-portal \
  --restart unless-stopped \
  -p 8080:8080 \
  -v gracenote2epg-data:/data \
  -e TZ=America/Chicago \
  ghcr.io/jsanderstechnologies/gracenote2epg-portal:latest
```

Open **`http://<your-host>:8080`** in your browser to configure your ZIP/postal code, test your lineup, pick stations, set a cron schedule, and run your first grab.

### Option 3: Build Locally from Source

```bash
git clone https://github.com/jsanderstechnologies/gracenote2epg-portal.git
cd gracenote2epg-portal
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

---

## Features

- **Full `gracenote2epg` v9 Configuration Editor** — Manage all 25 settings (location/lineup, days, `xdetails`/`xdesc`, language detection, genres, icons, TVheadend integration, retention policies, adaptive parallel downloads, and `<imagesources>` mirrors), plus a **Raw XML editor** and automatic **Config Backups** with one-click restore.
- **Lineup Detector & TVheadend Connection Tester** — Auto-resolve US ZIP / Canadian postal codes into Gracenote OTA lineup IDs and `tvtv.us` / `tvtv.ca` lookup URLs, and test TVheadend API connectivity directly from the UI.
- **Interactive Station Picker (`slist`)** — Browse channels from cached guide blocks, generated `xmltv.xml`, or fetch live stations straight from Gracenote, then toggle and save your station filter.
- **Run Now & Live Streaming Console** — Trigger manual grabs with optional CLI overrides (`--days`, `--refresh` / `--norefresh`, `--debug` / `--warning`), watch real-time output over Server-Sent Events (SSE), cancel running jobs, and review persistent run history with download/cache statistics.
- **Built-in Cron Scheduler** — Configure per-profile 5-field cron schedules with presets, next-5-run previews, timezone support (`TZ`), and optional run-on-startup.
- **Multi-Profile / Multi-Lineup Support** — Maintain separate OTA, cable, or regional lineups, each with its own `gracenote2epg.xml`, cache, schedule, and dedicated XMLTV endpoint.
- **HTTP XMLTV Feed Server & EPG Inspector** — Serve `xmltv.xml` and `xmltv.xml.gz` directly over HTTP for Jellyfin, Plex, Emby, Channels DVR, TiviMate, Threadfin/xTeVe, or TVheadend, and browse/search channels & programmes right in the browser.
- **Cache, Backup & Log Managers** — Inspect disk usage (`guide/`, `series/`, `movies/`, XMLTV backups, logs), selectively clear caches, download or roll back XMLTV backups, and tail/filter/download `gracenote2epg.log` and rotated log archives.
- **Optional Authentication** — Open on your LAN by default, or enable login protection (`PORTAL_USER` / `PORTAL_PASS`) and XMLTV API key protection (`XMLTV_API_KEY`).

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `TZ` | `UTC` | Container timezone (e.g. `America/Chicago`, `America/Toronto`) used by cron schedules and XMLTV timestamps. |
| `DATA_DIR` | `/data` | Persistent directory storing portal SQLite DB, configs, caches, XMLTV files, and logs. |
| `PORTAL_PORT` | `8080` | HTTP port exposed by the portal. |
| `PORTAL_USER` | *(empty)* | Set together with `PORTAL_PASS` to require login (and HTTP Basic Auth on API endpoints). |
| `PORTAL_PASS` | *(empty)* | Password for portal authentication. |
| `PORTAL_SECRET_KEY` | *(auto-generated)* | HMAC key for session cookies (auto-persisted in `/data/portal/.session_secret` if unset). |
| `XMLTV_API_KEY` | *(empty)* | Optional API key required to access `/xmltv.xml` and `/xmltv/<profile>.xml` via `?key=...` or `X-API-Key`. |
| `DEFAULT_CRON` | `0 3 * * *` | Default cron expression assigned to newly created profiles. |
| `PUID` / `PGID` | *(unset)* | Optional UID/GID to run as when using host bind mounts on Linux/Unraid/Synology. |

---

## XMLTV Feed URLs

- **Default profile**:
  - `http://<host>:8080/xmltv.xml`
  - `http://<host>:8080/xmltv.xml.gz`
- **Additional profiles** (e.g. profile ID `cable-hd`):
  - `http://<host>:8080/xmltv/cable-hd.xml`
  - `http://<host>:8080/xmltv/cable-hd.xml.gz`

If `XMLTV_API_KEY` is configured, append `?key=<your-key>` to the URL (or send header `X-API-Key: <your-key>`).

### Media Server Setup

- **Jellyfin**: Dashboard → Live TV → Guide Data Providers → **XMLTV** → paste `http://<host>:8080/xmltv.xml`.
- **Plex**: Settings → Live TV & DVR → Set up DVR → *Have an XMLTV guide on your server?* → enter `http://<host>:8080/xmltv.xml`.
- **Emby / TiviMate / Threadfin / xTeVe**: Add `http://<host>:8080/xmltv.xml` (or `.xml.gz`) as your XMLTV EPG source.
- **TVheadend**: Consume `/xmltv.xml` via an external grabber script, or enable TVheadend integration inside the Configuration page to automatically match and filter your enabled TVheadend channels.

---

## Updating

```bash
docker compose pull
docker compose up -d
```

You can also trigger a manual rebuild anytime from the **Actions → Release & Publish Docker Image → Run workflow** button in GitHub (with an optional `gracenote2epg_ref` input to pick up a specific branch or tag from `jsanderstechnologies/gracenote2epg`).

---

## Persistent Data Layout (`/data`)

```text
/data/
├── portal/
│   ├── portal.db                 # Profiles, cron schedules, and run history
│   └── .session_secret           # Auto-generated session cookie signing key
└── profiles/
    └── default/                  # Each profile has its own isolated basedir
        ├── conf/
        │   └── gracenote2epg.xml # Native gracenote2epg v9 XML config + backups
        ├── cache/
        │   ├── xmltv.xml         # Active generated XMLTV guide + timestamped backups
        │   ├── guide/            # Compressed 3-hour guide block cache
        │   ├── series/           # TV series metadata cache
        │   └── movies/           # Movie metadata cache
        └── log/
            └── gracenote2epg.log # Grabber logs & rotated archives
```

---

## Local Development (Without Docker)

### Backend

```bash
cd backend
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install "gracenote2epg[full] @ git+https://github.com/jsanderstechnologies/gracenote2epg.git"
DATA_DIR=../data uvicorn app.main:app --reload --port 8080
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Vite runs at `http://localhost:5173` and proxies `/api` and `/xmltv` to `http://localhost:8080`.

## License

GPL-3.0 — matching [gracenote2epg](https://github.com/jsanderstechnologies/gracenote2epg).
