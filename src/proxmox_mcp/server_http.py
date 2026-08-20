"""HTTP-Transport und Start des Proxmox-MCP-Servers (Container-Entrypoint).

Startbefehl (Container/CMD, Host):  python -m proxmox_mcp.server_http

Enthaelt die Shared-Secret-Middleware (Header-Pruefung, x-mcp-key) und den Uvicorn-Start.
Uebertraegt das bewaehrte Betriebsmuster des Schwester-Servers proalpha-mcp:
  - Zugriffskontrolle ueber einen geteilten Geheimnis-Header (nicht ueber die Bindung).
  - Die Route /health bleibt bewusst ohne Header erreichbar (Docker-HEALTHCHECK/Ops).
  - Der MCP-Endpunktpfad ist /mcp (Connector-URL).

Wichtig: Im Gegensatz zu proalpha (modulweite mcp-Instanz) baut der Proxmox-Server eine
Instanz ProxmoxMCPServer, die beim Start die Verbindung zum Proxmox-Cluster herstellt
(fail-fast). Fehlt die Konfiguration oder ist Proxmox nicht erreichbar, startet der
Dienst nicht.
"""
import os
import sys

from .server import ProxmoxMCPServer


def _build_server() -> ProxmoxMCPServer:
    """Baut die Server-Instanz aus der per Umgebung angegebenen Konfiguration."""
    config_path = os.getenv("PROXMOX_MCP_CONFIG")
    if not config_path:
        print("PROXMOX_MCP_CONFIG environment variable must be set")
        sys.exit(1)
    return ProxmoxMCPServer(config_path)


def _wrap_with_shared_secret(app, secret: str, header: str):
    """Legt eine ASGI-Middleware um die HTTP-App, die den Geheimnis-Header prueft.

    Fehlt der Header oder stimmt er nicht -> 401, ohne den MCP-Endpunkt zu erreichen.
    Ausnahme: /health ist bewusst ungeschuetzt (Docker-HEALTHCHECK/Ops).
    """
    header_bytes = header.lower().encode()
    secret_bytes = secret.encode()

    class SharedSecretMiddleware:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and scope.get("path") != "/health":
                if dict(scope.get("headers") or {}).get(header_bytes) != secret_bytes:
                    await send({"type": "http.response.start", "status": 401,
                                "headers": [(b"content-type", b"application/json")]})
                    await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                    return
            await self.inner(scope, receive, send)

    return SharedSecretMiddleware(app)


def main() -> None:
    server = _build_server()

    # Registrierte Werkzeuge zur Kontrolle ausgeben.
    import asyncio
    print("Registrierte MCP-Werkzeuge:")
    for tool in asyncio.run(server.mcp.list_tools()):
        print(f"- {getattr(tool, 'name', tool)}")

    host = os.getenv("MCP_HTTP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_HTTP_PORT", "8001"))
    secret = os.getenv("MCP_SHARED_SECRET", "").strip()
    header = (os.getenv("MCP_SHARED_SECRET_HEADER", "x-mcp-key").strip() or "x-mcp-key")

    if secret:
        # Zugangskontrolle aktiv: Shared-Secret-Header wird erzwungen.
        import uvicorn
        print(f"Shared-Secret-Header aktiv (Header: {header}).")
        app = server.mcp.http_app()
        uvicorn.run(_wrap_with_shared_secret(app, secret, header), host=host, port=port)
    else:
        # Kein Geheimnis gesetzt -> Standardtransport ohne Header-Pruefung (nur lokal!).
        print("WARNUNG: Kein MCP_SHARED_SECRET gesetzt - Standardtransport OHNE Header-Pruefung. "
              "Nur fuer lokale Tests verwenden.")
        server.mcp.run(transport="http", host=host, port=port)


if __name__ == "__main__":
    main()
