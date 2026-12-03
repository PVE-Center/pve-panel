"""Tests for the Proxmox guest sheet, RRD history and snapshot endpoints."""

from __future__ import annotations

from pathlib import Path
import sys
from urllib.parse import parse_qs

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
import yaml

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config_manager import get_config_manager, hash_token, reset_config_manager  # noqa: E402
from app.middleware.tailscale_auth import TailscaleSSOMiddleware  # noqa: E402
from app.routers import proxmox as proxmox_router  # noqa: E402

ADMIN = "pve_admin_guest_token"
OPERATOR = "pve_op_guest_token"
VIEWER = "pve_viewer_guest_token"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def guest_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "config.yaml"
    monkeypatch.setenv("CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("STATE_DB_PATH", str(cfg_dir / "state.db"))
    monkeypatch.setenv("ENV_FILE_PATH", str(tmp_path / ".env"))

    raw_cfg = {
        "version": 1,
        "server": {"name": "Test Guest", "mdns_enabled": False},
        "security": {
            "tailscale_sso_enabled": False,
            "dev_auth_bypass": False,
            "session_secret": "test-session-secret-0123456789abcd",
            "api_tokens": [
                {"id": "t-adm", "name": "Admin", "token_hash": hash_token(ADMIN), "role": "admin"},
                {"id": "t-op", "name": "Operator", "token_hash": hash_token(OPERATOR), "role": "operator"},
                {"id": "t-vw", "name": "Viewer", "token_hash": hash_token(VIEWER), "role": "viewer"},
            ],
        },
        "proxmox": {
            "host": "https://192.168.10.2:8006",
            "token_id": "root@pam!panel",
            "token_secret": "secret-val",
            "default_node": "pve1",
            "panel_self_vmid": 116,
        },
    }
    cfg_path.write_text(yaml.safe_dump(raw_cfg), encoding="utf-8")
    reset_config_manager()
    get_config_manager()

    calls: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        base = "/api2/json/nodes/pve1"
        if path == "/api2/json/nodes":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"node": "pve1", "status": "online", "cpu": 0.2, "maxcpu": 8, "mem": 1, "maxmem": 2, "uptime": 10},
                        {"node": "pve2", "status": "online", "cpu": 0.1, "maxcpu": 8, "mem": 1, "maxmem": 2, "uptime": 10},
                    ]
                },
            )
        if path in (f"{base}/rrddata", "/api2/json/nodes/pve2/rrddata"):
            cpu = 0.2 if "pve1" in path else 0.4
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"time": 1000, "cpu": cpu, "memused": 4, "memtotal": 8, "netin": 100.0, "netout": 10.0},
                        {"time": 1060, "cpu": cpu, "memused": 2, "memtotal": 8, "netin": 50.0, "netout": 5.0},
                        {"time": 1120},
                    ]
                },
            )
        if path == f"{base}/lxc/102/status/current":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "name": "ct-media-server",
                        "status": "running",
                        "cpu": 0.314,
                        "cpus": 8,
                        "mem": 512,
                        "maxmem": 1024,
                        "uptime": 90061,
                        "tags": "media;gpu",
                    }
                },
            )
        if path == f"{base}/lxc/999/status/current":
            return httpx.Response(500, text="Configuration file 'pct/999.conf' does not exist")
        if path == f"{base}/lxc/102/config":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "hostname": "ct-media-server",
                        "cores": 8,
                        "memory": 16384,
                        "swap": 512,
                        "ostype": "debian",
                        "rootfs": "local-lvm:vm-102-disk-0,size=32G",
                        "mp0": "/mnt/pool,mp=/media",
                        "net0": "name=eth0,bridge=vmbr0,hwaddr=AA:BB,ip=dhcp,tag=20,type=veth",
                        "dev0": "/dev/dri/renderD128",
                        "onboot": 1,
                        "startup": "order=3",
                        "protection": 1,
                    }
                },
            )
        if path == f"{base}/lxc/102/interfaces":
            return httpx.Response(
                200,
                json={"data": [{"name": "lo", "inet": "127.0.0.1/8"}, {"name": "eth0", "inet": "192.168.1.102/24"}]},
            )
        if path == f"{base}/lxc/102/rrddata":
            return httpx.Response(
                200,
                json={"data": [{"time": 1000, "cpu": 0.25, "mem": 256, "maxmem": 1024, "diskread": 10.5, "diskwrite": 3.2}]},
            )
        if path == f"{base}/lxc/102/snapshot":
            if request.method == "POST":
                return httpx.Response(200, json={"data": "UPID:pve1:snap"})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"name": "initial", "snaptime": 100, "description": "création"},
                        {"name": "avant-maj", "snaptime": 300, "parent": "initial"},
                        {"name": "current", "running": 1, "parent": "avant-maj"},
                    ]
                },
            )
        if path == f"{base}/lxc/102/snapshot/avant-maj/rollback":
            return httpx.Response(200, json={"data": "UPID:pve1:rollback"})
        if path == f"{base}/tasks":
            return httpx.Response(
                200,
                json={"data": [{"upid": "UPID:1", "type": "vzreboot", "status": "OK", "user": "root@pam", "starttime": 50, "endtime": 58}]},
            )
        if path == f"{base}/storage":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"storage": "local-lvm", "content": "images,rootdir", "active": 1},
                        {"storage": "backup-nas", "content": "backup", "active": 1},
                    ]
                },
            )
        if path == f"{base}/storage/backup-nas/content":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"volid": "backup-nas:backup/old", "vmid": 102, "ctime": 10, "size": 1000},
                        {"volid": "backup-nas:backup/new", "vmid": 102, "ctime": 20, "size": 2000,
                         "verification": {"state": "ok"}},
                        {"volid": "backup-nas:backup/other", "vmid": 103, "ctime": 30, "size": 3000},
                    ]
                },
            )
        return httpx.Response(404, json={"data": None})

    app = FastAPI()
    app.add_middleware(TailscaleSSOMiddleware)
    app.include_router(proxmox_router.router)
    app.state.pve_http = httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    yield {"client": TestClient(app), "calls": calls}
    reset_config_manager()


