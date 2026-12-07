import importlib
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def client_factory(monkeypatch, tmp_path):
    monkeypatch.setenv("REQUIRE_API_KEY", "false")
    import router_stroybat

    mod = importlib.reload(router_stroybat)
    saved = []

    async def fake_save(record):
        saved.append(record)

    monkeypatch.setattr(mod, "save_act", fake_save)
    monkeypatch.setattr(mod, "STATIC_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(mod.router)
    return mod, TestClient(app), saved, monkeypatch


def _post(client):
    return client.post(
        "/process-act",
        data={"request_id": "req-1", "engineer_id": "e1", "act_number": "СЗ-1"},
        files={"image": ("a.jpg", _jpeg(), "image/jpeg")},
    )


def test_model_failure_returns_503_without_internal_details(client_factory):
    mod, client, saved, mp = client_factory

    async def boom(path, act_type=None):
        raise RuntimeError("Нейросеть недоступна (http://vllm:8000). docker compose ps vllm")

    mp.setattr(mod, "recognize", boom)
    mp.setattr(mod, "get_integration", lambda: {"manual_review_enabled": False})

    response = _post(client)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "ERROR"
    assert body["error_code"] == "MODEL_UNAVAILABLE"
    assert "vllm" not in response.text.lower()
    assert response.headers["Retry-After"] == "60"
    # оператору детали остаются
    assert "vllm" in saved[0]["error_detail"]


def test_model_failure_in_manual_review_mode_hides_internals(client_factory):
    mod, client, saved, mp = client_factory

    async def boom(path, act_type=None):
        raise RuntimeError("Нейросеть недоступна (http://vllm:8000)")

    mp.setattr(mod, "recognize", boom)
    mp.setattr(mod, "get_integration", lambda: {"manual_review_enabled": True})

    response = _post(client)

    assert response.status_code == 202
    assert "vllm" not in response.text.lower()


def test_test_mode_response_is_not_saved_to_db(client_factory):
    mod, client, saved, mp = client_factory
    mp.setattr(mod, "APP_ENV", "development")

    response = client.post(
        "/process-act",
        data={"request_id": "req-2", "engineer_id": "e1", "act_number": "СЗ-1"},
        files={"image": ("a.jpg", _jpeg(), "image/jpeg")},
        headers={"X-Test-Mode": "forced_ACCEPTED"},
    )

    assert response.status_code == 200
    assert saved == []


def test_test_mode_forbidden_outside_development_and_leaves_no_file(client_factory, tmp_path):
    mod, client, saved, mp = client_factory
    mp.setattr(mod, "APP_ENV", "production")

    response = client.post(
        "/process-act",
        data={"request_id": "req-3", "engineer_id": "e1", "act_number": "СЗ-1"},
        files={"image": ("a.jpg", _jpeg(), "image/jpeg")},
        headers={"X-Test-Mode": "forced_ACCEPTED"},
    )

    assert response.status_code == 403
    assert list(tmp_path.iterdir()) == []
