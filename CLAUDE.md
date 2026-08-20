# CLAUDE.md — WITT Proxmox-MCP-Server

> **Stand:** 2026-08 · **Maintainer:** Guido Schmitz (Expert IT Project & Governance Management)
> **Gilt für:** Repository `witt-gsm/ProxmoxMCP` (Fork von `canvrno/ProxmoxMCP`).
> Betriebs- und Sicherheitsmuster analog zum Schwester-Server **proalpha-mcp**
> (`witt-gsm/proalpha-mcp`). Details zu den WITT-Ergänzungen: siehe `WITT.md`.

## 1. Überblick

| Eigenschaft | Wert |
|---|---|
| Repository | `witt-gsm/ProxmoxMCP` (Fork; Upstream `canvrno/ProxmoxMCP`, MIT) |
| Zweck | MCP-Server zur Anbindung von Proxmox-VE-Daten an Claude.ai und Microsoft Copilot Studio |
| Host (geplant) | Linux-Server `vsa-p` (Docker-Container), wie proalpha-mcp |
| Container-Name | `witt-proxmox-mcp` |
| Image | `witt-mcp/proxmox:local` |
| Repo-Verzeichnis auf Host | `/home/witt/proxmox-mcp` |
| Sprache / Framework | Python, **fastmcp** (eigenständiges Paket), Uvicorn |
| Transport | Streamable HTTP auf Port 8001 (Entrypoint `proxmox_mcp.server_http`) |
| Datenquelle | Proxmox VE über HTTPS-API (proxmoxer), **nur lesend** im Standard |

Zugangsdaten (Host-IP, Proxmox-Host, API-Token) liegen außerhalb des Repositories in
`/etc/witt-mcp/` und sind nicht Teil des Codes.

## 2. Projektstruktur (WITT-relevant)

```
/home/witt/proxmox-mcp/
├── CLAUDE.md                       # Diese Datei
├── WITT.md                         # WITT-Betriebsdoku (Änderungen ggü. Upstream)
├── README.md                       # Original-Upstream-Doku (Cline/uv)
├── Dockerfile · docker-compose.yml # Container-Betrieb (WITT)
├── deploy/proxmox-mcp.service      # systemd-Unit (WITT)
├── requirements.txt                # Laufzeit-Abhängigkeiten
├── proxmox-config/
│   ├── config.example.json         # geheimnisfreie Konfig-Vorlage
│   └── proxmox.env.example         # Secrets-Vorlage (.env)
├── src/proxmox_mcp/
│   ├── server.py                   # Server-Klasse, Tool-Registrierung, /health
│   ├── server_http.py              # HTTP-Entrypoint + Shared-Secret-Middleware (WITT)
│   ├── core/
│   │   ├── proxmox.py              # Proxmox-API-Verbindung (proxmoxer)
│   │   └── audit.py                # Audit + strukturiertes Log + Annotationen (WITT)
│   ├── config/                     # loader.py (Env-Override für Secret), models.py
│   ├── tools/                      # node, vm, container, storage, cluster, console
│   └── formatting/                 # Ausgabe-Templates (deutschsprachig)
└── tests/                          # test_witt_http.py, test_witt_tools.py
```

## 3. Architektur

```text
Claude.ai / Copilot Studio (M365)
        |  HTTPS
Azure App Service (Relay)
        |  Azure Relay (443, ausgehend vom internen Netz)
Hybrid Connection Manager (auf vsa-p)
        |  HTTP (intern, kein TLS)
Docker-Container witt-proxmox-mcp (0.0.0.0:8001/mcp)
        |  HTTPS (proxmoxer, nur lesend)
Proxmox VE (remote)
```

### Verbindliche Sicherheitsvorgaben (identisch zu proalpha-mcp)
- **Keine eingehenden Verbindungen** aus dem Internet/Cloud ins interne Netz. Zulässig sind
  nur aus dem internen Netz initiierte ausgehende Verbindungen/Tunnel (Hybrid Connection Manager).
- **Zugriffskontrolle über den Shared-Secret-Header `x-mcp-key`**, nicht über die Bindung.
  Ohne gültigen Header → HTTP 401. `/health` ist bewusst ungeschützt (Docker/Ops).
- **Lesebetrieb als Standard.** Das potenziell verändernde Werkzeug `execute_vm_command`
  (Shell-Befehle in VMs via QEMU-Gastagent) wird **nur** bei `PROXMOX_ENABLE_VM_EXEC=true`
  registriert. Empfehlung: Proxmox-API-Token mit Rolle **PVEAuditor** (nur lesend).
