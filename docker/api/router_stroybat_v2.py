from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from database import count_v2_queued, create_v2_job, get_v2_job, get_v2_pages, requeue_v2_job
from models_v2 import PageMeta, ProcessActResponse, StroybatReference
from router_stroybat import (
    MAX_IMAGE_BYTES,
    REQUEST_ID_RE,
    _check_api_key,
    _validate_image,
)
from services import act_v2_service as service

router = APIRouter()
STATIC_DIR = Path(os.getenv("STATIC_DIR", "/app/static/acts"))
MAX_PAGES = int(os.getenv("API_V2_MAX_PAGES", "10"))
MAX_TOTAL_BYTES = int(os.getenv("API_V2_MAX_TOTAL_MB", "100")) * 1024 * 1024
QUEUE_LIMIT = int(os.getenv("API_V2_QUEUE_LIMIT", "1000"))
RESULT_TTL_HOURS = int(os.getenv("API_V2_RESULT_TTL_HOURS", "48"))
WAIT_TIMEOUT = float(os.getenv("API_V2_WAIT_TIMEOUT", "100"))
REQUIRE_BACK = os.getenv("API_V2_REQUIRE_BACK", "false").lower() == "true"

_OPENAPI_REQUEST = {
    "required": True,
    "content": {"multipart/form-data": {"schema": {
        "type": "object",
        "required": ["request_id", "engineer_id", "act_number", "pages"],
        "properties": {
            "request_id": {"type": "string"},
            "engineer_id": {"type": "string"},
            "act_number": {"type": "string"},
            "act_type": {"type": "string", "enum": ["service_order"]},
            "stroybat_data": {"type": "string", "description": "JSON-объект stroybat_reference_v1"},
            "pages": {"type": "string", "description": "JSON-массив PageMeta; file_key задаёт имя multipart-части файла"},
        },
    }}},
}


def _error(request_id: str | None, http_status: int, code: str, message: str,
           retryable: bool = False, page: dict | None = None) -> JSONResponse:
    body = ProcessActResponse(
        request_id=request_id,
        job_status=None,
        verification_status=None,
        error={
            "code": code,
            "message": message,
            "retryable": retryable,
            "page_number": page.get("number") if page else None,
            "side": page.get("side") if page else None,
        },
    )
    headers = {"Retry-After": "60"} if retryable else None
    return JSONResponse(status_code=http_status, content=body.model_dump(mode="json"), headers=headers)


def _response(job: dict, pages: list[dict], http_status: int | None = None) -> JSONResponse:
    payload = service.response_payload(job, pages)
    body = ProcessActResponse.model_validate(payload)
    if http_status is None:
        if job["job_status"] == "FAILED":
            http_status = 503
        elif job["job_status"] != "COMPLETED":
            http_status = 202
        else:
            http_status = {"ACCEPTED": 200, "PENDING_REVIEW": 202, "REJECTED": 422}.get(
                job.get("verification_status"), 200
            )
    headers = ({"Retry-After": "2", "Location": f"/v2/process-act/{job['request_id']}"}
               if http_status == 202 and job["job_status"] != "COMPLETED" else None)
    if job["job_status"] == "FAILED":
        headers = {"Retry-After": "60"}
    return JSONResponse(status_code=http_status, content=body.model_dump(mode="json"), headers=headers)


def _validate_pages(raw: str) -> list[dict]:
    try:
        data = json.loads(raw)
        models = [PageMeta.model_validate(item) for item in data] if isinstance(data, list) else []
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise ValueError("INVALID_PAGE_SET") from exc
    if not models or len(models) > MAX_PAGES:
        raise ValueError("INVALID_PAGE_SET")
    pages = [{**model.model_dump(), "page_number": model.number} for model in models]
    if [page["number"] for page in pages] != list(range(1, len(pages) + 1)):
        raise ValueError("INVALID_PAGE_SET")
    if len({page["file_key"] for page in pages}) != len(pages):
        raise ValueError("INVALID_PAGE_SET")
    if pages[0]["side"] != "front" or sum(page["side"] == "front" for page in pages) != 1:
        raise ValueError("INVALID_PAGE_SET")
    if sum(page["side"] == "back" for page in pages) > 1:
        raise ValueError("INVALID_PAGE_SET")
    if any(page["side"] == "back" for page in pages[:-1]):
        raise ValueError("INVALID_PAGE_SET")
    if REQUIRE_BACK and not any(page["side"] == "back" for page in pages):
        raise ValueError("MISSING_REQUIRED_PAGE")
    return pages


