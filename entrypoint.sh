#!/bin/sh
set -e

DATA_DIR="${DATA_DIR:-/data}"
PORTAL_HOST="${PORTAL_HOST:-0.0.0.0}"
PORTAL_PORT="${PORTAL_PORT:-8080}"

mkdir -p "$DATA_DIR/portal" "$DATA_DIR/profiles"

# Optional PUID / PGID support for host bind mounts (Unraid, Synology, Linux NAS)
if [ "$(id -u)" = "0" ] && [ -n "${PUID:-}" ] && [ -n "${PGID:-}" ]; then
    if ! getent group gracenote >/dev/null 2>&1; then
        groupadd -o -g "$PGID" gracenote
    fi
    if ! id -u gracenote >/dev/null 2>&1; then
        useradd -o -u "$PUID" -g "$PGID" -d "$DATA_DIR" -s /usr/sbin/nologin gracenote
    fi
    chown -R "$PUID:$PGID" "$DATA_DIR"
    exec gosu "$PUID:$PGID" uvicorn app.main:app --host "$PORTAL_HOST" --port "$PORTAL_PORT" --proxy-headers
fi

exec uvicorn app.main:app --host "$PORTAL_HOST" --port "$PORTAL_PORT" --proxy-headers
