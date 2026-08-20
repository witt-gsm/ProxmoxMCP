"""WITT-Tests: HTTP-Transport, Shared-Secret-Header, /health, VM-Exec-Schalter.

Diese Tests sichern die 2026-08 hinzugefuegten Betriebsmerkmale ab und laufen OHNE
echten Proxmox-Cluster (die Proxmox-API wird gemockt).

Hinweis: Die urspruenglichen Upstream-Tests (tests/test_server.py, tests/test_vm_console.py)
sind bereits gegen eine viel aeltere Code-Version geschrieben (sie importieren das nicht
mehr existierende Modul mcp.server.fastmcp bzw. proxmox_mcp.tools.vm_console) und sind
unabhaengig von dieser Aenderung defekt. Sie sollten in einem Folgeschritt modernisiert
oder entfernt werden.
"""
import asyncio
import json
import tempfile
from unittest import mock

import pytest
from starlette.testclient import TestClient

from proxmox_mcp.server import ProxmoxMCPServer
from proxmox_mcp.server_http import _wrap_with_shared_secret


class _FakeVersion:
    def get(self):
        return {"version": "8.2.2", "release": "8.2"}


class _FakeAPI:
    def __init__(self, *a, **k):
        self.version = _FakeVersion()


def _build_server(env=None):
    """Baut eine Server-Instanz mit gemocktem Proxmox und Minimal-Konfiguration."""
    env = env or {}
    cfg = {
        "proxmox": {"host": "1.2.3.4", "port": 8006, "verify_ssl": False, "service": "PVE"},
        "auth": {"user": "u@pve", "token_name": "t", "token_value": "x"},
        "logging": {"level": "INFO", "file": None},
    }
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(cfg, f)
    f.close()
    with mock.patch("proxmox_mcp.core.proxmox.ProxmoxAPI", _FakeAPI), \
            mock.patch.dict("os.environ", env, clear=False):
        # server neu laden, damit der Modul-Schalter ENABLE_VM_EXEC aus der Env kommt
        import importlib
        import proxmox_mcp.server as srv
        importlib.reload(srv)
        return srv.ProxmoxMCPServer(f.name)


def _tool_names(server):
    return sorted(t.name for t in asyncio.run(server.mcp.list_tools()))


def test_read_tools_registered():
    """Alle lesenden Werkzeuge + Health-Check sind vorhanden."""
    names = _tool_names(_build_server())
    for expected in ("get_nodes", "get_node_status", "get_vms", "get_containers",
                     "get_storage", "get_cluster_status", "proxmox_health_check"):
        assert expected in names


def test_vm_exec_disabled_by_default():
    """execute_vm_command ist im Standard NICHT registriert (reiner Lesebetrieb)."""
    assert "execute_vm_command" not in _tool_names(_build_server())


def test_vm_exec_enabled_by_flag():
    """Mit PROXMOX_ENABLE_VM_EXEC=true wird execute_vm_command registriert."""
    assert "execute_vm_command" in _tool_names(_build_server({"PROXMOX_ENABLE_VM_EXEC": "true"}))


def test_health_open_and_mcp_protected():
    """/health ist ohne Header erreichbar; /mcp verlangt den korrekten Shared-Secret-Header."""
    server = _build_server()
    app = _wrap_with_shared_secret(server.mcp.http_app(), secret="geheim123", header="x-mcp-key")
    with TestClient(app) as c:
        # /health ohne Header -> 200 (Proxmox gemockt "ok")
        r = c.get("/health")
        assert r.status_code == 200 and r.json()["proxmox"] == "ok"
        # /mcp ohne bzw. mit falschem Header -> 401
        assert c.get("/mcp").status_code == 401
        assert c.get("/mcp", headers={"x-mcp-key": "falsch"}).status_code == 401
        # /mcp mit korrektem Header -> durchgelassen (nicht 401)
        assert c.get("/mcp", headers={"x-mcp-key": "geheim123"}).status_code != 401