def _immutable_request(request: dict) -> dict:
    return {key: request.get(key) for key in ("engineer_id", "act_number", "act_type")}


def _is_expired(job: dict) -> bool:
    expires_at = job.get("expires_at")
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < datetime.now(timezone.utc)


async def _existing_job_response(job: dict, request_data: dict, doc_hash: str, reference_hash: str | None):
    if job["document_hash"] != doc_hash or _immutable_request(job["request_data"]) != _immutable_request(request_data):
        return _error(job["request_id"], 409, "REQUEST_ID_CONFLICT",
                      "request_id уже использован для другого документа или реквизитов")
    if _is_expired(job):
        return _error(job["request_id"], 410, "RESULT_EXPIRED", "Срок доступности результата истёк")
    if job["reference_hash"] != reference_hash:
        if (job.get("result") or {}).get("review_status"):
            return _error(job["request_id"], 409, "REVIEW_ALREADY_COMPLETED",
                          "Ручная проверка завершена; для изменения результата используйте новый request_id")
        if job["job_status"] != "COMPLETED":
            return _error(job["request_id"], 409, "REQUEST_NOT_READY",
                          "Сохранённые чтения ещё не готовы; повторите сверку после завершения задания", True)
        try:
            await service.reverify_job(job["request_id"], request_data["stroybat_data"], reference_hash)
        except RuntimeError:
            return _error(job["request_id"], 409, "REQUEST_NOT_READY",
                          "Сохранённые чтения недоступны для повторной сверки", True)
    elif job["job_status"] == "FAILED":
        await requeue_v2_job(job["request_id"])
    fresh = await get_v2_job(job["request_id"])
    return _response(fresh, await get_v2_pages(job["request_id"]))


