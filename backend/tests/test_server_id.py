"""The server id must survive restarts, even without config.yaml (legacy .env/services.yaml mode)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest
import yaml

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.config_manager import ConfigManager  # noqa: E402


@pytest.fixture()
def legacy_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("CONFIG_PATH", str(cfg_dir / "config.yaml"))
    monkeypatch.setenv("STATE_DB_PATH", str(cfg_dir / "state.db"))
    monkeypatch.setenv("ENV_FILE_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("SERVICES_CONFIG_PATH", str(tmp_path / "services.yaml"))
    monkeypatch.delenv("SERVER_ID", raising=False)
    (tmp_path / ".env").write_text("SERVER_NAME=Homelab\n", encoding="utf-8")
    get_settings.cache_clear()
    yield {"cfg_dir": cfg_dir, "tmp_path": tmp_path}
    get_settings.cache_clear()


def _fresh_manager() -> ConfigManager:
    manager = ConfigManager()
    manager.load()
    return manager


def test_synthesized_server_id_is_stable_across_restarts(legacy_env):
    first = _fresh_manager()
    assert first.is_synthesized
    server_id = first.config.server.id
    id_file = legacy_env["cfg_dir"] / "server_id"
    assert id_file.read_text(encoding="utf-8").strip() == server_id
    assert oct(id_file.stat().st_mode & 0o777) == "0o600"

    second = _fresh_manager()
    assert second.config.server.id == server_id


def test_server_id_env_variable_wins(legacy_env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SERVER_ID", "homelab-fixed-id")
    assert _fresh_manager().config.server.id == "homelab-fixed-id"
    assert not (legacy_env["cfg_dir"] / "server_id").exists()


def test_config_yaml_without_id_reuses_persisted_id(legacy_env):
    synthesized_id = _fresh_manager().config.server.id
    (legacy_env["cfg_dir"] / "config.yaml").write_text(
        yaml.safe_dump({"version": 1, "server": {"name": "Homelab"}}), encoding="utf-8"
    )
    manager = _fresh_manager()
    assert not manager.is_synthesized
    assert manager.config.server.id == synthesized_id
    assert _fresh_manager().config.server.id == synthesized_id


def test_config_yaml_explicit_id_is_kept(legacy_env):
    (legacy_env["cfg_dir"] / "config.yaml").write_text(
        yaml.safe_dump({"version": 1, "server": {"id": "explicit-1234", "name": "Homelab"}}), encoding="utf-8"
    )
    assert _fresh_manager().config.server.id == "explicit-1234"
