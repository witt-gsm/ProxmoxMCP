# Proxmox MCP Server - Laufzeit-Image (WITT).
#
# Deutlich schlanker als der proalpha-mcp-Server: Proxmox wird ueber seine HTTPS-API
# (Port 8006) angesprochen, daher KEIN ODBC-Treiber und kein Host-Mount noetig.
#
# Secrets (PROXMOX_TOKEN_VALUE, MCP_SHARED_SECRET) und die Konfiguration kommen zur
# Laufzeit per env_file bzw. read-only Mount - nie ins Image (siehe docker-compose.yml).

# ---- Builder: Wheels bauen ----
FROM python:3.12-slim AS builder
WORKDIR /build
COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt

# ---- Runtime: schlank ----
FROM python:3.12-slim
# Version fuer den /health-Endpoint. Beim Build setzen, z. B.:
#   docker build --build-arg APP_VERSION=$(git rev-parse --short HEAD) .
ARG APP_VERSION=unbekannt
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    AUDIT_LOG_PATH=/data/audit.log \
    APP_VERSION=${APP_VERSION}

WORKDIR /app
COPY --from=builder /wheels /wheels
COPY requirements.txt .
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

# Nur Laufzeitcode. Konfiguration (config.json) und Secrets kommen zur Laufzeit.
COPY src ./src

# Nicht-root im Container; beschreibbares Verzeichnis fuer das Auditprotokoll.
RUN useradd --system --no-create-home --uid 10001 appuser \
    && mkdir -p /data && chown 10001:10001 /data
USER 10001
EXPOSE 8001

# HEALTHCHECK gegen /health (ohne Shared-Secret erreichbar). Bewusst mit Python statt
# curl - so bleibt das schlanke Image ohne Zusatzpaket. Exit 0 nur bei HTTP 200.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3).status==200 else 1)"

CMD ["python", "-m", "proxmox_mcp.server_http"]
