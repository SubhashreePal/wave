FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM caddy:2-alpine AS web
COPY --from=ui /ui/dist/ /srv/
COPY Caddyfile /etc/caddy/Caddyfile
EXPOSE 8443

FROM python:3.14-slim-bookworm AS api
WORKDIR /wave
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_DISABLE_TELEMETRY=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 ca-certificates \
    && rm -rf /var/lib/apt/lists/* && useradd -m -u 10001 wave
COPY backend/requirements.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt && pip check
COPY backend/ backend/
RUN mkdir .provider-usage .qdrant-data .fastembed-cache && chown wave .provider-usage .qdrant-data .fastembed-cache
USER wave
RUN python -c "from backend.app.providers.local import snapshot; snapshot(download=True)"
ENV HF_HUB_OFFLINE=1
HEALTHCHECK --interval=60s --timeout=30s --start-period=40s --retries=3 \
  CMD ["python","-c","from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/ready', timeout=26).close()"]
CMD ["python", "-m", "backend.app.main"]