@router.post(
    "/v2/process-act",
    response_model=ProcessActResponse,
    openapi_extra={"requestBody": _OPENAPI_REQUEST},
)
async def process_act_v2(
    request: Request,
    wait: bool = Query(False),
    authorization: str | None = Header(None, alias="Authorization"),
):
    if not _check_api_key(authorization):
        return _error(None, 401, "UNAUTHORIZED", "Неверный API-ключ")
    declared_size = request.headers.get("content-length")
    if declared_size and declared_size.isdigit() and int(declared_size) > MAX_TOTAL_BYTES:
        return _error(None, 413, "REQUEST_TOO_LARGE", "Суммарный размер запроса превышает допустимый")
    try:
        form = await request.form()
    except Exception:
        return _error(None, 400, "INVALID_REQUEST", "Некорректный multipart/form-data запрос")
    request_id = str(form.get("request_id") or "")
    if not REQUEST_ID_RE.match(request_id):
        return _error(request_id or None, 400, "INVALID_REQUEST", "Некорректный request_id")
    act_type = str(form.get("act_type") or "service_order")
    if act_type != "service_order":
        return _error(request_id, 400, "INVALID_REQUEST", "Неподдерживаемый act_type")
    try:
        pages = _validate_pages(str(form.get("pages") or ""))
    except ValueError as exc:
        code = str(exc)
        return _error(request_id, 400, code, "Некорректный или неполный набор страниц")
    raw_reference = form.get("stroybat_data")
    stroybat_data = None
    if raw_reference not in (None, ""):
        try:
            parsed = json.loads(str(raw_reference))
            reference = StroybatReference.model_validate(parsed)
            stroybat_data = reference.model_dump(by_alias=True)
        except (json.JSONDecodeError, ValidationError, TypeError):
            return _error(request_id, 400, "INVALID_STROYBAT_DATA",
                          "stroybat_data должен быть JSON-объектом со schema=stroybat_reference_v1")
    request_data = {
        "engineer_id": str(form.get("engineer_id") or ""),
        "act_number": str(form.get("act_number") or ""),
        "act_type": act_type,
        "stroybat_data": stroybat_data,
    }
    if form.get("engineer_id") is None or form.get("act_number") is None:
        return _error(request_id, 400, "INVALID_REQUEST", "Поля engineer_id и act_number обязательны")

    files = {key: value for key, value in form.multi_items() if isinstance(value, UploadFile)}
    if set(files) != {page["file_key"] for page in pages}:
        return _error(request_id, 400, "INVALID_PAGE_SET", "Файлы не соответствуют file_key в pages")
    total_size = 0
    hashes = set()
    written = []
    try:
        for page in pages:
            upload = files[page["file_key"]]
            content = await upload.read(MAX_IMAGE_BYTES + 1)
            if len(content) > MAX_IMAGE_BYTES:
                return _error(request_id, 413, "PAGE_TOO_LARGE", "Страница превышает 20 МБ", page=page)
            total_size += len(content)
            if total_size > MAX_TOTAL_BYTES:
                return _error(request_id, 413, "REQUEST_TOO_LARGE", "Суммарный размер файлов превышает допустимый")
            try:
                ext = await asyncio.to_thread(_validate_image, content)
            except ValueError as exc:
                code = str(exc) if str(exc) in ("IMAGE_TOO_COMPLEX", "INVALID_IMAGE_TYPE") else "INVALID_IMAGE"
                return _error(request_id, 415, code, "Файл страницы не является допустимым изображением", page=page)
            digest = hashlib.sha256(content).hexdigest()
            if digest in hashes:
                return _error(request_id, 400, "INVALID_PAGE_SET", "В документе есть повторяющиеся страницы", page=page)
            hashes.add(digest)
            page["sha256"] = digest
            page["content"] = content
            page["ext"] = ext
        doc_hash = service.document_hash(pages)
        reference_hash = service.canonical_hash(stroybat_data) if stroybat_data is not None else None
        existing = await get_v2_job(request_id)
        if existing:
            return await _existing_job_response(existing, request_data, doc_hash, reference_hash)
        if await count_v2_queued() >= QUEUE_LIMIT:
            return _error(request_id, 429, "QUEUE_FULL", "Очередь переполнена; повторите запрос позже", True)
        STATIC_DIR.mkdir(parents=True, exist_ok=True)
        for page in pages:
            path = STATIC_DIR / f"v2_{uuid.uuid4().hex}_{page['number']}.{page.pop('ext')}"
            content = page.pop("content")
            await asyncio.to_thread(path.write_bytes, content)
            page["image_path"] = str(path)
            written.append(path)
        created = await create_v2_job({
            "request_id": request_id,
            "document_hash": doc_hash,
            "reference_hash": reference_hash,
            "request_data": request_data,
            "result_ttl_hours": RESULT_TTL_HOURS,
        }, pages)
        if not created:
            for path in written:
                path.unlink(missing_ok=True)
            existing = await get_v2_job(request_id)
            return await _existing_job_response(existing, request_data, doc_hash, reference_hash)
    except RuntimeError:
        for path in written:
            path.unlink(missing_ok=True)
        return _error(request_id, 503, "DB_UNAVAILABLE", "База данных временно недоступна", True)
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        raise

    job = await get_v2_job(request_id)
    if wait:
        task = asyncio.create_task(service.process_job(request_id))
        done, _ = await asyncio.wait({task}, timeout=WAIT_TIMEOUT)
        if done:
            await task
            job = await get_v2_job(request_id)
    return _response(job, await get_v2_pages(request_id))


@router.get("/v2/process-act/{request_id}", response_model=ProcessActResponse)
async def get_process_act_v2(request_id: str, authorization: str | None = Header(None, alias="Authorization")):
    if not _check_api_key(authorization):
        return _error(None, 401, "UNAUTHORIZED", "Неверный API-ключ")
    if not REQUEST_ID_RE.match(request_id):
        return _error(request_id, 404, "REQUEST_NOT_FOUND", "Задание не найдено")
    try:
        job = await get_v2_job(request_id)
        if job is None:
            return _error(request_id, 404, "REQUEST_NOT_FOUND", "Задание не найдено")
        if _is_expired(job):
            return _error(request_id, 410, "RESULT_EXPIRED", "Срок доступности результата истёк")
        return _response(job, await get_v2_pages(request_id), http_status=200)
    except RuntimeError:
        return _error(request_id, 503, "DB_UNAVAILABLE", "База данных временно недоступна", True)
