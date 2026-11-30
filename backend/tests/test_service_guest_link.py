"""Tests for linking custom and categorized services to the Proxmox guest hosting them."""

from __future__ import annotations

from pathlib import Path
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
import yaml

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.config_manager import get_config_manager, hash_token, reset_config_manager  # noqa: E402
from app.middleware.tailscale_auth import TailscaleSSOMiddleware  # noqa: E402
from app.routers import custom_services as custom_router  # noqa: E402
from app.routers import services as services_router  # noqa: E402

ADMIN = "pve_admin_link_token"
HEADERS = {"Authorization": f"Bearer {ADMIN}"}


@pytest.fixture()
def link_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = cfg_dir / "config.yaml"
    monkeypatch.setenv("CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("STATE_DB_PATH", str(cfg_dir / "state.db"))
    monkeypatch.setenv("ENV_FILE_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("SERVICES_CONFIG_PATH", str(tmp_path / "services.yaml"))
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "server": {"name": "Link", "mdns_enabled": False},
                "security": {
                    "tailscale_sso_enabled": False,
                    "dev_auth_bypass": False,
                    "session_secret": "test-session-secret-0123456789abcd",
                    "api_tokens": [{"id": "a", "name": "Admin", "token_hash": hash_token(ADMIN), "role": "admin"}],
                },
                "categories": [
                    {
                        "name": "Médias",
                        "services": [{"id": "jellyfin", "name": "Jellyfin", "url": "", "icon": "jellyfin"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    reset_config_manager()
    get_settings.cache_clear()
    get_config_manager()

    app = FastAPI()
    app.add_middleware(TailscaleSSOMiddleware)
    app.include_router(custom_router.router)
    app.include_router(services_router.router)
    app.state.media_http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    app.state.state_store = None
    yield {"client": TestClient(app), "config_path": cfg_path}
    reset_config_manager()
    get_settings.cache_clear()


def test_custom_service_can_be_linked_and_unlinked(link_env):
    client = link_env["client"]
    created = client.post(
        "/api/custom-services",
        headers=HEADERS,
        json={
            "name": "Immich",
            "protocol": "http_rest",
            "url": "http://192.168.1.50:2283",
            "health_url": "http://192.168.1.50:2283/api/server/ping",
            "guest_vmid": 120,
            "guest_type": "qemu",
            "guest_node": "pve",
        },
    )
    assert created.status_code in (200, 201), created.text
    svc = created.json().get("service", created.json())
    assert (svc["guest_vmid"], svc["guest_type"], svc["guest_node"]) == (120, "qemu", "pve")

    saved = yaml.safe_load(link_env["config_path"].read_text(encoding="utf-8"))
    entry = next(s for s in saved["custom_services"] if s["name"] == "Immich")
    assert entry["guest_vmid"] == 120

    listed = client.get("/api/custom-services", headers=HEADERS).json()["services"]
    assert next(s for s in listed if s["name"] == "Immich")["guest_type"] == "qemu"

    unlinked = client.put(f"/api/custom-services/{svc['id']}", headers=HEADERS, json={"guest_vmid": None})
    assert unlinked.status_code == 200, unlinked.text
    after = unlinked.json().get("service", unlinked.json())
    assert after["guest_vmid"] is None and after["guest_type"] is None and after["guest_node"] == ""


def test_link_defaults_to_lxc_and_rejects_bad_type(link_env):
    client = link_env["client"]
    ok = client.post("/api/custom-services", headers=HEADERS, json={"name": "Pi-hole", "guest_vmid": 105})
    assert ok.status_code in (200, 201), ok.text
    assert ok.json().get("service", ok.json())["guest_type"] == "lxc"
    bad = client.post(
        "/api/custom-services", headers=HEADERS, json={"name": "X", "guest_vmid": 5, "guest_type": "docker"}
    )
    assert bad.status_code == 422


def test_category_service_link_and_unlink(link_env):
    client = link_env["client"]
    linked = client.put(
        "/api/services/items/jellyfin",
        headers=HEADERS,
        json={"guest_vmid": 102, "guest_type": "lxc", "guest_node": "pve"},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["service"]["guest_vmid"] == 102

    unlinked = client.put("/api/services/items/jellyfin", headers=HEADERS, json={"guest_vmid": None})
    assert unlinked.status_code == 200, unlinked.text
    assert "guest_vmid" not in unlinked.json()["service"] or unlinked.json()["service"]["guest_vmid"] is None
    assert unlinked.json()["service"]["name"] == "Jellyfin"


def test_zero_vmid_unlinks_for_apple_clients(link_env):
    client = link_env["client"]
    created = client.post("/api/custom-services", headers=HEADERS, json={"name": "Grafana", "guest_vmid": 130})
    svc = created.json().get("service", created.json())
    resp = client.put(f"/api/custom-services/{svc['id']}", headers=HEADERS, json={"guest_vmid": 0, "name": "Grafana"})
    assert resp.status_code == 200, resp.text
    assert resp.json().get("service", resp.json())["guest_vmid"] is None
    cat = client.put("/api/services/items/jellyfin", headers=HEADERS, json={"guest_vmid": 0})
    assert cat.status_code == 200, cat.text
