"""
Tool descriptions for Proxmox MCP tools.

Hinweis (WITT): Die Beschreibungen sind auf Deutsch, da sie dem KI-Agenten und den
Nutzern angezeigt werden. Die JSON-Beispiel-Schluessel bleiben englisch, weil sie den
tatsaechlichen Datenfeldern der Proxmox-API entsprechen.
"""

# Node tool descriptions
GET_NODES_DESC = """Listet alle Nodes im Proxmox-Cluster mit Status, CPU, Arbeitsspeicher und Rolle auf.

Beispiel:
{"node": "pve1", "status": "online", "cpu_usage": 0.15, "memory": {"used": "8GB", "total": "32GB"}}"""

GET_NODE_STATUS_DESC = """Liefert detaillierte Statusinformationen zu einem bestimmten Proxmox-Node.

Parameter:
node* - Name/ID des abzufragenden Nodes (z. B. 'pve1')

Beispiel:
{"cpu": {"usage": 0.15}, "memory": {"used": "8GB", "total": "32GB"}}"""

# VM tool descriptions
GET_VMS_DESC = """Listet alle virtuellen Maschinen im Cluster mit Status und Ressourcenauslastung auf.

Beispiel:
{"vmid": "100", "name": "ubuntu", "status": "running", "cpu": 2, "memory": 4096}"""

EXECUTE_VM_COMMAND_DESC = """Fuehrt Befehle in einer VM ueber den QEMU-Gastagenten aus.

Parameter:
node* - Name des Host-Nodes (z. B. 'pve1')
vmid* - VM-ID-Nummer (z. B. '100')
command* - auszufuehrender Shell-Befehl (z. B. 'uname -a')

Beispiel:
{"success": true, "output": "Linux vm1 5.4.0", "exit_code": 0}"""

# Container tool descriptions
GET_CONTAINERS_DESC = """Listet alle LXC-Container im Cluster mit Status und Konfiguration auf.

Beispiel:
{"vmid": "200", "name": "nginx", "status": "running", "template": "ubuntu-20.04"}"""

# Storage tool descriptions
GET_STORAGE_DESC = """Listet die Speicher-Pools im Cluster mit Auslastung und Konfiguration auf.

Beispiel:
{"storage": "local-lvm", "type": "lvm", "used": "500GB", "total": "1TB"}"""

# Cluster tool descriptions
GET_CLUSTER_STATUS_DESC = """Liefert den Gesamtzustand und die Konfiguration des Proxmox-Clusters.

Beispiel:
{"name": "proxmox", "quorum": "ok", "nodes": 3, "ha_status": "active"}"""
