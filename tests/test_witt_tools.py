"""WITT-Tests fuer die Tool-Ebene (lesende Werkzeuge) mit gemocktem Proxmox.

Diese Tests ersetzen die veralteten Upstream-Tests (test_server.py/test_vm_console.py)
und pruefen sowohl die Werkzeug-Logik als auch die deutschsprachige Ausgabe - ohne
echten Proxmox-Cluster.

Der Fake bildet die verketteten proxmoxer-Zugriffe nach, z. B.:
    proxmox.nodes.get()
    proxmox.nodes("pve1").status.get()
    proxmox.nodes("pve1").qemu.get()
    proxmox.nodes("pve1").qemu(100).config.get()
    proxmox.nodes("pve1").lxc.get()
    proxmox.cluster.status.get()
"""
from proxmox_mcp.tools.node import NodeTools
from proxmox_mcp.tools.vm import VMTools
from proxmox_mcp.tools.storage import StorageTools
from proxmox_mcp.tools.cluster import ClusterTools
from proxmox_mcp.tools.container import ContainerTools


class _Endpoint:
    """Ein aufrufbarer Endpunkt mit .get() und beliebigen Unterattributen.

    - get_value: was .get() zurueckgibt
    - children: benannte Unterendpunkte (z. B. 'status', 'config', 'qemu', 'lxc')
    - call_result: was der Aufruf mit einem Argument liefert (z. B. qemu(100))
    """
    def __init__(self, get_value=None, children=None, call_result=None):
        self._get_value = get_value
        self._children = children or {}
        self._call_result = call_result

    def get(self):
        return self._get_value

    def __getattr__(self, name):
        if name in self._children:
            return self._children[name]
        raise AttributeError(name)

    def __call__(self, *args, **kwargs):
        # Aufruf mit Argument (z. B. nodes("pve1"), qemu(100)) -> vorbereitetes Ergebnis
        if callable(self._call_result):
            return self._call_result(*args, **kwargs)
        return self._call_result


def _text(content_list):
    """Extrahiert den Text aus der Werkzeug-Rueckgabe (Liste von TextContent)."""
    return "\n".join(c.text for c in content_list)


# --- Fake-Cluster: 1 Node 'pve1' mit 1 VM und 1 Container ---

def _node_ctx():
    status = _Endpoint(get_value={
        "uptime": 3600, "cpuinfo": {"cpus": 8},
        "memory": {"used": 4 * 1024**3, "total": 16 * 1024**3},
    })
    qemu_vm = _Endpoint(call_result=lambda vmid: _Endpoint(children={
        "config": _Endpoint(get_value={"cores": 2})
    }))
    qemu_vm._get_value = [{"vmid": 100, "name": "web01", "status": "running",
                           "mem": 2 * 1024**3, "maxmem": 4 * 1024**3}]
    lxc = _Endpoint(call_result=lambda vmid: _Endpoint(children={
        "config": _Endpoint(get_value={"cores": 1})
    }))
    lxc._get_value = [{"vmid": 200, "name": "nginx", "status": "running",
                       "mem": 512 * 1024**2, "maxmem": 1024 * 1024**2}]
    return _Endpoint(children={"status": status, "qemu": qemu_vm, "lxc": lxc})


class FakeProxmox:
    def __init__(self):
        self.nodes = _Endpoint(
            get_value=[{"node": "pve1", "status": "online", "maxmem": 16 * 1024**3, "mem": 4 * 1024**3}],
            call_result=lambda name: _node_ctx(),
        )
        self.storage = _Endpoint(get_value=[{"storage": "local-lvm", "type": "lvm",
                                             "content": ["images"], "enabled": True, "node": "pve1"}])
        # storage-Statusdetails werden ueber nodes(node).storage(name).status.get() geholt;
        # der Fake-Node kennt kein 'storage'-Child -> Tool nutzt seinen Fallback (used/total=0).
        self.cluster = _Endpoint(children={
            "status": _Endpoint(get_value=[
                {"type": "cluster", "name": "witt", "quorate": 1},
                {"type": "node", "name": "pve1"},
            ])
        })


def test_get_nodes_deutsch():
    out = _text(NodeTools(FakeProxmox()).get_nodes())
    assert "Proxmox-Nodes" in out
    assert "pve1" in out
    assert "CPU-Kerne:" in out and "Arbeitsspeicher:" in out


def test_get_vms_deutsch():
    out = _text(VMTools(FakeProxmox()).get_vms())
    assert "Virtuelle Maschinen" in out
    assert "web01" in out and "(ID: 100)" in out


def test_get_containers_deutsch():
    out = _text(ContainerTools(FakeProxmox()).get_containers())
    assert "Container" in out
    assert "nginx" in out and "(ID: 200)" in out


def test_get_storage_deutsch():
    out = _text(StorageTools(FakeProxmox()).get_storage())
    assert "Speicher-Pools" in out
    assert "local-lvm" in out and "Typ:" in out


def test_get_cluster_status_deutsch():
    out = _text(ClusterTools(FakeProxmox()).get_cluster_status())
    assert "Proxmox-Cluster" in out
    assert "witt" in out and "Quorum:" in out