def test_guest_detail_aggregates_config_snapshots_backups_and_tasks(guest_env):
    resp = guest_env["client"].get("/api/pve/lxc/102/detail?node=pve1", headers=_auth(VIEWER))
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["name"] == "ct-media-server"
    assert data["status"] == "running"
    assert data["cpu_pct"] == 31.4
    assert data["tags"] == ["media", "gpu"]
    assert data["uptime_human"].startswith("1j")

    cfg = data["config"]
    assert cfg["os_label"] == "Debian"
    assert cfg["primary_ip"] == "192.168.1.102/24"
    assert cfg["mounts"] == ["/mnt/pool → /media"]
    assert cfg["networks"][0] == {
        "name": "eth0", "bridge": "vmbr0", "vlan": "20", "ip": "192.168.1.102/24", "firewall": "0",
    }
    summary = {row["label"]: row["value"] for row in cfg["summary"]}
    assert summary["Processeur"] == "8 cœurs"
    assert summary["Mémoire"] == "16 Go · swap 512 Mo"
    assert summary["Disque racine"] == "32 Go · local-lvm"
    assert summary["Démarrage auto"] == "Oui · ordre 3"
    assert summary["Protection"] == "Activée"
    assert summary["Périphériques"] == "1 en passthrough"

    assert [s["name"] for s in data["snapshots"]] == ["avant-maj", "initial"]
    assert [b["volid"] for b in data["backups"]] == ["backup-nas:backup/new", "backup-nas:backup/old"]
    assert data["backups"][0]["verified"] is True
    assert data["tasks"][0]["duration_sec"] == 8
    assert data["rrd"]["points"][0]["cpu_pct"] == 25.0
    assert data["rrd"]["points"][0]["mem_pct"] == 25.0
    assert data["rrd"]["points"][0]["diskread_bps"] == 10.5
    assert data["console_url"].startswith("https://192.168.10.2:8006/?console=lxc&xtermjs=1&vmid=102")


