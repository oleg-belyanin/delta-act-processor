import copy
import hashlib
import importlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from database import JobAttemptLost, QueueFullError


ACT_NUMBER = "СЗ83-1"
REFERENCE = {
    "schema": "stroybat_reference_v1",
    "act_number": ACT_NUMBER,
    "date": "07.12.2026",
    "client": "ООО Клик",
    "object_number": "137-8104",
    "contract_number": "98-2602-10001",
    "address": "г. Москва, ул. Ленина, д. 15",
    "executor_org": "ООО Подрядчик",
    "grand_total": 0,
    "items": [],
}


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
        "contract_number": "98-2602-10001",
        "date": "07.12.2026",
        "client": client,
        "object_number": "137-8104",
        "address": "г. Москва, ул. Ленина, д. 15",
        "executor_org": "ООО Подрядчик",
        "items": [],
        "grand_total": 0,
        "field_issues": [],
        "image_quality_issues": [],
    }


def _back_reading(order_number="83-1"):
    return {
        "schema_version": "form15_acceptance_back_v1",
        "act_type": "service_acceptance",
        "order_number": order_number,
        "act_date": "07.12.2026",
        "customer_signature_present": True,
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

    async def create_job(job, pages, queue_limit=None):
        if job["request_id"] in state["jobs"]:
            return False
        if queue_limit is not None and await count_queued() >= queue_limit:
            raise QueueFullError("V2 queue is full")
        now = datetime.now(timezone.utc)
        state["jobs"][job["request_id"]] = {
            **copy.deepcopy(job),
            "act_id": None,
            "job_status": "QUEUED",
            "verification_status": None,
            "result": None,
            "verification": None,
            "error": None,
            "attempt_count": 0,
            "retry_count": 0,
            "created_at": now,
            "updated_at": now,
            "started_at": None,
            "completed_at": None,
            "expires_at": None,
        }
        state["pages"][job["request_id"]] = copy.deepcopy(pages)
        first_id = sum(len(items) for items in state["pages"].values()) - len(pages) + 1
        for offset, page in enumerate(state["pages"][job["request_id"]]):
            page.update(id=first_id + offset, status="UPLOADED", recognized_data=None,
                        hinted_data=None, confidence=None)
        return True

    async def claim_job(request_id=None):
        jobs = list(state["jobs"].values())
        job = state["jobs"].get(request_id) if request_id else next(
            (item for item in jobs if item["job_status"] == "QUEUED"), None
        )
        if job is None or job["job_status"] != "QUEUED":
            return None
        job["job_status"] = "PROCESSING"
        job["attempt_count"] += 1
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

    async def save_reading(request_id, number, recognized, hinted, confidence,
                           detected_side=None, side_source=None, expected_attempt=None):
        job = state["jobs"][request_id]
        if (job["job_status"] != "PROCESSING"
                or expected_attempt is not None and job["attempt_count"] != expected_attempt):
            raise JobAttemptLost("V2 job attempt is no longer active")
        page = next(item for item in state["pages"][request_id] if item["page_number"] == number)
        page.update(recognized_data=recognized, hinted_data=hinted, confidence=confidence, status="PROCESSED")
        if detected_side is not None:
            page["detected_side"] = detected_side
        if side_source is not None:
            page["side_source"] = side_source

    async def complete_job(request_id, result, verification, revision_kind="automatic", result_ttl_months=3,
                           expected_attempt=None):
        job = state["jobs"][request_id]
        if revision_kind == "automatic" and (
                job["job_status"] != "PROCESSING"
                or expected_attempt is not None and job["attempt_count"] != expected_attempt
        ):
            return False
        completed_at = datetime.now(timezone.utc)
        job.update(
            act_id=1,
            job_status="COMPLETED",
            verification_status=result["verification_status"],
            result=copy.deepcopy(result),
            verification=copy.deepcopy(verification),
            completed_at=completed_at,
            expires_at=service.add_calendar_months(completed_at, result_ttl_months),
        )
        state["reviews"].append({"request_id": request_id, "kind": revision_kind, "attempt": expected_attempt})
        return True

    async def fail_job(request_id, error, expected_attempt=None):
        job = state["jobs"][request_id]
        if (job["job_status"] != "PROCESSING"
                or expected_attempt is not None and job["attempt_count"] != expected_attempt):
            return False
        job.update(job_status="FAILED", error=error, completed_at=datetime.now(timezone.utc))
        return True

    async def update_reference(request_id, data, reference_hash):
        job = state["jobs"][request_id]
        job["request_data"]["stroybat_data"] = copy.deepcopy(data)
        job["reference_hash"] = reference_hash

    async def requeue(request_id, queue_limit=None):
        job = state["jobs"][request_id]
        if job["job_status"] != "FAILED":
            return False
        if queue_limit is not None and await count_queued() >= queue_limit:
            raise QueueFullError("V2 queue is full")
        job.update(job_status="QUEUED", completed_at=None, expires_at=None)
        job["retry_count"] += 1
        return True

    async def release(request_id, expected_attempt):
        job = state["jobs"][request_id]
        if job["job_status"] != "PROCESSING" or job["attempt_count"] != expected_attempt:
            return False
        job.update(job_status="QUEUED", error=None, completed_at=None, expires_at=None)
        job["retry_count"] += 1
        return True

    for module, name, function in [
        (router, "get_v2_job", get_job),
        (router, "get_v2_pages", get_pages),
        (router, "create_v2_job", create_job),
        (router, "requeue_v2_job", requeue),
        (service, "get_v2_job", get_job),
        (service, "get_v2_pages", get_pages),
        (service, "claim_v2_job", claim_job),
        (service, "release_v2_job", release),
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


def _post(client, request_id="req-1", reference=None, sides=("front", "back"), wait=True, images=None,
          data_overrides=None, page_overrides=None, files_transform=None):
    pages = []
    files = []
    images = images or {}
    page_overrides = page_overrides or {}
    colors = ("white", "black", "gray", "red", "green", "blue", "yellow", "cyan", "magenta", "orange")
    for index, side in enumerate(sides, 1):
        key = f"page_{index}"
        pages.append({
            "file_key": key,
            "source_photo_id": f"photo-{index}",
            "number": index,
            "document_type": "act",
            "document_subtype": "form15",
            "side": side,
            **page_overrides.get(index, {}),
        })
        color = images.get(side, colors[(index - 1) % len(colors)])
        files.append(("files", (f"{side or 'unknown'}-{index}.jpg", _jpeg(color), "image/jpeg")))
    reference = {**copy.deepcopy(REFERENCE), **(reference or {})}
    data = {
        "request_id": request_id,
        "engineer_id": "eng-1",
        "act_number": ACT_NUMBER,
        "task_type": "2",
        "act_type": "service_order",
        "pages": json.dumps(pages),
        "stroybat_data": json.dumps(reference, ensure_ascii=False),
    }
    for key, value in (data_overrides or {}).items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    if files_transform is not None:
        files = files_transform(files)
    return client.post(
        f"/v2/process-act?wait={'true' if wait else 'false'}",
        data=data,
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


def test_request_requisites_and_page_metadata_are_stored_and_returned(v2_env):
    state, client, _, _ = v2_env
    response = _post(client)
    body = response.json()
    assert response.status_code == 200, body
    assert body["engineer_id"] == "eng-1"
    assert body["act_number"] == ACT_NUMBER
    assert body["task_type"] == 2
    assert body["replaces_request_id"] is None
    assert body["pages"][0] == {
        "number": 1,
        "source_photo_id": "photo-1",
        "replaces_photo_id": None,
        "document_type": "act",
        "document_subtype": "form15",
        "side": "front",
        "detected_side": "front",
        "side_source": "client",
        "file_key": "page_1",
        "sha256": body["pages"][0]["sha256"],
        "status": "PROCESSED",
    }
    assert body["result"]["recognized_data"]["act_number"] == "83-1"
    stored = state["jobs"]["req-1"]["request_data"]
    assert stored["act_number"] == ACT_NUMBER and stored["task_type"] == 2
    assert stored["replaces_request_id"] is None
    assert stored["stroybat_data"]["contract_number"] == REFERENCE["contract_number"]
    assert stored["stroybat_data"]["executor_org"] == REFERENCE["executor_org"]
    assert stored["pages"][0]["source_photo_id"] == "photo-1"


def test_async_submission_returns_queued_without_model_call(v2_env):
    state, client, _, _ = v2_env
    response = _post(client, wait=False)
    assert response.status_code == 202
    assert response.json()["job_status"] == "QUEUED" and response.json()["result"] is None
    assert response.headers["Retry-After"] == "2" and state["calls"] == []


@pytest.mark.parametrize("sides", [
    ("front",),
    ("back",),
    ("continuation",),
    (None,),
    ("front", "back"),
    ("front", "front"),
    ("back", "back"),
    ("continuation", "continuation"),
    ("front", "continuation", "back"),
    ("back", "front", "continuation"),
    ("front", None, "back"),
], ids=[
    "front-only", "back-only", "continuation-only", "unknown-only", "front-back",
    "two-fronts", "two-backs", "two-continuations", "full", "arbitrary-order", "unknown-middle",
])
def test_all_contract_page_sets_are_accepted(v2_env, sides):
    state, client, _, _ = v2_env
    response = _post(client, sides=sides, wait=False)
    body = response.json()
    assert response.status_code == 202, body
    assert [page["number"] for page in body["pages"]] == list(range(1, len(sides) + 1))
    assert [page["side"] for page in body["pages"]] == list(sides)
    assert [page["detected_side"] for page in body["pages"]] == list(sides)
    assert all(page["document_type"] == "act" for page in body["pages"])
    assert all(page["document_subtype"] == "form15" for page in body["pages"])
    assert all(page["status"] == "UPLOADED" for page in body["pages"])
    assert len(body["document_hash"]) == 64
    assert state["calls"] == []


def test_same_document_retry_does_not_call_model(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    calls = len(state["calls"])
    second = _post(client)
    assert second.status_code == 200 and len(state["calls"]) == calls


def test_changed_reference_reverifies_saved_readings(v2_env):
    state, client, _, _ = v2_env
    first = _post(client)
    assert first.status_code == 200
    calls = len(state["calls"])
    response = _post(client, reference={"act_number": ACT_NUMBER, "client": "ООО Другой"})
    assert response.status_code == 422
    assert response.json()["document_hash"] == first.json()["document_hash"]
    assert response.json()["verification_status"] == "REJECTED"
    assert len(state["calls"]) == calls
    issue = next(issue for issue in response.json()["result"]["issues"] if issue["field"] == "client")
    assert issue["page_number"] == 1
    assert issue["source_photo_id"] == "photo-1"
    assert issue["side"] == "front"


def test_business_comparison_has_page_context_and_preserves_recognized_value(v2_env):
    _, client, _, _ = v2_env
    response = _post(client, reference={"contract_number": "98-9999"})
    body = response.json()
    assert response.status_code == 422
    assert body["result"]["recognized_data"]["contract_number"] == REFERENCE["contract_number"]
    issue = next(issue for issue in body["result"]["comparison_issues"]
                 if issue["field"] == "contract_number")
    assert issue["reason"] == "submitted_mismatch"
    assert issue["expected_value"] == "98-9999"
    assert issue["recognized_value"] == REFERENCE["contract_number"]
    assert issue["page_number"] == 1 and issue["source_photo_id"] == "photo-1"
    assert issue["side"] == "front"
    public = next(issue for issue in body["result"]["issues"]
                  if issue["field"] == "contract_number" and issue["code"] == "submitted_mismatch")
    assert public["page_number"] == 1 and public["source_photo_id"] == "photo-1"


def test_reference_missing_is_pending_review_and_in_both_issue_lists(v2_env):
    _, client, _, _ = v2_env
    response = _post(client, reference={"object_number": None})
    body = response.json()
    assert response.status_code == 202 and body["verification_status"] == "PENDING_REVIEW"
    issue = next(issue for issue in body["result"]["comparison_issues"]
                 if issue["reason"] == "reference_missing")
    assert issue["field"] == "object_number" and issue["page_number"] == 1
    assert issue["source_photo_id"] == "photo-1" and issue["side"] == "front"
    assert any(issue["code"] == "reference_missing" and issue["page_number"] == 1
               for issue in body["result"]["issues"])


def test_shadow_and_off_modes_do_not_change_v2_business_result(v2_env):
    state, client, _, service = v2_env
    state["monkeypatch"].setattr(service, "get_integration",
                                 lambda: {"manual_review_enabled": False, "verify_mode": "shadow"})
    shadow = _post(client, reference={"client": "ООО Другой"})
    assert shadow.status_code == 200 and shadow.json()["verification_status"] == "ACCEPTED"
    assert shadow.json()["result"]["comparison_issues"] == []
    stored = state["jobs"]["req-1"]["verification"]
    assert stored["mode"] == "shadow"
    assert any(issue["reason"] == "submitted_mismatch" for issue in stored["issues"])

    state["monkeypatch"].setattr(service, "get_integration",
                                 lambda: {"manual_review_enabled": False, "verify_mode": "off"})
    off = _post(client, request_id="req-2", reference={"client": "ООО Другой"})
    assert off.status_code == 200 and off.json()["verification_status"] == "ACCEPTED"
    assert state["jobs"]["req-2"]["verification"] is None


def test_passport_issue_is_attached_to_back_page(v2_env):
    _, client, _, _ = v2_env
    response = _post(client, reference={"client": "ИП Иванов И.И."})
    body = response.json()
    assert response.status_code == 422
    issues = [issue for issue in body["result"]["comparison_issues"]
              if issue["reason"] == "passport_missing"]
    assert {issue["field"] for issue in issues} == {"back.passport_series", "back.passport_number"}
    assert all(issue["page_number"] == 2 and issue["source_photo_id"] == "photo-2"
               and issue["side"] == "back" for issue in issues)
    assert any(issue["code"] == "passport_missing" and issue["page_number"] == 2
               for issue in body["result"]["issues"])


def test_changed_page_with_same_request_id_is_conflict(v2_env):
    _, client, _, _ = v2_env
    assert _post(client).status_code == 200
    response = _post(client, images={"back": "red"})
    assert response.status_code == 409 and response.json()["error"]["code"] == "REQUEST_ID_CONFLICT"


def test_document_hash_covers_all_immutable_page_metadata(v2_env):
    _, _, _, service = v2_env
    first = {
        "number": 1, "file_key": "page_1", "source_photo_id": "photo-1",
        "replaces_photo_id": None, "document_type": "act", "document_subtype": "form15",
        "side": "front", "required": None, "sha256": "a" * 64,
    }
    second = {
        "number": 2, "file_key": "page_2", "source_photo_id": "photo-2",
        "replaces_photo_id": None, "document_type": "act", "document_subtype": "form15",
        "side": "back", "required": False, "sha256": "b" * 64,
    }
    baseline = service.document_hash([first, second])
    mutations = {
        "number": 3,
        "file_key": "renamed",
        "source_photo_id": "photo-new",
        "replaces_photo_id": "photo-old",
        "document_type": "other",
        "document_subtype": "other",
        "side": "continuation",
        "required": True,
        "sha256": "c" * 64,
    }
    for field, value in mutations.items():
        assert service.document_hash([{**first, field: value}, second]) != baseline, field
    with_transient_fields = {
        **first, "filename": "client-name.jpg", "image_path": "/tmp/random.jpg", "content": b"image",
    }
    assert service.document_hash([with_transient_fields, second]) == baseline
    assert service.document_hash([second, first]) == baseline


@pytest.mark.parametrize(("field", "value"), [
    ("source_photo_id", "photo-new"),
    ("replaces_photo_id", "photo-old"),
    ("document_type", "other"),
    ("document_subtype", "other"),
    ("side", "continuation"),
    ("required", True),
])
def test_changed_page_metadata_conflicts_with_same_request_id(v2_env, field, value):
    state, client, _, _ = v2_env
    first = _post(client, wait=False)
    second = _post(client, wait=False, page_overrides={1: {field: value}})
    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "REQUEST_ID_CONFLICT"
    assert len(state["jobs"]) == 1 and state["calls"] == []


def test_changed_file_key_conflicts_without_changing_files(v2_env):
    state, client, _, _ = v2_env
    assert _post(client, wait=False).status_code == 202

    response = _post(client, wait=False, page_overrides={1: {"file_key": "renamed-page"}})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REQUEST_ID_CONFLICT"
    assert len(state["jobs"]) == 1 and state["calls"] == []


def test_retry_ignores_client_filenames(v2_env):
    state, client, _, _ = v2_env
    first = _post(client, wait=False)

    def rename_files(files):
        return [
            ("files", (f"client-{index}.bin", upload[1], upload[2]))
            for index, (_, upload) in enumerate(files, 1)
        ]

    second = _post(client, wait=False, files_transform=rename_files)
    assert second.status_code == 202
    assert second.json()["document_hash"] == first.json()["document_hash"]
    assert len(state["jobs"]) == 1 and state["calls"] == []


def test_multipart_file_order_defines_page_mapping(v2_env):
    state, client, _, _ = v2_env
    assert _post(client, wait=False).status_code == 202

    response = _post(client, wait=False, files_transform=lambda files: list(reversed(files)))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "REQUEST_ID_CONFLICT"
    assert len(state["jobs"]) == 1 and state["calls"] == []


def test_same_request_during_processing_returns_same_job_without_model(v2_env):
    state, client, _, _ = v2_env
    first = _post(client, wait=False)
    state["jobs"]["req-1"]["job_status"] = "PROCESSING"
    second = _post(client, wait=True)
    assert second.status_code == 202
    assert second.json()["job_status"] == "PROCESSING"
    assert second.json()["document_hash"] == first.json()["document_hash"]
    assert len(state["jobs"]) == 1 and state["calls"] == []


def test_replacement_link_and_uploaded_status_are_returned(v2_env):
    _, client, _, _ = v2_env
    assert _post(client).status_code == 200
    response = _post(
        client, request_id="req-2", sides=("back",), wait=False,
        data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    page = response.json()["pages"][0]
    assert response.status_code == 202
    assert page["source_photo_id"] == "photo-new"
    assert page["replaces_photo_id"] == "photo-2"
    assert page["status"] == "UPLOADED"


def test_replacement_requires_existing_request_and_photo(v2_env):
    _, client, _, _ = v2_env
    unknown_request = _post(
        client, sides=("back",), data_overrides={"replaces_request_id": "missing"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert unknown_request.status_code == 404
    assert unknown_request.json()["error"]["code"] == "REQUEST_NOT_FOUND"

    assert _post(client).status_code == 200
    unknown_photo = _post(
        client, request_id="req-2", sides=("back",), data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "missing-photo"}},
    )
    assert unknown_photo.status_code == 404
    assert unknown_photo.json()["error"]["code"] == "PHOTO_NOT_FOUND"
    assert unknown_photo.json()["error"]["source_photo_id"] == "photo-new"


def test_replacement_rejects_foreign_act_and_incomplete_links(v2_env):
    _, client, _, _ = v2_env
    assert _post(client).status_code == 200
    foreign = _post(
        client, request_id="req-2", sides=("back",), reference={"act_number": "СЗ83-2"},
        data_overrides={"act_number": "СЗ83-2", "replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert foreign.status_code == 409 and foreign.json()["error"]["code"] == "REQUEST_ID_CONFLICT"

    without_request = _post(
        client, request_id="req-3", sides=("back",),
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert without_request.status_code == 400 and without_request.json()["error"]["code"] == "INVALID_PAGE_SET"
    without_photo = _post(
        client, request_id="req-4", sides=("back",), data_overrides={"replaces_request_id": "req-1"},
    )
    assert without_photo.status_code == 400 and without_photo.json()["error"]["code"] == "INVALID_PAGE_SET"


def test_replacement_requires_ready_unreviewed_unexpired_result(v2_env):
    state, client, _, _ = v2_env
    assert _post(client, wait=False).status_code == 202
    not_ready = _post(
        client, request_id="req-2", sides=("back",), data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert not_ready.status_code == 409 and not_ready.json()["error"]["code"] == "REQUEST_NOT_READY"

    state["jobs"]["req-1"]["job_status"] = "COMPLETED"
    state["jobs"]["req-1"]["result"] = {"review_status": "APPROVED"}
    reviewed = _post(
        client, request_id="req-2", sides=("back",), data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert reviewed.status_code == 409 and reviewed.json()["error"]["code"] == "REVIEW_ALREADY_COMPLETED"

    state["jobs"]["req-1"]["result"] = {}
    state["jobs"]["req-1"]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    expired = _post(
        client, request_id="req-2", sides=("back",), data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert expired.status_code == 410 and expired.json()["error"]["code"] == "RESULT_EXPIRED"


def test_single_page_replacement_uses_other_saved_readings_and_reverifies_without_model(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    original_front = copy.deepcopy(state["pages"]["req-1"][0]["recognized_data"])
    response = _post(
        client, request_id="req-2", sides=("back",), data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    body = response.json()
    assert response.status_code == 200, body
    assert len(state["calls"]) == 3 and state["calls"][-1]["side"] == "back"
    assert len(body["pages"]) == 1 and body["pages"][0]["source_photo_id"] == "photo-new"
    assert body["result"]["recognized_data"]["act_number"] == original_front["act_number"]
    assert body["result"]["recognized_data"]["back"]["order_number"] == "83-1"
    assert state["pages"]["req-1"][0]["recognized_data"] == original_front

    reverified = _post(
        client, request_id="req-2", sides=("back",), reference={"client": "ООО Другой"},
        data_overrides={"replaces_request_id": "req-1"},
        page_overrides={1: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
    )
    assert reverified.status_code == 422
    assert len(state["calls"]) == 3
    issue = next(issue for issue in reverified.json()["result"]["issues"] if issue["field"] == "client")
    assert issue["page_number"] == 1 and issue["source_photo_id"] == "photo-1"


def test_full_replacement_reuses_unchanged_pages_and_reads_only_replaced_photo(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    original_front = copy.deepcopy(state["pages"]["req-1"][0]["recognized_data"])
    response = _post(
        client, request_id="req-2", data_overrides={"replaces_request_id": "req-1"},
        page_overrides={2: {"source_photo_id": "photo-new", "replaces_photo_id": "photo-2"}},
        images={"back": "red"},
    )
    assert response.status_code == 200, response.json()
    assert len(state["calls"]) == 3 and state["calls"][-1]["side"] == "back"
    assert state["pages"]["req-2"][0]["recognized_data"] == original_front
    assert state["pages"]["req-2"][0]["status"] == "PROCESSED"
    assert response.json()["result"]["recognized_data"]["act_number"] == original_front["act_number"]


def test_failed_retry_reads_only_pages_without_saved_reading(v2_env):
    import asyncio

    state, client, _, service = v2_env
    original_recognize = service.recognize_page
    failed = False

    async def fail_back_once(path, act_type, reference, side):
        nonlocal failed
        if side == "back" and not failed:
            failed = True
            await original_recognize(path, act_type, reference, side)
            raise RuntimeError("model down")
        return await original_recognize(path, act_type, reference, side)

    state["monkeypatch"].setattr(service, "recognize_page", fail_back_once)
    assert _post(client).status_code == 503
    assert state["pages"]["req-1"][0]["status"] == "PROCESSED"
    assert state["pages"]["req-1"][1]["status"] == "UPLOADED"
    assert _post(client, wait=False).status_code == 202
    asyncio.run(service.process_job("req-1"))
    assert [call["side"] for call in state["calls"]] == ["front", "back", "back"]
    assert client.get("/v2/process-act/req-1").status_code == 200


def test_result_ttl_is_three_calendar_months_and_revisions_refresh_it(v2_env):
    state, client, _, service = v2_env
    queued = _post(client, wait=False)
    assert queued.json()["expires_at"] is None
    asyncio_run = __import__("asyncio").run
    asyncio_run(service.process_job("req-1"))
    job = state["jobs"]["req-1"]
    assert job["expires_at"] == service.add_calendar_months(job["completed_at"], 3)
    first_expiry = job["expires_at"]
    job["expires_at"] = first_expiry - timedelta(days=1)
    response = _post(client, reference={"client": "ООО Другой"})
    assert response.status_code == 422
    assert state["jobs"]["req-1"]["expires_at"] > first_expiry - timedelta(days=1)


def test_calendar_month_addition_handles_month_ends_and_leap_years(v2_env):
    _, _, _, service = v2_env
    assert service.add_calendar_months(datetime(2026, 1, 31), 3) == datetime(2026, 4, 30)
    assert service.add_calendar_months(datetime(2027, 11, 30), 3) == datetime(2028, 2, 29)
    assert service.add_calendar_months(datetime(2026, 12, 16, 12, 30), 3) == datetime(2027, 3, 16, 12, 30)


def test_expiration_boundary_applies_to_status_and_post_retry(v2_env):
    state, client, _, _ = v2_env
    assert _post(client).status_code == 200
    state["jobs"]["req-1"]["expires_at"] = datetime.now(timezone.utc) + timedelta(minutes=1)
    assert client.get("/v2/process-act/req-1").status_code == 200
    state["jobs"]["req-1"]["expires_at"] = datetime.now(timezone.utc)
    assert client.get("/v2/process-act/req-1").status_code == 410
    retry = _post(client)
    assert retry.status_code == 410 and retry.json()["error"]["code"] == "RESULT_EXPIRED"
    state["jobs"]["req-1"]["request_data"] = {}
    state["jobs"]["req-1"]["result"] = None
    purged = _post(client)
    assert purged.status_code == 410 and purged.json()["error"]["code"] == "RESULT_EXPIRED"


def test_continuation_items_are_appended(v2_env):
    state, client, _, service = v2_env

    async def recognize_by_path(path, act_type, reference, side):
        reading = _reading()
        reading["items"] = [{"code": path.rsplit("_", 1)[-1], "name": "Работа", "quantity": 1, "price": 1, "total": 1}]
        reading["grand_total"] = 2
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", recognize_by_path)
    rows = [{"code": f"{index}.jpg", "name": "Работа", "quantity": 1, "price": 1, "total": 1}
            for index in (1, 2)]
    response = _post(client, sides=("front", "continuation", "back"),
                     reference={"items": rows, "grand_total": 2})
    assert response.status_code == 200
    assert len(response.json()["result"]["recognized_data"]["items"]) == 2


def test_heading_overrides_client_side_and_returns_side_mismatch(v2_env):
    state, client, _, service = v2_env

    async def front_despite_client_side(path, act_type, reference, side):
        reading = {**_reading(), "document_heading": "ЗАКАЗ-НАРЯД №"}
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", front_despite_client_side)
    response = _post(client, sides=("back",))
    body = response.json()
    assert response.status_code == 202 and body["job_status"] == "COMPLETED"
    assert body["pages"][0]["side"] == "back"
    assert body["pages"][0]["detected_side"] == "front"
    assert body["pages"][0]["side_source"] == "heading"
    issue = next(issue for issue in body["result"]["issues"] if issue["code"] == "side_mismatch")
    assert issue["page_number"] == 1 and issue["source_photo_id"] == "photo-1"
    assert issue["side"] == "front"
    assert body["result"]["recognized_data"]["schema_version"] == "form15_order_v2"


def test_unknown_side_is_an_issue_and_does_not_fail_upload(v2_env):
    state, client, _, service = v2_env

    async def unknown_heading(path, act_type, reference, side):
        reading = {**_reading(), "document_heading": None}
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", unknown_heading)
    response = _post(client, sides=(None,))
    body = response.json()
    assert response.status_code == 202 and body["job_status"] == "COMPLETED"
    assert body["pages"][0]["detected_side"] is None
    assert body["pages"][0]["side_source"] == "unknown"
    issue = next(issue for issue in body["result"]["issues"] if issue["code"] == "side_unknown")
    assert issue["page_number"] == 1 and issue["source_photo_id"] == "photo-1"
    assert issue["side"] is None


def test_single_back_returns_null_front_fields_and_back_schema(v2_env):
    state, client, _, service = v2_env

    async def read_back(path, act_type, reference, side):
        state["calls"].append({"side": side})
        reading = {**_back_reading(), "document_heading": "АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ"}
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", read_back)
    response = _post(client, sides=("back",))
    body = response.json()
    assert body["job_status"] == "COMPLETED" and len(state["calls"]) == 1
    recognized = body["result"]["recognized_data"]
    assert recognized["schema_version"] == "form15_order_v2"
    assert recognized["act_number"] is None and recognized["client"] is None
    assert recognized["back"]["schema_version"] == "form15_acceptance_back_v1"
    assert recognized["back"]["order_number"] == "83-1"
    assert body["pages"][0]["detected_side"] == "back"
    assert body["pages"][0]["side_source"] == "heading"


def test_repeated_backs_merge_and_keep_page_specific_ambiguous_values(v2_env):
    state, client, _, service = v2_env
    names = iter(("Иванов И.И.", "Петров П.П."))

    async def read_backs(path, act_type, reference, side):
        state["calls"].append({"side": side})
        reading = {
            **_back_reading(),
            "customer_name": next(names),
            "document_heading": "АКТ О ПРИЕМЕ ВЫПОЛНЕННЫХ РАБОТ",
            "image_quality_issues": [{"field": "image", "reason": "blur", "message": "Размыто"}],
        }
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", read_backs)
    response = _post(client, sides=("back", "back"))
    body = response.json()
    assert body["job_status"] == "COMPLETED" and len(state["calls"]) == 2
    assert body["result"]["recognized_data"]["back"]["customer_name"] == "Иванов И.И."
    field_issue = next(issue for issue in body["result"]["recognized_data"]["back"]["field_issues"]
                       if issue["reason"] == "ambiguous" and issue["field"] == "customer_name")
    assert field_issue["observed_fragment"] == "Петров П.П."
    ambiguous = next(issue for issue in body["result"]["issues"]
                     if issue["code"] == "ambiguous" and issue["field"] == "customer_name")
    assert ambiguous["page_number"] == 2 and ambiguous["source_photo_id"] == "photo-2"
    assert ambiguous["side"] == "back"
    blur_pages = [issue["page_number"] for issue in body["result"]["issues"] if issue["code"] == "blur"]
    assert blur_pages == [1, 2]


def test_repeated_fronts_keep_first_value_and_later_conflicting_value(v2_env):
    state, client, _, service = v2_env
    clients = iter(("ООО Клик", "ООО Другой"))

    async def read_fronts(path, act_type, reference, side):
        state["calls"].append({"side": side})
        reading = {**_reading(client=next(clients)), "document_heading": "ЗАКАЗ-НАРЯД №"}
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", read_fronts)
    response = _post(client, sides=("front", "front"))
    body = response.json()
    assert body["job_status"] == "COMPLETED" and len(state["calls"]) == 2
    assert body["result"]["recognized_data"]["client"] == "ООО Клик"
    field_issue = next(issue for issue in body["result"]["recognized_data"]["field_issues"]
                       if issue["reason"] == "ambiguous" and issue["field"] == "client")
    assert field_issue["observed_fragment"] == "ООО Другой"
    ambiguous = next(issue for issue in body["result"]["issues"]
                     if issue["code"] == "ambiguous" and issue["field"] == "client")
    assert ambiguous["page_number"] == 2 and ambiguous["source_photo_id"] == "photo-2"
    assert ambiguous["side"] == "front"


def test_wrong_document_keeps_both_order_numbers_and_links_back_page(v2_env):
    state, client, _, service = v2_env

    async def read_sides(path, act_type, reference, side):
        if side == "back":
            reading = {**_back_reading(order_number="83-999"),
                       "document_heading": "АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ"}
        else:
            reading = {**_reading(), "document_heading": "ЗАКАЗ-НАРЯД №"}
        return reading, 0.9, copy.deepcopy(reading)

    state["monkeypatch"].setattr(service, "recognize_page", read_sides)
    response = _post(client)
    body = response.json()
    recognized = body["result"]["recognized_data"]
    assert recognized["act_number"] == "83-1"
    assert recognized["back"]["order_number"] == "83-999"
    field_issue = next(issue for issue in recognized["field_issues"] if issue["reason"] == "wrong_document")
    assert field_issue["observed_fragment"] == "83-999"
    issue = next(issue for issue in body["result"]["issues"] if issue["code"] == "wrong_document")
    assert issue["page_number"] == 2 and issue["source_photo_id"] == "photo-2"
    assert issue["side"] == "back"


def test_missing_required_back_is_rejected(v2_env):
    _, client, router, _ = v2_env
    router.REQUIRE_BACK = True
    response = _post(client, sides=("front",))
    assert response.status_code == 400 and response.json()["error"]["code"] == "MISSING_REQUIRED_PAGE"


@pytest.mark.parametrize(("sides", "page_overrides"), [
    (("front",), {1: {"number": 0}}),
    (("front",), {1: {"number": 2}}),
    (("front", "back"), {2: {"number": 3}}),
    (("front", "back"), {1: {"number": 2}}),
    (("front", "back"), {1: {"number": 2}, 2: {"number": 1}}),
], ids=["zero", "starts-at-two", "gap", "duplicate", "out-of-order"])
def test_page_numbers_must_be_sequential_in_array_order(v2_env, sides, page_overrides):
    state, client, _, _ = v2_env
    response = _post(client, sides=sides, wait=False, page_overrides=page_overrides)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PAGE_SET"
    assert state["jobs"] == {}


@pytest.mark.parametrize(("field", "value"), [
    ("file_key", "page_1"),
    ("source_photo_id", "photo-1"),
], ids=["file-key", "source-photo-id"])
def test_duplicate_page_identifiers_are_rejected(v2_env, field, value):
    state, client, _, _ = v2_env
    response = _post(client, wait=False, page_overrides={2: {field: value}})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PAGE_SET"
    assert state["jobs"] == {}


def test_more_than_max_pages_is_rejected_before_processing(v2_env):
    state, client, _, _ = v2_env
    response = _post(client, sides=("front",) * 11, wait=False)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PAGE_SET"
    assert state["jobs"] == {} and state["calls"] == []


def test_missing_and_extra_multipart_files_are_rejected(v2_env):
    state, client, _, _ = v2_env
    missing = _post(client, request_id="missing-file", wait=False,
                    files_transform=lambda files: files[:1])
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "INVALID_PAGE_SET"

    def add_extra(files):
        return [*files, ("files", ("extra.jpg", _jpeg("purple"), "image/jpeg"))]

    extra = _post(client, request_id="extra-file", wait=False, files_transform=add_extra)
    assert extra.status_code == 400
    assert extra.json()["error"]["code"] == "INVALID_PAGE_SET"
    assert state["jobs"] == {}


def test_legacy_named_multipart_file_parts_are_rejected(v2_env):
    state, client, _, _ = v2_env

    def use_legacy_names(files):
        return [(f"page_{index}", upload) for index, (_, upload) in enumerate(files, 1)]

    response = _post(client, wait=False, files_transform=use_legacy_names)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PAGE_SET"
    assert state["jobs"] == {}


def test_duplicate_page_and_invalid_reference_are_rejected(v2_env):
    _, client, _, _ = v2_env
    duplicate = _post(client, sides=("front", "continuation"), images={"continuation": "white"})
    assert duplicate.status_code == 400 and duplicate.json()["error"]["code"] == "INVALID_PAGE_SET"
    invalid = _post(client, request_id="bad-ref", data_overrides={"stroybat_data": "{}"})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_STROYBAT_DATA"
    unknown = _post(client, request_id="unknown-ref", reference={"unknown_field": "ignored?"})
    assert unknown.status_code == 400 and unknown.json()["error"]["code"] == "INVALID_STROYBAT_DATA"


@pytest.mark.parametrize("key", [
    "schema", "act_number", "date", "client", "object_number", "contract_number",
    "address", "executor_org", "grand_total", "items",
])
def test_reference_requires_every_contract_key(key):
    from models_v2 import StroybatReference

    data = copy.deepcopy(REFERENCE)
    data.pop(key)
    with pytest.raises(ValidationError):
        StroybatReference.model_validate(data)


def test_reference_accepts_null_values_for_available_contract_keys():
    from models_v2 import StroybatReference

    data = copy.deepcopy(REFERENCE)
    for key in ("date", "client", "object_number", "contract_number", "address", "executor_org",
                "grand_total", "items"):
        data[key] = None
    reference = StroybatReference.model_validate(data)
    assert reference.act_number == ACT_NUMBER
    assert reference.model_dump(by_alias=True)["schema"] == "stroybat_reference_v1"


@pytest.mark.parametrize(("field", "value"), [
    ("act_number", None),
    ("act_number", ""),
    ("date", 7),
    ("client", 42),
    ("object_number", 42),
    ("contract_number", 42),
    ("address", 42),
    ("executor_org", 42),
    ("grand_total", "3000"),
    ("grand_total", True),
    ("items", {}),
])
def test_reference_rejects_incorrect_types(field, value):
    from models_v2 import StroybatReference

    with pytest.raises(ValidationError):
        StroybatReference.model_validate({**copy.deepcopy(REFERENCE), field: value})


@pytest.mark.parametrize(("field", "value"), [
    ("code", 42), ("name", 42), ("quantity", "2"), ("price", True), ("total", "3000"),
])
def test_reference_item_rejects_incorrect_types(field, value):
    from models_v2 import StroybatReference

    with pytest.raises(ValidationError):
        StroybatReference.model_validate({**copy.deepcopy(REFERENCE), "items": [{field: value}]})


@pytest.mark.parametrize("legacy_field", ["engineer_name", "executor_name", "expected_works"])
def test_reference_rejects_legacy_aliases(legacy_field):
    from models_v2 import StroybatReference

    with pytest.raises(ValidationError):
        StroybatReference.model_validate({**copy.deepcopy(REFERENCE), legacy_field: "legacy"})


@pytest.mark.parametrize("key", ["file_key", "source_photo_id", "number", "document_type", "document_subtype"])
def test_page_metadata_requires_identifiers_types_and_number(key):
    from models_v2 import PageMeta

    page = {
        "file_key": "page_1", "source_photo_id": "photo-1", "number": 1,
        "document_type": "act", "document_subtype": "form15",
    }
    page.pop(key)
    with pytest.raises(ValidationError):
        PageMeta.model_validate(page)


def test_page_metadata_accepts_nullable_side_and_required():
    from models_v2 import PageMeta

    page = PageMeta.model_validate({
        "file_key": "page_1", "source_photo_id": "photo-1", "replaces_photo_id": "photo-old",
        "number": 1, "document_type": "act", "document_subtype": "form15",
        "side": None, "required": None,
    })
    assert page.side is None and page.required is None
    assert page.replaces_photo_id == "photo-old"


def test_multipart_accepts_nullable_side_and_returns_unknown_source(v2_env):
    state, client, _, _ = v2_env
    response = _post(client, wait=False, page_overrides={2: {"side": None, "required": None}})
    body = response.json()
    assert response.status_code == 202, body
    assert body["pages"][1]["side"] is None
    assert body["pages"][1]["detected_side"] is None
    assert body["pages"][1]["side_source"] == "unknown"
    assert state["jobs"]["req-1"]["request_data"]["pages"][1]["required"] is None


@pytest.mark.parametrize(("field", "value"), [
    ("file_key", "bad key"), ("source_photo_id", "bad id"), ("replaces_photo_id", "bad id"),
    ("number", "1"), ("number", True), ("document_type", ""), ("document_subtype", ""),
    ("side", "unknown"), ("required", "true"), ("unknown", "value"),
])
def test_page_metadata_rejects_incorrect_values(field, value):
    from models_v2 import PageMeta

    page = {
        "file_key": "page_1", "source_photo_id": "photo-1", "number": 1,
        "document_type": "act", "document_subtype": "form15", "side": "front",
    }
    with pytest.raises(ValidationError):
        PageMeta.model_validate({**page, field: value})


@pytest.mark.parametrize(("override", "code"), [
    ({"request_id": "bad id"}, "INVALID_REQUEST"),
    ({"engineer_id": None}, "INVALID_REQUEST"),
    ({"engineer_id": "  "}, "INVALID_REQUEST"),
    ({"act_number": None}, "INVALID_REQUEST"),
    ({"act_number": ""}, "INVALID_REQUEST"),
    ({"task_type": None}, "INVALID_REQUEST"),
    ({"task_type": "0"}, "INVALID_REQUEST"),
    ({"task_type": "5"}, "INVALID_REQUEST"),
    ({"task_type": "2.0"}, "INVALID_REQUEST"),
    ({"act_type": "service_acceptance"}, "INVALID_REQUEST"),
    ({"act_type": ""}, "INVALID_REQUEST"),
    ({"replaces_request_id": "bad id"}, "INVALID_REQUEST"),
    ({"pages": None}, "INVALID_PAGE_SET"),
    ({"stroybat_data": None}, "INVALID_STROYBAT_DATA"),
    ({"stroybat_data": ""}, "INVALID_STROYBAT_DATA"),
])
def test_multipart_rejects_missing_or_invalid_requisites(v2_env, override, code):
    _, client, _, _ = v2_env
    response = _post(client, data_overrides=override)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == code
    assert response.json()["job_status"] is None


def test_reference_act_number_must_match_request(v2_env):
    _, client, _, _ = v2_env
    response = _post(client, reference={"act_number": "Другой-номер"})
    body = response.json()
    assert response.status_code == 400 and body["error"]["code"] == "INVALID_STROYBAT_DATA"
    assert body["request_id"] == "req-1" and body["engineer_id"] == "eng-1"
    assert body["act_number"] == ACT_NUMBER and body["task_type"] == 2


def test_task_type_and_replacement_request_are_immutable(v2_env):
    _, client, _, _ = v2_env
    assert _post(client).status_code == 200
    changed_task = _post(client, data_overrides={"task_type": "3"})
    assert changed_task.status_code == 409
    assert changed_task.json()["error"]["code"] == "REQUEST_ID_CONFLICT"

    assert _post(client, request_id="req-2").status_code == 200
    changed_replacement = _post(client, request_id="req-2",
                                data_overrides={"replaces_request_id": "previous-request"})
    assert changed_replacement.status_code == 409
    assert changed_replacement.json()["error"]["code"] == "REQUEST_ID_CONFLICT"


@pytest.mark.parametrize("reason", ["INVALID_IMAGE", "INVALID_IMAGE_TYPE", "IMAGE_TOO_COMPLEX"])
def test_page_error_contains_source_photo_id(v2_env, reason):
    state, client, router, _ = v2_env

    def invalid_image(content):
        raise ValueError(reason)

    state["monkeypatch"].setattr(router, "_validate_image", invalid_image)
    response = _post(client)
    body = response.json()
    assert response.status_code == 415 and body["error"]["code"] == reason
    assert body["error"]["page_number"] == 1
    assert body["error"]["source_photo_id"] == "photo-1"
    assert body["error"]["side"] == "front"
    assert body["task_type"] == 2 and body["act_number"] == ACT_NUMBER


def test_page_over_size_limit_returns_413_with_page_context(v2_env):
    state, client, router, _ = v2_env
    router.MAX_IMAGE_BYTES = 16
    response = _post(client, wait=False)
    body = response.json()
    assert response.status_code == 413 and body["error"]["code"] == "PAGE_TOO_LARGE"
    assert body["error"]["page_number"] == 1
    assert body["error"]["source_photo_id"] == "photo-1"
    assert state["jobs"] == {} and state["calls"] == []


def test_request_over_total_limit_returns_413_before_processing(v2_env):
    state, client, router, _ = v2_env
    router.MAX_TOTAL_BYTES = 1
    response = _post(client, wait=False)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert state["jobs"] == {} and state["calls"] == []


def test_openapi_multipart_contains_required_v2_requisites(v2_env):
    _, client, _, _ = v2_env
    from openapi_v2 import get_v2_openapi

    document = get_v2_openapi(client.app)
    schema = document["components"]["schemas"]["ProcessActMultipart"]
    assert set(schema["required"]) == {
        "request_id", "engineer_id", "act_number", "task_type", "pages", "files", "stroybat_data",
    }
    assert schema["properties"]["files"] == {
        "type": "array",
        "minItems": 1,
        "maxItems": 10,
        "items": {"type": "string", "format": "binary"},
        "description": "Повторяемые JPEG, PNG или WebP; files[i] соответствует pages[i], всего от 1 до 10 файлов.",
    }
    assert schema["additionalProperties"] is False
    assert "contentMediaType" not in schema["properties"]["pages"]
    assert "contentMediaType" not in schema["properties"]["stroybat_data"]
    assert document["servers"] == [{"url": "/", "description": "Текущий адрес сервиса распознавания (по умолчанию HTTPS)"}]
    assert document["components"]["schemas"]["TaskType"]["enum"] == [1, 2, 3, 4]
    assert "replaces_request_id" in schema["properties"]


def test_openapi_matches_reference_and_is_served_by_read_only_endpoint(v2_env):
    state, client, _, _ = v2_env
    from fastapi.openapi.models import OpenAPI
    from openapi_v2 import get_v2_openapi

    reference_path = Path(__file__).resolve().parents[3] / "docs" / "stroybat_api_v2.openapi.yaml"
    expected = yaml.safe_load(reference_path.read_text(encoding="utf-8"))

    response = client.get("/v2/openapi.json")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == expected == get_v2_openapi(client.app)
    OpenAPI.model_validate(response.json())
    assert set(response.json()["paths"]) == {
        "/v2/process-act", "/v2/process-act/{request_id}", "/v2/docs", "/v2/openapi.json",
    }
    assert set(response.json()["webhooks"]) == {"job.completed", "job.failed", "verification.completed"}
    assert len(response.json()["components"]["schemas"]) == 23
    assert state["jobs"] == {} and state["calls"] == []


def test_openapi_documents_every_schema_and_field(v2_env):
    _, client, _, _ = v2_env
    document = client.get("/v2/openapi.json").json()
    schemas = document["components"]["schemas"]
    assert len(schemas) == 23
    for name, schema in schemas.items():
        assert schema.get("description"), name
        for field, definition in schema.get("properties", {}).items():
            assert definition.get("description"), f"{name}.{field}"
    assert schemas["StroybatData"]["example"]["schema"] == "stroybat_reference_v1"
    assert schemas["WebhookEvent"]["example"]["event_type"] == "job.completed"
    assert "## Основной сценарий" in document["info"]["description"]
    assert all(operation["post"].get("description") for operation in document["webhooks"].values())


def test_rapidoc_is_public_read_only_offline_and_does_not_expose_configured_secret(v2_env):
    state, client, router, _ = v2_env
    import router_stroybat

    secret = "synthetic-secret-not-for-publication"
    state["monkeypatch"].setattr(router_stroybat, "REQUIRE_API_KEY", True)
    state["monkeypatch"].setattr(router_stroybat, "API_KEY", secret)

    docs = client.get("/v2/docs")
    asset = client.get("/v2/docs/rapidoc-15.0.0.min.js")
    schema = client.get("/v2/openapi.json")

    assert docs.status_code == 200 and docs.headers["content-type"].startswith("text/html")
    assert '<rapi-doc' in docs.text and 'spec-url="/v2/openapi.json"' in docs.text
    for attribute in (
        'render-style="focused"', 'schema-style="tree"', 'schema-expand-level="3"',
        'schema-description-expanded="true"', 'show-components="true"', 'allow-search="true"',
        'allow-advanced-search="true"', 'default-schema-tab="schema"', 'show-curl-before-try="true"',
        'allow-try="true"', 'allow-authentication="true"', 'persist-auth="false"',
        'allow-spec-url-load="false"', 'allow-spec-file-load="false"', 'nav-item-overflow="wrap"',
    ):
        assert attribute in docs.text
    assert "https://" not in docs.text and "swagger-ui" not in docs.text
    assert asset.status_code == 200 and asset.content == router.RAPIDOC_JS.read_bytes()
    expected_sha256 = router.RAPIDOC_JS.with_suffix(router.RAPIDOC_JS.suffix + ".sha256")
    assert hashlib.sha256(asset.content).hexdigest() == expected_sha256.read_text().split()[0]
    assert asset.headers["content-type"].startswith("text/javascript")
    assert "immutable" in asset.headers["cache-control"]
    assert schema.status_code == 200
    assert secret not in docs.text and secret not in schema.text
    assert state["jobs"] == {} and state["calls"] == []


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
    retry = _post(client, wait=False)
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
    response = _post(client, reference={"act_number": ACT_NUMBER, "client": "ООО Другой"})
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
        "payload": {
            "event_id": "event-1", "event_type": "job.completed", "request_id": "req-1",
            "status_url": "/v2/process-act/req-1", "job_status": "COMPLETED",
            "verification_status": "ACCEPTED",
        },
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
    payload = json.loads(body)
    assert set(payload) == {
        "event_id", "event_type", "request_id", "status_url", "job_status",
        "verification_status", "occurred_at",
    }
    assert payload["event_id"] == headers["X-Act-Event-Id"]
    assert "recognized_data" not in payload and "image" not in payload



def test_background_worker_processes_claimed_job_once(v2_env, monkeypatch):
    import asyncio

    state, client, _, service = v2_env
    assert _post(client, wait=False).status_code == 202

    async def no_stale(seconds):
        return 0

    async def no_webhooks():
        return None

    monkeypatch.setattr(service, "requeue_stale_v2_jobs", no_stale)
    monkeypatch.setattr(service, "deliver_webhooks", no_webhooks)

    async def scenario():
        stop = asyncio.Event()
        worker = asyncio.create_task(service.run_worker(stop))
        for _ in range(100):
            if state["jobs"]["req-1"]["job_status"] == "COMPLETED":
                break
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.wait_for(worker, timeout=1)

    asyncio.run(scenario())
    assert state["jobs"]["req-1"]["job_status"] == "COMPLETED"
    assert state["jobs"]["req-1"]["attempt_count"] == 1
    assert [call["side"] for call in state["calls"]] == ["front", "back"]
    assert [(item["kind"], item["attempt"]) for item in state["reviews"]] == [("automatic", 1)]


def test_wait_for_existing_queued_job_uses_same_lifecycle(v2_env):
    state, client, _, _ = v2_env
    assert _post(client, wait=False).status_code == 202
    response = _post(client, wait=True)
    assert response.status_code == 200 and response.json()["job_status"] == "COMPLETED"
    assert [call["side"] for call in state["calls"]] == ["front", "back"]
    assert len(state["reviews"]) == 1


def test_failed_retry_with_wait_reaches_terminal_status(v2_env):
    state, client, _, service = v2_env
    original_recognize = service.recognize_page
    failed = False

    async def fail_back_once(path, act_type, reference, side):
        nonlocal failed
        if side == "back" and not failed:
            failed = True
            await original_recognize(path, act_type, reference, side)
            raise RuntimeError("model down")
        return await original_recognize(path, act_type, reference, side)

    state["monkeypatch"].setattr(service, "recognize_page", fail_back_once)
    failed_response = _post(client)
    assert failed_response.status_code == 503 and failed_response.headers["Retry-After"] == "60"
    retry = _post(client, wait=True)
    assert retry.status_code == 200 and retry.json()["job_status"] == "COMPLETED"
    assert [call["side"] for call in state["calls"]] == ["front", "back", "back"]


def test_queue_limit_rejects_new_job_with_retry_after(v2_env):
    state, client, router, _ = v2_env
    router.QUEUE_LIMIT = 1
    assert _post(client, wait=False).status_code == 202
    response = _post(client, request_id="req-2", wait=False)
    assert response.status_code == 429
    assert response.json()["error"] == {
        "code": "QUEUE_FULL",
        "message": "Очередь переполнена; повторите запрос позже",
        "retryable": True,
        "page_number": None,
        "source_photo_id": None,
        "side": None,
    }
    assert response.headers["Retry-After"] == "60"
    assert "req-2" not in state["jobs"]


def test_failed_retry_obeys_queue_limit(v2_env):
    state, client, router, _ = v2_env
    assert _post(client, wait=False).status_code == 202
    assert _post(client, request_id="req-2", wait=False).status_code == 202
    state["jobs"]["req-2"]["job_status"] = "FAILED"
    router.QUEUE_LIMIT = 1
    response = _post(client, request_id="req-2", wait=False)
    assert response.status_code == 429 and response.json()["error"]["code"] == "QUEUE_FULL"
    assert state["jobs"]["req-2"]["job_status"] == "FAILED"


def test_reverify_has_priority_over_full_model_queue(v2_env):
    state, client, router, _ = v2_env
    assert _post(client).status_code == 200
    calls = len(state["calls"])
    router.QUEUE_LIMIT = 0
    assert _post(client, request_id="req-2", wait=False).status_code == 429
    response = _post(client, reference={"client": "ООО Другой"})
    assert response.status_code == 422 and response.json()["job_status"] == "COMPLETED"
    assert len(state["calls"]) == calls


def test_worker_shutdown_cancels_and_requeues_active_attempt(v2_env, monkeypatch):
    import asyncio

    state, client, _, service = v2_env
    assert _post(client, wait=False).status_code == 202

    async def no_stale(seconds):
        return 0

    async def no_webhooks():
        return None

    async def blocked_recognize(path, act_type, reference, side):
        state["calls"].append({"side": side})
        await asyncio.Event().wait()

    monkeypatch.setattr(service, "requeue_stale_v2_jobs", no_stale)
    monkeypatch.setattr(service, "deliver_webhooks", no_webhooks)
    monkeypatch.setattr(service, "recognize_page", blocked_recognize)

    async def scenario():
        stop = asyncio.Event()
        worker = asyncio.create_task(service.run_worker(stop))
        for _ in range(100):
            if state["calls"]:
                break
            await asyncio.sleep(0.01)
        assert state["jobs"]["req-1"]["job_status"] == "PROCESSING"
        stop.set()
        await asyncio.wait_for(worker, timeout=1)

    asyncio.run(scenario())
    job = state["jobs"]["req-1"]
    assert job["job_status"] == "QUEUED" and job["retry_count"] == 1
    assert job["attempt_count"] == 1 and state["reviews"] == []



def test_wait_timeout_does_not_cancel_processing(v2_env):
    import asyncio

    state, client, _, service = v2_env
    assert _post(client, wait=False).status_code == 202
    original_recognize = service.recognize_page

    async def slow_recognize(*args):
        await asyncio.sleep(0.05)
        return await original_recognize(*args)

    state["monkeypatch"].setattr(service, "recognize_page", slow_recognize)

    async def scenario():
        task = service.schedule_job("req-1")
        job = await service.wait_for_job("req-1", 0, task)
        assert job["job_status"] == "PROCESSING" and not task.done()
        await task
        assert (await service.get_v2_job("req-1"))["job_status"] == "COMPLETED"

    asyncio.run(scenario())
    assert len(state["reviews"]) == 1


def test_database_error_during_submission_is_safe_and_retryable(v2_env):
    state, client, router, _ = v2_env

    async def unavailable(*args, **kwargs):
        raise RuntimeError("synthetic database outage")

    state["monkeypatch"].setattr(router, "create_v2_job", unavailable)
    response = _post(client, wait=False)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "DB_UNAVAILABLE"
    assert response.json()["error"]["retryable"] is True
    assert response.headers["Retry-After"] == "60"



def test_database_error_during_reverify_returns_503(v2_env):
    state, client, _, service = v2_env
    assert _post(client).status_code == 200

    async def unavailable(*args):
        raise RuntimeError("synthetic database outage")

    state["monkeypatch"].setattr(service, "reverify_job", unavailable)
    response = _post(client, reference={"client": "ООО Другой"})
    assert response.status_code == 503 and response.json()["error"]["code"] == "DB_UNAVAILABLE"
    assert response.headers["Retry-After"] == "60"



def test_webhook_without_url_is_disabled_without_http(v2_env, monkeypatch):
    import asyncio

    _, _, _, service = v2_env
    monkeypatch.delenv("STROYBAT_WEBHOOK_URL", raising=False)
    monkeypatch.setenv("STROYBAT_WEBHOOK_SECRET", "test-secret")
    disabled = []

    async def events():
        return [{"event_id": "event-1", "attempts": 0, "payload": {}}]

    async def disable():
        disabled.append(True)

    class ForbiddenClient:
        def __init__(self, **kwargs):
            raise AssertionError("HTTP client must not be created")

    monkeypatch.setattr(service, "get_pending_webhook_events", events)
    monkeypatch.setattr(service, "disable_pending_webhooks", disable)
    monkeypatch.setattr(service.httpx, "AsyncClient", ForbiddenClient)
    asyncio.run(service.deliver_webhooks())
    assert disabled == [True]


def test_webhook_with_url_but_without_secret_never_calls_http(v2_env, monkeypatch):
    import asyncio

    _, _, _, service = v2_env
    monkeypatch.setenv("STROYBAT_WEBHOOK_URL", "https://receiver.example/hook")
    monkeypatch.delenv("STROYBAT_WEBHOOK_SECRET", raising=False)
    retries = []

    async def events():
        return [{"event_id": "event-1", "attempts": 2, "payload": {}}]

    async def retry(event_id, attempts, error):
        retries.append((event_id, attempts, error))

    class ForbiddenClient:
        def __init__(self, **kwargs):
            raise AssertionError("HTTP client must not be created")

    monkeypatch.setattr(service, "get_pending_webhook_events", events)
    monkeypatch.setattr(service, "mark_webhook_retry", retry)
    monkeypatch.setattr(service.httpx, "AsyncClient", ForbiddenClient)
    asyncio.run(service.deliver_webhooks())
    assert retries == [("event-1", 3, "STROYBAT_WEBHOOK_SECRET is not configured")]


def test_webhook_http_and_network_errors_are_retryable(v2_env, monkeypatch):
    import asyncio
    import httpx

    _, _, _, service = v2_env
    monkeypatch.setenv("STROYBAT_WEBHOOK_URL", "https://receiver.example/hook")
    monkeypatch.setenv("STROYBAT_WEBHOOK_SECRET", "test-secret")
    retries = []
    delivered = []
    events = [
        {"event_id": "event-http", "attempts": 0, "occurred_at": datetime.now(timezone.utc),
         "payload": {"event_id": "event-http"}},
        {"event_id": "event-network", "attempts": 4, "occurred_at": datetime.now(timezone.utc),
         "payload": {"event_id": "event-network"}},
    ]

    class Response:
        status_code = 503

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, content, headers):
            if headers["X-Act-Event-Id"] == "event-network":
                raise httpx.ConnectError("synthetic network error")
            return Response()

    async def pending():
        return events

    async def retry(event_id, attempts, error):
        retries.append((event_id, attempts, error))

    async def mark(event_id):
        delivered.append(event_id)

    monkeypatch.setattr(service, "get_pending_webhook_events", pending)
    monkeypatch.setattr(service, "mark_webhook_retry", retry)
    monkeypatch.setattr(service, "mark_webhook_delivered", mark)
    monkeypatch.setattr(service.httpx, "AsyncClient", Client)
    asyncio.run(service.deliver_webhooks())
    assert [(item[0], item[1]) for item in retries] == [("event-http", 1), ("event-network", 5)]
    assert retries[0][2] == "HTTP 503" and "synthetic network error" in retries[1][2]
    assert delivered == []
