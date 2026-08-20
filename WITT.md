# WITT-Anpassungen — Proxmox-MCP-Server

> **Stand:** 2026-08 · Fork von `canvrno/ProxmoxMCP` unter `witt-gsm`.
> Betriebsmuster analog zum Schwester-Server **proalpha-mcp**.

Diese Datei beschreibt nur die WITT-spezifischen Ergänzungen. Die allgemeine
Bedienung steht im originalen `README.md`.

## 1. Was gegenüber dem Upstream geändert wurde

| Thema | Vorher (Upstream) | Jetzt (WITT) |
|---|---|---|
| Framework | `mcp.server.fastmcp` (im SDK 2.x entfernt → defekt) | eigenständiges Paket **`fastmcp`** (wie proalpha-mcp) |
| Transport | nur stdio (Cline/Desktop) | zusätzlich **HTTP** auf Port 8001 (`server_http.py`) |
| Zugriffsschutz | keiner | **Shared-Secret-Header `x-mcp-key`** (401 ohne gültigen Header) |
| Betrieb | manuell (uv/venv) | **Docker + docker-compose + systemd** |
| Audit | keins | **Audit-Datei + strukturiertes JSON-Log** je Werkzeugaufruf |
| VM-Befehle | immer aktiv | `execute_vm_command` **standardmäßig AUS** (Schalter `PROXMOX_ENABLE_VM_EXEC`) |
| Health | keins | Werkzeug `proxmox_health_check` + offene HTTP-Route `/health` |
| Secrets | Token-Wert in Config-Datei | Token-Wert per Umgebungsvariable, Config bleibt geheimnisfrei |

## 2. Sicherheitsmodell (kurz)

- **Zugriffskontrolle** erfolgt über den Header `x-mcp-key`, nicht über die Netz-Bindung
  (identisch zum proalpha-Server). Ohne gültigen Header → HTTP 401.
- `/health` ist **bewusst ungeschützt**, damit Docker/Ops den Zustand ohne Geheimnis prüfen können.
- **Lesebetrieb als Standard:** `execute_vm_command` (führt Shell-Befehle in VMs aus) wird nur
  registriert, wenn `PROXMOX_ENABLE_VM_EXEC=true` gesetzt ist.
- **Empfehlung:** Für den Proxmox-API-Token eine reine Leserolle (**PVEAuditor**) verwenden.
- **Audit/Log** enthalten nur Metadaten (Werkzeug, Identität, maskierte Parameter, Laufzeit) —
  keine Tokens, Kennwörter oder Ergebnisdaten. Der Parameter `command` wird maskiert.

## 3. Konfiguration

Zwei getrennte Dateien (analog proalpha), Vorlagen unter `proxmox-config/`:

1. **`config.json`** (geheimnisfrei) — Host, Port, Benutzer, Token-*Name*, Logging.
   Im Container read-only nach `/etc/proxmox-mcp/config.json` gemountet.
2. **`proxmox.env`** (Secrets, außerhalb des Repos, z. B. `/etc/witt-mcp/proxmox.env`):
   - `PROXMOX_TOKEN_VALUE` — API-Token-Wert (Geheimnis)
   - `MCP_SHARED_SECRET` — Wert des `x-mcp-key`-Headers
   - optional `PROXMOX_ENABLE_VM_EXEC=true`

## 4. Betrieb

### Lokal / Entwicklung (stdio, für Cline/Claude Desktop)
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
PYTHONPATH=src PROXMOX_MCP_CONFIG=proxmox-config/config.json python -m proxmox_mcp.server
```

### Lokal / HTTP-Test (ohne Docker)
```bash
export PYTHONPATH=src
export PROXMOX_MCP_CONFIG=proxmox-config/config.json
export PROXMOX_TOKEN_VALUE=... MCP_SHARED_SECRET=...
python -m proxmox_mcp.server_http
```

### Container (Produktionsmuster)
```bash
# Secrets nach /etc/witt-mcp/proxmox.env, Config nach /etc/witt-mcp/proxmox-config.json legen
cd /home/witt/proxmox-mcp
sudo docker compose up -d --build
```
systemd-Unit: `deploy/proxmox-mcp.service` (analog proalpha).

### Health-Check
```bash
# HTTP: ohne Header 401, mit Header 406 (= erreichbar; MCP verlangt Handshake), /health offen
curl -s -o /dev/null -w "ohne:%{http_code}\n" http://127.0.0.1:8001/mcp
curl -s http://127.0.0.1:8001/health   # {"status":"ok","proxmox":"ok",...}
```

## 5. Tests
```bash
PYTHONPATH=src python -m pytest tests/test_witt_http.py -q
```
Sichert Werkzeug-Registrierung, VM-Exec-Schalter, `/health` und die Header-Middleware ab
(ohne echten Proxmox-Cluster).

> **Offen:** Die Upstream-Tests `tests/test_server.py` und `tests/test_vm_console.py` sind
> bereits gegen eine ältere Code-Version geschrieben und unabhängig von diesen Änderungen
> defekt (Import nicht mehr existierender Module). In einem Folgeschritt modernisieren oder entfernen.