def test_guest_detail_unknown_guest_returns_404(guest_env):
    resp = guest_env["client"].get("/api/pve/lxc/999/detail", headers=_auth(VIEWER))
    assert resp.status_code == 404


def test_guest_detail_rejects_invalid_node(guest_env):
    resp = guest_env["client"].get("/api/pve/lxc/102/detail?node=../etc", headers=_auth(VIEWER))
    assert resp.status_code == 400


def test_cluster_rrd_merges_online_nodes(guest_env):
    resp = guest_env["client"].get("/api/pve/rrd?node=*&timeframe=day", headers=_auth(VIEWER))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["nodes"] == ["pve1", "pve2"]
    first = data["points"][0]
    assert first["t"] == 1000
    assert first["cpu_pct"] == 30.0  # moyenne 20 % / 40 %
    assert first["netin_bps"] == 200.0  # somme 100 + 100
    assert first["mem_pct"] == 50.0
    assert data["points"][2]["cpu_pct"] is None


def test_rrd_rejects_unknown_timeframe(guest_env):
    resp = guest_env["client"].get("/api/pve/rrd?timeframe=decade", headers=_auth(VIEWER))
    assert resp.status_code == 422


def test_create_snapshot_is_not_captured_by_power_action_route(guest_env):
    resp = guest_env["client"].post(
        "/api/pve/lxc/102/snapshots?node=pve1",
        json={"name": "avant-maj", "description": "Avant mise à jour"},
        headers=_auth(OPERATOR),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["snapshot"] == "avant-maj"
    sent = next(c for c in guest_env["calls"] if c.method == "POST" and c.url.path.endswith("/snapshot"))
    form = parse_qs(sent.content.decode())
    assert form["snapname"] == ["avant-maj"]
    assert form["description"] == ["Avant mise à jour"]
    assert "vmstate" not in form


def test_create_snapshot_validates_name(guest_env):
    resp = guest_env["client"].post(
        "/api/pve/lxc/102/snapshots", json={"name": "1-bad name"}, headers=_auth(OPERATOR)
    )
    assert resp.status_code == 400


def test_viewer_cannot_create_or_rollback_snapshots(guest_env):
    client = guest_env["client"]
    assert client.post("/api/pve/lxc/102/snapshots", json={"name": "abc"}, headers=_auth(VIEWER)).status_code == 403
    assert client.post("/api/pve/lxc/102/snapshots/avant-maj/rollback", headers=_auth(VIEWER)).status_code == 403


def test_rollback_snapshot(guest_env):
    resp = guest_env["client"].post(
        "/api/pve/lxc/102/snapshots/avant-maj/rollback?node=pve1", headers=_auth(ADMIN)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["upid"] == "UPID:pve1:rollback"


def test_rollback_of_panel_container_is_blocked(guest_env):
    resp = guest_env["client"].post(
        "/api/pve/lxc/116/snapshots/avant-maj/rollback", headers=_auth(ADMIN)
    )
    assert resp.status_code == 400
    assert "Protection" in resp.json()["detail"]


def test_rrd_series_are_downsampled_for_pve9_minute_resolution():
    from app.services.pve_client import RRD_MAX_POINTS, _downsample_rrd

    points = [
        {"t": 1000 + i * 60, "cpu_pct": float(i % 10), "mem_used_bytes": 100, "mem_total_bytes": 200,
         "mem_pct": 50.0, "netin_bps": None, "netout_bps": 1.0, "diskread_bps": None, "diskwrite_bps": None}
        for i in range(1440)
    ]
    reduced = _downsample_rrd(points)
    assert len(reduced) <= RRD_MAX_POINTS
    assert reduced[-1]["t"] == points[-1]["t"]
    assert reduced[0]["cpu_pct"] == 2.5  # moyenne de 0..5 (seaux de 6 points)
    assert reduced[0]["netin_bps"] is None
    assert reduced[0]["mem_used_bytes"] == 100
    assert _downsample_rrd(points[:10]) == points[:10]
