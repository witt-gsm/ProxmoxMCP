"""
Container-related tools for Proxmox MCP (LXC).

Dieses Modul stellt ein lesendes Werkzeug bereit, das alle LXC-Container im Cluster
auflistet - analog zu den VM-Werkzeugen, aber ueber den Proxmox-Endpunkt `lxc`.

WITT 2026-08: neu ergaenzt. Der Upstream lieferte zwar eine Beschreibung
(GET_CONTAINERS_DESC), aber kein registriertes Werkzeug.
"""
from typing import List
from mcp.types import TextContent as Content
from .base import ProxmoxTool


class ContainerTools(ProxmoxTool):
    """Tools for managing Proxmox LXC containers.

    Bietet das Auflisten aller Container im Cluster inklusive Status und
    Ressourcen (CPU-Kerne, Arbeitsspeicher). Implementiert - wie die VM-Werkzeuge -
    einen Fallback, falls die detaillierte Konfiguration eines Containers momentan
    nicht abrufbar ist.
    """

    def get_containers(self) -> List[Content]:
        """List all LXC containers across the cluster with detailed status.

        Ermittelt fuer jeden Container:
        - Kennung (ID, Name)
        - Laufzeitstatus (running, stopped)
        - Node-Zuordnung
        - Ressourcen: CPU-Kerne, Arbeitsspeicher (genutzt/gesamt)

        Fallback: Schlaegt die Konfigurationsabfrage eines Containers fehl, werden die
        Basisdaten ohne CPU-Kern-Angabe zurueckgegeben.

        Returns:
            List of Content objects with formatted container information:
            {
                "vmid": "200",
                "name": "nginx",
                "status": "running/stopped",
                "node": "node-name",
                "cpus": core_count,
                "memory": {"used": bytes, "total": bytes}
            }

        Raises:
            RuntimeError: If the cluster-wide container query fails
        """
        try:
            result = []
            for node in self.proxmox.nodes.get():
                node_name = node["node"]
                containers = self.proxmox.nodes(node_name).lxc.get()
                for ct in containers:
                    vmid = ct["vmid"]
                    base = {
                        "vmid": vmid,
                        "name": ct.get("name", "N/A"),
                        "status": ct["status"],
                        "node": node_name,
                        "memory": {
                            "used": ct.get("mem", 0),
                            "total": ct.get("maxmem", 0),
                        },
                    }
                    try:
                        config = self.proxmox.nodes(node_name).lxc(vmid).config.get()
                        base["cpus"] = config.get("cores", "N/A")
                    except Exception:
                        # Fallback: Basisdaten ohne CPU-Kern-Angabe
                        base["cpus"] = "N/A"
                    result.append(base)
            return self._format_response(result, "containers")
        except Exception as e:
            self._handle_error("Container abrufen", e)
