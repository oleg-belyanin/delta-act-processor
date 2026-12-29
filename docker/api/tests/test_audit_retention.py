import os
import time

import pytest

from services import audit_service, retention_service


def test_should_audit_rules():
    assert audit_service.should_audit("POST", "/auth/login", 200)
    assert audit_service.should_audit("PUT", "/settings/processing", 200)
    assert audit_service.should_audit("GET", "/acts/5", 200)
    assert audit_service.should_audit("GET", "/analytics/export", 200)
    assert audit_service.should_audit("GET", "/v2/process-act/req-1", 200)
    assert audit_service.should_audit("GET", "/anything", 401)
    assert not audit_service.should_audit("GET", "/health", 200)
    assert not audit_service.should_audit("GET", "/settings", 200)
    assert not audit_service.should_audit("GET", "/finetuning/train/status", 200)


def test_build_entry_has_no_body_and_trims_query():
    entry = audit_service.build_entry(
        "GET", "/acts/7", "/acts/{act_id}", {"act_id": "7"}, {"search": "x" * 500}, 200,
        {"username": "ivan", "role": "operator"}, "10.0.0.5")
    assert entry["username"] == "ivan" and entry["action"] == "/acts/{act_id}" and entry["object_id"] == "7"
    assert entry["success"] is True and len(entry["details"]["query"]["search"]) == 200


def test_failed_login_records_attempted_username_and_failure():
    entry = audit_service.build_entry("POST", "/auth/login", "/auth/login", {}, {}, 401, None, "1.2.3.4",
                                      extra_username="admin")
    assert entry["username"] == "admin" and entry["success"] is False and entry["ip"] == "1.2.3.4"


def test_process_act_is_attributed_to_api_key():
    entry = audit_service.build_entry("POST", "/process-act", "/process-act", {}, {}, 200, None, None)
    assert entry["username"] == "api-key"
    entry_v2 = audit_service.build_entry("GET", "/v2/process-act/req-1", "/v2/process-act/{request_id}",
                                         {"request_id": "req-1"}, {}, 200, None, None)
    assert entry_v2["username"] == "api-key" and entry_v2["object_id"] == "req-1"


def test_middleware_records_login_without_password(monkeypatch, tmp_path):
    monkeypatch.setenv("STATIC_DIR", str(tmp_path))
    from fastapi.testclient import TestClient
    import server

    captured = []

    async def fake_write(entry):
        captured.append(entry)

    monkeypatch.setattr(audit_service, "write", fake_write)

    async def no_pool():
        return None

    import router_auth
    monkeypatch.setattr(router_auth, "get_pool", no_pool)
    client = TestClient(server.app)
    resp = client.post("/auth/login", json={"username": "ivan", "password": "SECRET-PASSWORD"})
    assert resp.status_code == 503
    assert captured and captured[0]["username"] == "ivan"
    assert "SECRET-PASSWORD" not in str(captured)


def _touch(path, age_days):
    path.write_bytes(b"x")
    ts = time.time() - age_days * 86400
    os.utime(path, (ts, ts))


def test_purge_photos_respects_zero_and_removes_old(tmp_path):
    _touch(tmp_path / "old.jpg", 100)
    _touch(tmp_path / "new.jpg", 1)
    _touch(tmp_path / "notes.txt", 500)
    assert retention_service.purge_photos(tmp_path, 0) == {"photos": 0, "incoming": 0}
    assert (tmp_path / "old.jpg").exists()
    assert retention_service.purge_photos(tmp_path, 30) == {"photos": 1, "incoming": 0}
    assert not (tmp_path / "old.jpg").exists() and (tmp_path / "new.jpg").exists() and (tmp_path / "notes.txt").exists()


def test_incoming_files_are_removed_after_a_day_even_when_retention_is_off(tmp_path):
    _touch(tmp_path / "_incoming_abc.jpg", 2)
    _touch(tmp_path / "_incoming_fresh.jpg", 0)
    assert retention_service.purge_photos(tmp_path, 0) == {"photos": 0, "incoming": 1}
    assert (tmp_path / "_incoming_fresh.jpg").exists()


def test_retention_settings_default_to_off(monkeypatch):
    for name in (
        "RETENTION_PHOTO_DAYS", "RETENTION_RECORD_DAYS", "RETENTION_V1_RECORD_DAYS",
        "RETENTION_V2_RECORD_DAYS", "RETENTION_V2_REVISION_DAYS", "RETENTION_WEBHOOK_DAYS",
        "RETENTION_AUDIT_DAYS",
    ):
        monkeypatch.delenv(name, raising=False)
    assert retention_service.get_settings() == {
        "photo_days": 0, "v1_record_days": 0, "v2_record_days": 0,
        "revision_days": 0, "webhook_days": 0, "audit_days": 0,
    }
    monkeypatch.setenv("RETENTION_PHOTO_DAYS", "abc")
    assert retention_service.get_settings()["photo_days"] == 0


def test_legacy_record_retention_applies_only_when_separate_value_is_blank(monkeypatch):
    monkeypatch.setenv("RETENTION_RECORD_DAYS", "9")
    monkeypatch.setenv("RETENTION_V1_RECORD_DAYS", "")
    monkeypatch.setenv("RETENTION_V2_RECORD_DAYS", "4")
    settings = retention_service.get_settings()
    assert settings["v1_record_days"] == 9
    assert settings["v2_record_days"] == 4


def test_run_once_applies_each_independent_retention(monkeypatch, tmp_path):
    import asyncio
    import database

    monkeypatch.setattr(retention_service, "STATIC_DIR", tmp_path)
    values = {
        "RETENTION_V1_RECORD_DAYS": "11", "RETENTION_V2_RECORD_DAYS": "12",
        "RETENTION_V2_REVISION_DAYS": "13", "RETENTION_WEBHOOK_DAYS": "14",
        "RETENTION_AUDIT_DAYS": "15",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    calls = []

    def cleanup(name, result):
        async def run(days):
            calls.append((name, days))
            return result
        return run

    monkeypatch.setattr(database, "anonymize_v1_acts_older_than", cleanup("v1", 1))
    monkeypatch.setattr(database, "anonymize_v2_jobs_older_than", cleanup("v2", 2))
    monkeypatch.setattr(database, "delete_v2_revisions_older_than", cleanup("revisions", 3))
    monkeypatch.setattr(database, "delete_webhook_events_older_than", cleanup("webhooks", 4))
    monkeypatch.setattr(database, "delete_audit_older_than", cleanup("audit", 5))

    async def write(entry):
        calls.append(("audit-write", entry["details"]["removed"]))

    monkeypatch.setattr(audit_service, "write", write)
    result = asyncio.run(retention_service.run_once())
    assert result == {
        "photos": 0, "incoming": 0, "records": 1, "v2_records": 2,
        "revisions": 3, "webhooks": 4, "audit": 5,
    }
    assert calls[:5] == [("v1", 11), ("v2", 12), ("revisions", 13), ("webhooks", 14), ("audit", 15)]
