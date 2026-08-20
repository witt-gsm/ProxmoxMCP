"""
Main server implementation for Proxmox MCP.

This module implements the core MCP server for Proxmox integration, providing:
- Configuration loading and validation
- Logging setup
- Proxmox API connection management
- MCP tool registration and routing
- Signal handling for graceful shutdown

WITT-Anpassungen (2026-08, vgl. proalpha-mcp / witt-gsm):
- Migration von `mcp.server.fastmcp` auf das eigenstaendige Paket `fastmcp`
  (dasselbe Framework wie der Schwester-Server proalpha-mcp; das alte Modul
  existiert im offiziellen SDK 2.x nicht mehr).
- Audit-Protokoll + strukturiertes JSON-Log je Werkzeugaufruf (core.audit.observed).
- Read-only-Annotationen an allen lesenden Werkzeugen.
- Diagnose-Werkzeug proxmox_health_check und ungeschuetzte HTTP-Route /health.
- Das potenziell VERAENDERNDE Werkzeug execute_vm_command wird NUR registriert,
  wenn PROXMOX_ENABLE_VM_EXEC=true gesetzt ist (Standard: aus -> reiner Lesebetrieb).
"""
import logging
import os
import sys
import signal
from typing import Optional, Annotated

from fastmcp import FastMCP
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config.loader import load_config
from .core.logging import setup_logging
from .core.proxmox import ProxmoxManager
from .core.audit import observed, read_only_hints, write_hints
from .tools.node import NodeTools
from .tools.vm import VMTools
from .tools.storage import StorageTools
from .tools.cluster import ClusterTools
from .tools.container import ContainerTools
from .tools.definitions import (
    GET_NODES_DESC,
    GET_NODE_STATUS_DESC,
    GET_VMS_DESC,
    EXECUTE_VM_COMMAND_DESC,
    GET_STORAGE_DESC,
    GET_CLUSTER_STATUS_DESC,
    GET_CONTAINERS_DESC,
)

# Version fuer den /health-Endpoint (beim Container-Build gesetzt, sonst "unbekannt").
APP_VERSION = (os.getenv("APP_VERSION") or os.getenv("GIT_SHA") or "unbekannt").strip()

# Schalter fuer das potenziell veraendernde Werkzeug execute_vm_command.
# Standard: AUS. Damit ist der Server im Auslieferungszustand rein lesend - passend zur
# WITT-Governance (Datenminimierung, kein unbeabsichtigter Schreib-/Ausfuehrungszugriff).
ENABLE_VM_EXEC = os.getenv("PROXMOX_ENABLE_VM_EXEC", "false").strip().lower() == "true"


