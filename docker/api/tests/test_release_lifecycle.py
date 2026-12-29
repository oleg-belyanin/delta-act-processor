import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from release_lifecycle import (  # noqa: E402
    assert_rollback_compatible,
    assert_update_compatible,
    check_free_space,
    create_initial_env,
    migration_ids,
    read_env,
    set_env_key,
)


def source_with_migrations(tmp_path, name, migrations):
    source = tmp_path / name
    (source / "docker/api").mkdir(parents=True)
    (source / "docker/api/database.py").write_text(f"MIGRATIONS = {migrations!r}\n", encoding="utf-8")
    return source


def test_update_allows_only_additive_migrations(tmp_path):
    current = source_with_migrations(tmp_path, "current", [("0001", "SQL"), ("0002", "SQL")])
    compatible = source_with_migrations(tmp_path, "next", [("0001", "SQL"), ("0002", "SQL"), ("0003", "SQL")])
    assert assert_update_compatible(current, compatible) == ["0003"]
    assert_rollback_compatible(current, current)
    with pytest.raises(ValueError, match="Схемы БД"):
        assert_rollback_compatible(compatible, current)
    reordered = source_with_migrations(tmp_path, "reordered", [("0002", "SQL"), ("0001", "SQL")])
    with pytest.raises(ValueError, match="Обновление"):
        assert_update_compatible(current, reordered)


def test_migration_ids_do_not_import_application(tmp_path):
    source = source_with_migrations(tmp_path, "source", [("0001_test", "SELECT 1")])
    assert migration_ids(source) == ["0001_test"]


def test_env_version_change_preserves_secrets_and_settings(tmp_path):
    path = tmp_path / ".env"
    original = (
        "POSTGRES_PASSWORD=synthetic-db\nAPI_KEY=synthetic-api\nJWT_SECRET_KEY=synthetic-jwt\n"
        "ADMIN_PASSWORD=synthetic-admin\nLLM_GATEWAY_API_KEY=synthetic-llm\n"
        "STROYBAT_WEBHOOK_SECRET=synthetic-hook\nHTTPS_PORT=18443\nVERSION=v2026.12.18.2\n"
    )
    path.write_text(original, encoding="utf-8")
    set_env_key(path, "VERSION", "v2026.12.19.1")
    values = read_env(path)
    assert values["VERSION"] == "v2026.12.19.1"
    assert values["HTTPS_PORT"] == "18443"
    for key in ("POSTGRES_PASSWORD", "API_KEY", "JWT_SECRET_KEY", "ADMIN_PASSWORD", "LLM_GATEWAY_API_KEY", "STROYBAT_WEBHOOK_SECRET"):
        assert values[key] == read_env_values(original)[key]
    assert path.stat().st_mode & 0o777 == 0o600


def read_env_values(content):
    return dict(line.split("=", 1) for line in content.splitlines() if line and not line.startswith("#"))


def test_free_space_preflight(tmp_path):
    bundle = tmp_path / "release.tar.gz"
    bundle.write_bytes(b"synthetic")
    with patch("release_lifecycle.shutil.disk_usage") as usage:
        usage.return_value = SimpleNamespace(free=3 * 1024**3)
        check_free_space(tmp_path, bundle)
    with patch("release_lifecycle.shutil.disk_usage") as usage:
        usage.return_value = SimpleNamespace(free=1024)
        with pytest.raises(ValueError, match="Недостаточно места"):
            check_free_space(tmp_path, bundle)


def test_lifecycle_never_offers_volume_removal():
    content = (Path(__file__).resolve().parents[3] / "scripts/release_lifecycle.py").read_text(encoding="utf-8")
    assert '"down"' not in content
    assert '"-v"' not in content
    assert "down -v" not in content


def test_initial_env_uncomments_or_appends_all_managed_keys(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / ".env.example").write_text(
        "POSTGRES_PASSWORD=change-me\nJWT_SECRET_KEY=change-me\nAPI_KEY=change-me\n"
        "ADMIN_PASSWORD=\nLLM_GATEWAY_API_KEY=\n# STROYBAT_WEBHOOK_SECRET=\n"
        "# HTTP_PORT=80\n# HTTPS_PORT=443\n# TLS_SERVER_NAME=acts.example.local\n",
        encoding="utf-8",
    )
    target = tmp_path / "target"
    (target / "shared").mkdir(parents=True)
    monkeypatch.setenv("LLM_GATEWAY_API_KEY", "synthetic-llm")
    monkeypatch.setenv("HTTP_PORT", "18080")
    monkeypatch.setenv("HTTPS_PORT", "18443")
    monkeypatch.setenv("TLS_SERVER_NAME", "localhost")
    create_initial_env(source, target, "v2026.12.19.2")
    values = read_env(target / "shared/.env")
    for key in ("POSTGRES_PASSWORD", "JWT_SECRET_KEY", "API_KEY", "ADMIN_PASSWORD", "STROYBAT_WEBHOOK_SECRET"):
        assert len(values[key]) >= 16
    assert values["LLM_GATEWAY_API_KEY"] == "synthetic-llm"
    assert values["HTTP_PORT"] == "18080"
    assert values["HTTPS_PORT"] == "18443"
    assert values["TLS_SERVER_NAME"] == "localhost"
    assert values["VERSION"] == "v2026.12.19.2"
    assert (target / "shared/.env").stat().st_mode & 0o777 == 0o600
