import copy
import importlib
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image


def _jpeg(color="white") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="JPEG")
    return buf.getvalue()


def _reading(number="83-1", client="ООО Клик"):
    return {
        "schema_version": "form15_order_front_v1",
        "act_type": "service_order",
        "form_kind": "order_form15",
        "form_number": "15",
        "act_number": number,
        "date": "07.12.2026",
        "client": client,
        "items": [],
        "grand_total": None,
        "field_issues": [],
        "image_quality_issues": [],
    }


@pytest.fixture
def v2_env(monkeypatch, tmp_path):
    monkeypatch.setenv("REQUIRE_API_KEY", "false")
    import router_stroybat

    importlib.reload(router_stroybat)
    from services import act_v2_service as service

    service = importlib.reload(service)
    import router_stroybat_v2 as router

    router = importlib.reload(router)
    monkeypatch.setattr(router, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(router, "REQUIRE_BACK", False)
    monkeypatch.setattr(router, "WAIT_TIMEOUT", 5)
    monkeypatch.setattr(service, "get_integration", lambda: {"manual_review_enabled": False, "verify_mode": "on"})
    monkeypatch.setattr(service, "get_processing", lambda: {"confidence_threshold": 0.0})

    state = {"jobs": {}, "pages": {}, "calls": [], "reviews": [], "monkeypatch": monkeypatch}

    async def get_job(request_id):
        job = state["jobs"].get(request_id)
        return copy.deepcopy(job) if job else None

    async def get_pages(request_id):
        return copy.deepcopy(state["pages"].get(request_id, []))

    async def count_queued():
        return sum(job["job_status"] in ("QUEUED", "PROCESSING") for job in state["jobs"].values())

    async def create_job(job, pages):
        if job["request_id"] in state["jobs"]:
            return False
        now = datetime.now(timezone.utc)
        state["jobs"][job["request_id"]] = {
            **copy.deepcopy(job),
            "act_id": None,
            "job_status": "QUEUED",
            "verification_status": None,
            "result": None,
            "verification": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
            "started_at": None,
            "completed_at": None,
            "expires_at": now + timedelta(hours=job["result_ttl_hours"]),
        }
        state["pages"][job["request_id"]] = copy.deepcopy(pages)
        for page in state["pages"][job["request_id"]]:
            page.update(status="UPLOADED", recognized_data=None, hinted_data=None, confidence=None)
        return True

    async def claim_job(request_id=None):
        jobs = list(state["jobs"].values())
        job = state["jobs"].get(request_id) if request_id else next(
            (item for item in jobs if item["job_status"] == "QUEUED"), None
        )
        if job is None or job["job_status"] != "QUEUED":
            return None
        job["job_status"] = "PROCESSING"
        job["started_at"] = datetime.now(timezone.utc)
        return copy.deepcopy(job)

    async def recognize_page(path, act_type, reference, side):
        state["calls"].append({"path": path, "reference": copy.deepcopy(reference), "side": side})
        if side == "back":
            reading = {
                "schema_version": "form15_acceptance_back_v1",
                "act_type": "service_acceptance",
                "order_number": "83-1",
                "act_date": "07.12.2026",
                "customer_signature_present": True,
                "field_issues": [],
                "image_quality_issues": [],
            }
        else:
            reading = _reading()
        return reading, 0.9, copy.deepcopy(reading)

    async def save_reading(request_id, number, recognized, hinted, confidence):
        page = next(item for item in state["pages"][request_id] if item["page_number"] == number)
        page.update(recognized_data=recognized, hinted_data=hinted, confidence=confidence, status="PROCESSED")

    async def complete_job(request_id, result, verification):
        job = state["jobs"][request_id]
        job.update(
            act_id=1,
            job_status="COMPLETED",
            verification_status=result["verification_status"],
            result=copy.deepcopy(result),
            verification=copy.deepcopy(verification),
            completed_at=datetime.now(timezone.utc),
        )

    async def fail_job(request_id, error):
        state["jobs"][request_id].update(job_status="FAILED", error=error, completed_at=datetime.now(timezone.utc))

    async def update_reference(request_id, data, reference_hash):
        job = state["jobs"][request_id]
        job["request_data"]["stroybat_data"] = copy.deepcopy(data)
        job["reference_hash"] = reference_hash

    async def requeue(request_id):
        state["jobs"][request_id]["job_status"] = "QUEUED"

    for module, name, function in [
        (router, "get_v2_job", get_job),
        (router, "get_v2_pages", get_pages),
        (router, "count_v2_queued", count_queued),
        (router, "create_v2_job", create_job),
        (router, "requeue_v2_job", requeue),
        (service, "get_v2_job", get_job),
        (service, "get_v2_pages", get_pages),
        (service, "claim_v2_job", claim_job),
        (service, "recognize_page", recognize_page),
        (service, "save_v2_page_reading", save_reading),
        (service, "complete_v2_job", complete_job),
        (service, "fail_v2_job", fail_job),
        (service, "update_v2_reference", update_reference),
    ]:
        monkeypatch.setattr(module, name, function)

    app = FastAPI()
    app.include_router(router.router)
    return state, TestClient(app), router, service


def _post(client, request_id="req-1", reference=None, sides=("front", "back"), wait=True, images=None):
    pages = []
    files = {}
    images = images or {}
    for index, side in enumerate(sides, 1):
        key = f"page_{index}"
        pages.append({"file_key": key, "number": index, "side": side})
        color = images.get(side, "white" if side == "front" else "black" if side == "back" else "gray")
        files[key] = (f"{side}.jpg", _jpeg(color), "image/jpeg")
    if reference is None:
        reference = {"act_number": "83-1", "date": "07.12.2026", "client": "ООО Клик"}
    reference = {"schema": "stroybat_reference_v1", **reference}
    return client.post(
        f"/v2/process-act?wait={'true' if wait else 'false'}",
        data={
            "request_id": request_id,
            "engineer_id": "eng-1",
            "act_number": "83-1",
            "pages": json.dumps(pages),
            "stroybat_data": json.dumps(reference, ensure_ascii=False),
        },
        files=files,
    )


def test_two_sides_are_processed_into_one_document(v2_env):
    state, client, _, _ = v2_env
    response = _post(client)
    body = response.json()
    assert response.status_code == 200, body
    assert body["job_status"] == "COMPLETED" and body["verification_status"] == "ACCEPTED"
    assert [page["side"] for page in body["pages"]] == ["front", "back"]
    assert body["result"]["recognized_data"]["back"]["order_number"] == "83-1"
    assert len(state["calls"]) == 2
    assert len(body["document_hash"]) == 64


def test_async_submission_returns_queued_without_model_call(v2_env):
    state, client, _, _ = v2_env
    response = _post(client, wait=False)
    assert response.status_code == 202
    assert response.json()["job_status"] == "QUEUED" and response.json()["result"] is None
    assert response.headers["Retry-After"] == "2" and state["calls"] == []


def test_same_document_retry_does_not_call_model(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    calls = len(state["calls"])
    second = _post(client)
    assert second.status_code == 200 and len(state["calls"]) == calls


def test_changed_reference_reverifies_saved_readings(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    calls = len(state["calls"])
    response = _post(client, reference={"act_number": "83-1", "client": "ООО Другой"})
    assert response.status_code == 422
    assert response.json()["verification_status"] == "REJECTED"
    assert len(state["calls"]) == calls
    assert any(issue["field"] == "client" for issue in response.json()["result"]["issues"])


def test_changed_page_with_same_request_id_is_conflict(v2_env):
    _, client, _, _ = v2_env
    assert _post(client).status_code == 200
    response = _post(client, images={"back": "red"})
    assert response.status_code == 409 and response.json()["error"]["code"] == "REQUEST_ID_CONFLICT"


def test_continuation_items_are_appended(v2_env):
    state, client, _, service = v2_env

    async def recognize_by_path(path, act_type, reference, side):
        reading = _reading()
        reading["items"] = [{"code": path.rsplit("_", 1)[-1], "name": "Работа", "quantity": 1, "price": 1, "total": 1}]
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", recognize_by_path)
    response = _post(client, sides=("front", "continuation", "back"))
    assert response.status_code == 200
    assert len(response.json()["result"]["recognized_data"]["items"]) == 2


def test_missing_required_back_is_rejected(v2_env):
    _, client, router, _ = v2_env
    router.REQUIRE_BACK = True
    response = _post(client, sides=("front",))
    assert response.status_code == 400 and response.json()["error"]["code"] == "MISSING_REQUIRED_PAGE"


def test_duplicate_page_and_invalid_reference_are_rejected(v2_env):
    _, client, _, _ = v2_env
    duplicate = _post(client, sides=("front", "continuation"), images={"continuation": "white"})
    assert duplicate.status_code == 400 and duplicate.json()["error"]["code"] == "INVALID_PAGE_SET"
    pages = [{"file_key": "page_1", "number": 1, "side": "front"}]
    invalid = client.post(
        "/v2/process-act",
        data={"request_id": "bad-ref", "engineer_id": "e", "act_number": "83-1", "pages": json.dumps(pages),
              "stroybat_data": "{}"},
        files={"page_1": ("a.jpg", _jpeg(), "image/jpeg")},
    )
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_STROYBAT_DATA"
    unknown = _post(client, request_id="unknown-ref", reference={"unknown_field": "ignored?"})
    assert unknown.status_code == 400 and unknown.json()["error"]["code"] == "INVALID_STROYBAT_DATA"


def test_get_status_returns_completed_result_with_http_200(v2_env):
    _, client, _, _ = v2_env
    assert _post(client).status_code == 200
    response = client.get("/v2/process-act/req-1")
    assert response.status_code == 200 and response.json()["verification_status"] == "ACCEPTED"
    assert client.get("/v2/process-act/missing").status_code == 404


def test_failed_job_can_be_requeued_without_new_upload_record(v2_env):
    state, client, _, service = v2_env

    async def fail_once(path, act_type, reference, side):
        raise RuntimeError("model down")

    state["monkeypatch"].setattr(service, "recognize_page", fail_once)
    failed = _post(client)
    assert failed.status_code == 503 and failed.json()["job_status"] == "FAILED"
    retry = _post(client)
    assert retry.status_code == 202 and retry.json()["job_status"] == "QUEUED"
    assert state["jobs"]["req-1"]["job_status"] == "QUEUED"


def test_expired_result_returns_410(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    state["jobs"]["req-1"]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    response = client.get("/v2/process-act/req-1")
    assert response.status_code == 410 and response.json()["error"]["code"] == "RESULT_EXPIRED"


def test_completed_manual_review_cannot_be_overwritten_by_reference_retry(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    state["jobs"]["req-1"]["result"]["review_status"] = "APPROVED"
    response = _post(client, reference={"act_number": "83-1", "client": "ООО Другой"})
    assert response.status_code == 409 and response.json()["error"]["code"] == "REVIEW_ALREADY_COMPLETED"


def test_back_postprocessing_has_its_own_schema():
    from services.ocr_service import _postprocess_back

    result = _postprocess_back({
        "act_date": "2026-12-07",
        "order_number": "83-1",
        "warranty": "да",
        "customer_signature_present": "false",
        "field_issues": [],
    })
    assert result["schema_version"] == "form15_acceptance_back_v1"
    assert result["act_date"] == "07.12.2026" and result["warranty"] is True
    assert result["customer_signature_present"] is False


def test_operator_review_updates_result_and_emits_event():
    import asyncio
    from database import complete_v2_review

    class Conn:
        def __init__(self):
            self.queries = []

        async def fetchrow(self, query, *args):
            return {
                "request_id": "req-1",
                "reference_hash": "a" * 64,
                "result": json.dumps({"recognized_data": {"client": "Старое"}, "verification_status": "PENDING_REVIEW"}),
            }

        async def execute(self, query, *args):
            self.queries.append((query, args))

    conn = Conn()
    reviewed = asyncio.run(complete_v2_review(conn, 1, "ACCEPTED", {"client": "Новое"}))
    assert reviewed and len(conn.queries) == 3
    result = conn.queries[0][1][2]
    stored = json.loads(result)
    assert stored["recognized_data"]["client"] == "Новое"
    assert stored["review_status"] == "APPROVED" and stored["reviewed_at"]
    assert conn.queries[-1][1][2] == "verification.completed"


def test_webhook_is_signed_and_marked_delivered(v2_env, monkeypatch):
    import asyncio
    import hashlib
    import hmac

    state, _, _, service = v2_env
    monkeypatch.setenv("STROYBAT_WEBHOOK_URL", "https://stroybat.example/hook")
    monkeypatch.setenv("STROYBAT_WEBHOOK_SECRET", "secret")
    sent = []
    delivered = []
    event = {
        "event_id": "event-1",
        "attempts": 0,
        "occurred_at": datetime.now(timezone.utc),
        "payload": {"event_id": "event-1", "event_type": "job.completed", "request_id": "req-1"},
    }

    class Response:
        status_code = 204

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, content, headers):
            sent.append((url, content, headers))
            return Response()

    async def events():
        return [event]

    async def mark(event_id):
        delivered.append(event_id)

    monkeypatch.setattr(service, "get_pending_webhook_events", events)
    monkeypatch.setattr(service, "mark_webhook_delivered", mark)
    monkeypatch.setattr(service.httpx, "AsyncClient", Client)
    asyncio.run(service.deliver_webhooks())

    assert delivered == ["event-1"]
    _, body, headers = sent[0]
    signed = headers["X-Act-Timestamp"].encode("ascii") + b"." + body
    expected = hmac.new(b"secret", signed, hashlib.sha256).hexdigest()
    assert headers["X-Act-Signature"] == f"sha256={expected}"
    assert json.loads(body)["occurred_at"]
