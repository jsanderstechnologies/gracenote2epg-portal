# Stage 1: Build React + Vite + Tailwind frontend
FROM node:22-alpine AS frontend-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi

COPY frontend/ ./
RUN npm run build


# Stage 2: Python runtime with gracenote2epg[full] + FastAPI web portal
FROM python:3.12-slim AS runtime

ARG GRACENOTE2EPG_REPO=https://github.com/jsanderstechnologies/gracenote2epg.git
ARG GRACENOTE2EPG_REF=main
ARG GRACENOTE2EPG_SHA=latest

LABEL org.opencontainers.image.title="Gracenote2EPG Web Portal" \
      org.opencontainers.image.description="Dockerized web portal, cron scheduler, and HTTP XMLTV server for gracenote2epg" \
      org.opencontainers.image.source="https://github.com/jsanderstechnologies/gracenote2epg-portal" \
      org.opencontainers.image.url="https://github.com/jsanderstechnologies/gracenote2epg-portal" \
      org.opencontainers.image.licenses="GPL-3.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    STATIC_DIR=/app/static \
    PORTAL_HOST=0.0.0.0 \
    PORTAL_PORT=8080 \
    TZ=UTC

RUN apt-get update && apt-get install -y --no-install-recommends \
      git \
      gosu \
      tzdata \
      ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN echo "Installing gracenote2epg (${GRACENOTE2EPG_REF} @ ${GRACENOTE2EPG_SHA})" \
    && pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir "gracenote2epg[full] @ git+${GRACENOTE2EPG_REPO}@${GRACENOTE2EPG_REF}"

COPY backend/app ./app
COPY --from=frontend-builder /frontend/dist ./static
COPY entrypoint.sh /entrypoint.sh

RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh \
    && mkdir -p /data

VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORTAL_PORT\", \"8080\")}/api/health', timeout=4)" || exit 1

ENTRYPOINT ["/entrypoint.sh"]
