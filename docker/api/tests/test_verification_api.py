import copy
import importlib
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

REFERENCE = {
    "act_number": "СЗ76-90001", "date": "13.05.2026", "client": "ООО «Клик»", "object_number": "ОБ137-3000",
    "address": "г. Мытищи, д. 11", "executor_name": "Кузнецова Н.П.", "grand_total": 1680,
    "items": [{"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1, "price": 1680, "total": 1680}],
}
ROW = {"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1, "price": 1680, "total": 1680}
RECOGNIZED = {  # обычное чтение (оно же предохранитель)
    "act_number": "СЗ76-90001", "date": "13.05.2026", "client": "ООО «Клик»", "object_number": "ОБ137-3000",
    "address": "г. Мытищи, д. 11", "executor_name": "Кузнецова Н.П.", "grand_total": 1680,
    "completed_works": "Замена батарейки", "items": [ROW], "field_issues": [],
}
HINTED = {**{k: v for k, v in RECOGNIZED.items() if k not in ("items", "completed_works")}, "sheet_rows": [ROW]}


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("REQUIRE_API_KEY", "false")
    import router_stroybat

    mod = importlib.reload(router_stroybat)
    state = {"saved": [], "full_calls": 0, "plain_calls": 0, "hinted": copy.deepcopy(HINTED), "blind": copy.deepcopy(RECOGNIZED),
             "mode": "on"}

    async def fake_save(record):
        state["saved"].append(record)

    async def fake_recognize(path, act_type=None):
        state["plain_calls"] += 1
        return copy.deepcopy(state["blind"]), 0.9

    async def fake_recognize_with_reference(path, act_type, reference):
        state["full_calls"] += 1
        state["reference"] = reference
        return copy.deepcopy(state["blind"]), 0.9, copy.deepcopy(state["hinted"])

    async def fake_prior(request_id):
        if not state["saved"]:
            return None
        last = state["saved"][-1]
        return {"validation_result": last["validation_result"], "recognized_data": last["recognized_data"],
                "confidence_score": last["confidence"]}

    monkeypatch.setattr(mod, "save_act", fake_save)
    monkeypatch.setattr(mod, "recognize", fake_recognize)
    monkeypatch.setattr(mod, "recognize_with_reference", fake_recognize_with_reference)
    monkeypatch.setattr(mod, "get_act_by_request_id", fake_prior)
    monkeypatch.setattr(mod, "get_integration",
                        lambda: {"manual_review_enabled": False, "verify_mode": state["mode"]})
    monkeypatch.setattr(mod, "STATIC_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(mod.router)
    return state, TestClient(app)


def _post(client, reference=REFERENCE, request_id="req-1"):
    import json
    data = {"request_id": request_id, "engineer_id": "e1", "act_number": "СЗ76-90001"}
    if reference is not None:
        data["stroybat_data"] = json.dumps(reference, ensure_ascii=False)
    return client.post("/process-act", data=data, files={"image": ("a.jpg", _jpeg(), "image/jpeg")})


def test_verify_off_never_uses_reference(env):
    state, client = env
    state["mode"] = "off"
    state["hinted"]["executor_name"] = "Петров С.П."
    response = _post(client)
    assert response.status_code == 200 and response.json()["status"] == "ACCEPTED"
    assert state["full_calls"] == 0 and state["plain_calls"] == 1
    assert state["saved"][0]["validation_result"]["verification"] is None


def test_no_reference_means_plain_recognition_even_when_on(env):
    state, client = env
    assert _post(client, reference=None).status_code == 200
    assert state["full_calls"] == 0 and state["plain_calls"] == 1


def test_clean_act_is_accepted_in_on_mode(env):
    state, client = env
    response = _post(client)
    assert response.status_code == 200 and response.json()["status"] == "ACCEPTED"
    assert state["full_calls"] == 1 and state["reference"]["act_number"] == "СЗ76-90001"


def test_mismatch_is_reported_to_foreman_in_on_mode(env):
    state, client = env
    state["hinted"]["address"] = "г. Мытищи, д. 5"
    response = _post(client)
    body = response.json()
    assert response.status_code == 422 and body["status"] == "REJECTED"
    [issue] = [i for i in body["comparison_issues"] if i["reason"] == "submitted_mismatch"]
    assert issue["field"] == "address" and issue["expected_value"] == REFERENCE["address"]
    assert issue["recognized_value"] == "г. Мытищи, д. 5"
    assert any(i["field"] == "address" and i["code"] == "submitted_mismatch" for i in body["issues"])


def test_shadow_mode_stores_result_but_does_not_change_response(env):
    state, client = env
    state["mode"] = "shadow"
    state["hinted"]["address"] = "г. Мытищи, д. 5"
    response = _post(client)
    body = response.json()
    assert response.status_code == 200 and body["status"] == "ACCEPTED" and body["comparison_issues"] == []
    stored = state["saved"][0]["validation_result"]["verification"]
    assert stored["mode"] == "shadow" and [i["reason"] for i in stored["issues"]] == ["submitted_mismatch"]


def test_sycophancy_warning_reaches_foreman(env):
    state, client = env
    # со справочником прочитан дом из заявки, а обычное чтение видит на бланке другой
    state["blind"]["address"] = "г. Мытищи, д. 5"
    body = _post(client).json()
    [issue] = body["comparison_issues"]
    assert issue["reason"] == "blind_disagreement" and issue["blind_value"] == "г. Мытищи, д. 5"
    assert body["status"] != "ACCEPTED"


def test_model_pass_with_reference_failed_gives_warning_not_silent_accept(env):
    state, client = env
    state["hinted"] = None
    body = _post(client).json()
    assert body["status"] != "ACCEPTED"
    assert [i["reason"] for i in body["comparison_issues"]] == ["verification_unavailable"]


def test_resubmission_after_fix_does_not_call_model_again(env):
    state, client = env
    state["hinted"]["address"] = state["blind"]["address"] = "г. Мытищи, д. 5"  # на бланке дом 5
    wrong = {**REFERENCE, "address": "г. Мытищи, д. 11"}  # прораб ошибся в приложении
    first = _post(client, reference=wrong)
    assert first.status_code == 422 and state["full_calls"] == 1

    fixed = {**REFERENCE, "address": "г. Мытищи, д. 5"}
    second = _post(client, reference=fixed)
    assert state["full_calls"] == 1 and state["plain_calls"] == 0  # модель второй раз не вызывалась
    assert second.status_code == 200 and second.json()["status"] == "ACCEPTED"


def test_resubmission_still_wrong_is_still_reported(env):
    state, client = env
    state["hinted"]["address"] = state["blind"]["address"] = "г. Мытищи, д. 5"
    _post(client, reference={**REFERENCE, "address": "г. Мытищи, д. 11"})
    second = _post(client, reference={**REFERENCE, "address": "г. Мытищи, д. 7"})
    assert state["full_calls"] == 1
    assert second.status_code == 422 and second.json()["comparison_issues"][0]["field"] == "address"


def test_different_photo_is_processed_again(env, monkeypatch):
    state, client = env
    _post(client)
    other = Image.new("RGB", (64, 64), "black")
    buf = io.BytesIO()
    other.save(buf, format="JPEG")
    import json
    client.post("/process-act", data={"request_id": "req-1", "engineer_id": "e1", "act_number": "СЗ76-90001",
                                      "stroybat_data": json.dumps(REFERENCE, ensure_ascii=False)},
                files={"image": ("b.jpg", buf.getvalue(), "image/jpeg")})
    assert state["full_calls"] == 2