class ProxmoxMCPServer:
    """Main server class for Proxmox MCP."""

    def __init__(self, config_path: Optional[str] = None):
        """Initialize the server.

        Args:
            config_path: Path to configuration file
        """
        self.config = load_config(config_path)
        self.logger = setup_logging(self.config.logging)

        # Initialize core components
        self.proxmox_manager = ProxmoxManager(self.config.proxmox, self.config.auth)
        self.proxmox = self.proxmox_manager.get_api()

        # Initialize tools
        self.node_tools = NodeTools(self.proxmox)
        self.vm_tools = VMTools(self.proxmox)
        self.storage_tools = StorageTools(self.proxmox)
        self.cluster_tools = ClusterTools(self.proxmox)
        self.container_tools = ContainerTools(self.proxmox)

        # Initialize MCP server
        self.mcp = FastMCP("ProxmoxMCP")
        self._setup_tools()
        self._setup_health_route()

    def _setup_tools(self) -> None:
        """Register MCP tools with the server.

        Jedes Werkzeug erhaelt:
        - eine fachliche Beschreibung (definitions.py),
        - Annotationen (read-only bzw. write-Hinweis fuer den Client),
        - den @observed-Decorator (Audit-Zeile + JSON-Log je Aufruf).

        Reihenfolge der Decorator: @mcp.tool aussen, @observed innen - damit FastMCP
        die Original-Signatur des Werkzeugs sieht (observed nutzt functools.wraps).
        """

        # --- Node-Werkzeuge (lesend) ---
        @self.mcp.tool(description=GET_NODES_DESC, annotations=read_only_hints("Nodes auflisten"))
        @observed("get_nodes")
        def get_nodes():
            return self.node_tools.get_nodes()

        @self.mcp.tool(description=GET_NODE_STATUS_DESC,
                       annotations=read_only_hints("Node-Status abfragen"))
        @observed("get_node_status")
        def get_node_status(
            node: Annotated[str, Field(description="Name/ID of node to query (e.g. 'pve1', 'proxmox-node2')")]
        ):
            return self.node_tools.get_node_status(node)

        # --- VM-Werkzeuge (lesend) ---
        @self.mcp.tool(description=GET_VMS_DESC, annotations=read_only_hints("VMs auflisten"))
        @observed("get_vms")
        def get_vms():
            return self.vm_tools.get_vms()

        # --- Container-Werkzeuge (lesend) ---
        @self.mcp.tool(description=GET_CONTAINERS_DESC, annotations=read_only_hints("Container auflisten"))
        @observed("get_containers")
        def get_containers():
            return self.container_tools.get_containers()

        # --- Storage-Werkzeuge (lesend) ---
        @self.mcp.tool(description=GET_STORAGE_DESC, annotations=read_only_hints("Storage auflisten"))
        @observed("get_storage")
        def get_storage():
            return self.storage_tools.get_storage()

        # --- Cluster-Werkzeuge (lesend) ---
        @self.mcp.tool(description=GET_CLUSTER_STATUS_DESC,
                       annotations=read_only_hints("Cluster-Status abfragen"))
        @observed("get_cluster_status")
        def get_cluster_status():
            return self.cluster_tools.get_cluster_status()

        # --- Diagnose-Werkzeug (lesend) ---
        @self.mcp.tool(name="proxmox_health_check",
                       description="Prueft die Verbindung zum Proxmox-Cluster und meldet den "
                                   "Betriebszustand (Version). Liest keine Geschaeftsdaten.",
                       annotations=read_only_hints("Verbindung pruefen"))
        @observed("proxmox_health_check")
        def proxmox_health_check():
            try:
                version = self.proxmox.version.get()
                return {"status": "OK", "proxmox_version": version.get("version"),
                        "release": version.get("release"), "vm_exec_enabled": ENABLE_VM_EXEC}
            except Exception as ex:  # noqa: BLE001 - einheitliche Fehlerkonvention
                self.logger.error(f"Health-Check fehlgeschlagen: {ex}")
                return {"status": "ERROR", "error_type": type(ex).__name__,
                        "message": "Proxmox nicht erreichbar. Details im Serverprotokoll."}

        # --- VM-Befehlsausfuehrung (VERAENDERND) - nur wenn ausdruecklich freigeschaltet ---
        # execute_vm_command fuehrt beliebige Shell-Befehle in einer VM aus (QEMU Guest Agent).
        # Das widerspricht dem lesenden Standardbetrieb und wird daher NUR registriert, wenn
        # PROXMOX_ENABLE_VM_EXEC=true gesetzt ist. So kann ein KI-Agent im Normalfall keine
        # Befehle in VMs ausloesen.
        if ENABLE_VM_EXEC:
            self.logger.warning(
                "execute_vm_command ist AKTIV (PROXMOX_ENABLE_VM_EXEC=true) - der Server "
                "kann Shell-Befehle in VMs ausfuehren. Nur in kontrollierten Umgebungen nutzen.")

            @self.mcp.tool(description=EXECUTE_VM_COMMAND_DESC,
                           annotations=write_hints("VM-Befehl ausfuehren"))
            @observed("execute_vm_command")
            async def execute_vm_command(
                node: Annotated[str, Field(description="Host node name (e.g. 'pve1', 'proxmox-node2')")],
                vmid: Annotated[str, Field(description="VM ID number (e.g. '100', '101')")],
                command: Annotated[str, Field(description="Shell command to run (e.g. 'uname -a', 'systemctl status nginx')")]
            ):
                return await self.vm_tools.execute_command(node, vmid, command)
        else:
            self.logger.info(
                "execute_vm_command ist DEAKTIVIERT (Standard). Zum Aktivieren "
                "PROXMOX_ENABLE_VM_EXEC=true setzen. Server laeuft rein lesend.")

    def _setup_health_route(self) -> None:
        """Registriert die HTTP-Route /health (fuer Betrieb und Docker-HEALTHCHECK).

        Diese Route ist bewusst NICHT durch den Shared-Secret-Header geschuetzt (siehe
        server_http.py), damit Docker/Ops den Zustand ohne Geheimnis pruefen koennen.
        Sie gibt NUR Betriebszustandsdaten zurueck - keine Geschaeftsdaten.
        """

        @self.mcp.custom_route("/health", methods=["GET"])
        async def health_endpoint(request: Request) -> JSONResponse:
            ok = True
            try:
                # proxmoxer ist blockierend -> im Threadpool ausfuehren, damit der
                # Event-Loop nicht blockiert.
                await run_in_threadpool(self.proxmox.version.get)
            except Exception as ex:  # noqa: BLE001
                ok = False
                self.logger.warning("Health-Check: Proxmox nicht erreichbar (%s: %s)",
                                    type(ex).__name__, ex)
            payload = {"status": "ok" if ok else "down",
                       "proxmox": "ok" if ok else "down",
                       "version": APP_VERSION}
            return JSONResponse(payload, status_code=200 if ok else 503)

    def start(self) -> None:
        """Start the MCP server im stdio-Modus (lokaler Betrieb, z. B. Cline/Claude Desktop).

        Fuer den Serverbetrieb (HTTP-Transport + Shared-Secret-Header) wird stattdessen
        server_http.py verwendet (Container-Entrypoint).
        """
        def signal_handler(signum, frame):
            self.logger.info("Received signal to shutdown...")
            sys.exit(0)

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        try:
            self.logger.info("Starting MCP server (stdio)...")
            self.mcp.run(transport="stdio")
        except Exception as e:
            self.logger.error(f"Server error: {e}")
            sys.exit(1)


if __name__ == "__main__":
    config_path = os.getenv("PROXMOX_MCP_CONFIG")
    if not config_path:
        print("PROXMOX_MCP_CONFIG environment variable must be set")
        sys.exit(1)

    try:
        server = ProxmoxMCPServer(config_path)
        server.start()
    except KeyboardInterrupt:
        print("\nShutting down gracefully...")
        sys.exit(0)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