- **Secrets nie im Code/Repo.** Token-Wert und Header-Secret kommen per Umgebungsvariable
  aus `/etc/witt-mcp/proxmox.env`; die `config.json` bleibt geheimnisfrei.
- **Audit/Log** enthalten nur Metadaten (Werkzeug, Identität, maskierte Parameter inkl.
  `command`, Laufzeit) — keine Tokens, Kennwörter oder Ergebnisdaten.

### Bewusste Architekturentscheidungen (wie proalpha-mcp)
- `0.0.0.0` statt `127.0.0.1`: Der Hybrid Connection Manager erreicht den Dienst nur über
  eine Nicht-Loopback-Adresse. Schutz über `x-mcp-key`.
- `network_mode: host`: einheitlich zum proalpha-Dienst; direkter Bind auf `127.0.0.1:8001`.
- Kein internes TLS: erlaubt gemäß Richtlinie; Schutz durch Header und Azure Relay.

## 4. Betrieb (Kurzfassung)

Ausführliche Version: `WITT.md`.

```bash
# Container-Betrieb (Produktionsmuster)
cd /home/witt/proxmox-mcp && sudo docker compose up -d --build

# Health-Check (kombiniert: ohne Header 401, mit 406, /health offen)
curl -s -o /dev/null -w "ohne:%{http_code}\n" http://127.0.0.1:8001/mcp
curl -s http://127.0.0.1:8001/health

# Tests
PYTHONPATH=src python -m pytest tests/ -q
```

Nach jeder Änderung an `/etc/witt-mcp/proxmox.env` oder `docker-compose.yml`:
`sudo docker compose up -d --force-recreate` (sonst wird die `env_file` nicht neu geladen).

## 5. Definition of Done für ein neues Werkzeug (verbindlich)
Ein Tool gilt erst als fertig, wenn es:
1. eine **fachlich definierte, parametrisierte** Proxmox-Abfrage nutzt (kein generischer
   Durchgriff),
2. im Standard **nur liest** (verändernde Tools nur hinter einem Env-Schalter),
3. Ergebnisse als für KI-Agenten verarbeitbaren Text/JSON liefert,
4. read-only-Annotationen (`core.audit.read_only_hints`) und den `@observed`-Decorator trägt
   (Audit-Eintrag + strukturiertes Log),
5. nur **notwendige Felder** exponiert (Datenminimierung),
6. eine deutschsprachige Ausgabe hat (Labels/Meldungen Deutsch, Code-Bezeichner Englisch),
7. einen Test mit gemocktem Proxmox besitzt (siehe `tests/test_witt_tools.py`).

## 6. Arbeitsweise für Claude Code
- **Sprache:** Deutsch für Kommentare, Dokumentation, Commit-Messages und **Konsolen-/
  Werkzeugausgaben**. Englisch für Code (Variablen, Funktions-/Tool-Namen). Aus der
  Proxmox-API stammende Statuswerte (z. B. `running`) bleiben unverändert.
- **Verständlichkeit:** Kommentare so, dass ein erfahrener IT-Manager ohne
  Entwicklerhintergrund sie versteht (Guido: liest/passt Skripte an, entwickelt nicht selbst).
- **Pragmatismus:** Einfache, wartbare Lösungen. Kein Overengineering.
- **Sicherheit:** Keine Secrets in Code, Logs oder Commits. Vor Ausgabe von Zugangsdaten warnen.
- **Keine Vermutungen:** Keine erfundenen Proxmox-Endpunkte/Felder. Im Zweifel die
  proxmoxer-/Proxmox-API-Doku prüfen.
- **Test- vs. Produktivsystem:** Ein Wechsel ist eine reine Konfigurationsänderung
  (Proxmox-Host/Token in `config.json`/`.env`); nach dem Wechsel Health-Check und alle
  Werkzeuge erneut validieren.

## 7. Offene Punkte (Stand 2026-08)
- Gegen **echten Proxmox-Cluster** validieren (Token PVEAuditor, Secrets in `.env`).
- `verify_ssl` klären (Beispiel steht auf `false`; selbstsignierte Zertifikate).
- Deployment auf `vsa-p` (docker compose, systemd, Hybrid Connection Manager, Connector).
