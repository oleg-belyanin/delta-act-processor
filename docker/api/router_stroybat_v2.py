from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from database import QueueFullError, create_v2_job, get_v2_job, get_v2_pages, requeue_v2_job
from models_v2 import PageMeta, ProcessActResponse, StroybatReference
from openapi_v2 import get_v2_openapi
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
RESULT_TTL_MONTHS = int(os.getenv("API_V2_RESULT_TTL_MONTHS", "3"))
WAIT_TIMEOUT = float(os.getenv("API_V2_WAIT_TIMEOUT", "100"))
REQUIRE_BACK = os.getenv("API_V2_REQUIRE_BACK", "false").lower() == "true"
RAPIDOC_JS = Path(__file__).resolve().parent / "rapidoc" / "rapidoc-15.0.0.min.js"

_RAPIDOC_HTML = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>API интеграции со Стройбатом v2 — RapiDoc</title>
  <script type="module" src="/v2/docs/rapidoc-15.0.0.min.js"></script>
  <style>body { margin: 0; } rapi-doc { height: 100vh; }</style>
</head>
<body>
  <rapi-doc
    spec-url="/v2/openapi.json"
    render-style="focused"
    layout="column"
    theme="cobalt"
    color-scheme="light"
    show-header="false"
    show-method-in-nav-bar="as-colored-block"
    nav-item-overflow="wrap"
    show-components="true"
    allow-search="true"
    allow-advanced-search="true"
    schema-style="tree"
    schema-expand-level="3"
    schema-description-expanded="true"
    allow-schema-description-expand-toggle="true"
    default-schema-tab="schema"
    fill-request-fields-with-example="true"
    show-curl-before-try="true"
    allow-try="true"
    allow-authentication="true"
    allow-server-selection="false"
    persist-auth="false"
    allow-spec-url-load="false"
    allow-spec-file-load="false"
  ></rapi-doc>
</body>
</html>
"""

_OPENAPI_REQUEST = {
    "required": True,
    "content": {"multipart/form-data": {
        "schema": {"$ref": "#/components/schemas/ProcessActMultipart"},
        "encoding": {
            "pages": {"contentType": "application/json"},
            "stroybat_data": {"contentType": "application/json"},
        },
    }},
}


def _form_text(form, key: str) -> str | None:
    value = form.get(key)
    return value if isinstance(value, str) else None


def _valid_identifier(value: str | None) -> str | None:
    return value if value and REQUEST_ID_RE.fullmatch(value) else None


def _parse_task_type(value: str | None) -> int | None:
    return int(value) if value in ("1", "2", "3", "4") else None


def _error(request_id: str | None, http_status: int, code: str, message: str,
           retryable: bool = False, page: dict | None = None,
           request_data: dict | None = None) -> JSONResponse:
    context = request_data or {}
    body = ProcessActResponse(
        contract_version="2.0",
        request_id=_valid_identifier(request_id),
        engineer_id=context.get("engineer_id"),
        act_number=context.get("act_number"),
        task_type=context.get("task_type"),
        replaces_request_id=context.get("replaces_request_id"),
        job_status=None,
        verification_status=None,
        pages=[],
        result=None,
        error={
            "code": code,
            "message": message,
            "retryable": retryable,
            "page_number": page.get("number") if page else None,
            "source_photo_id": page.get("source_photo_id") if page else None,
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
    if len({page["source_photo_id"] for page in pages}) != len(pages):
        raise ValueError("INVALID_PAGE_SET")
    if REQUIRE_BACK and not any(page["side"] == "back" for page in pages):
        raise ValueError("MISSING_REQUIRED_PAGE")
    return pages


def _immutable_request(request: dict) -> dict:
    return {
        key: request.get(key)
        for key in ("engineer_id", "act_number", "task_type", "act_type", "replaces_request_id")
    }


def _is_expired(job: dict) -> bool:
    expires_at = job.get("expires_at")
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


async def _validate_replacement(request_id: str, request_data: dict, pages: list[dict]) -> JSONResponse | None:
    previous_id = request_data.get("replaces_request_id")
    replacements = [page for page in pages if page.get("replaces_photo_id")]
    if not previous_id:
        if replacements:
            return _error(request_id, 400, "INVALID_PAGE_SET",
                          "replaces_photo_id требует replaces_request_id", page=replacements[0],
                          request_data=request_data)
        return None
    if not replacements:
        return _error(request_id, 400, "INVALID_PAGE_SET",
                      "Замена требует replaces_photo_id хотя бы у одной страницы", request_data=request_data)
    previous = await get_v2_job(previous_id)
    if previous is None:
        return _error(request_id, 404, "REQUEST_NOT_FOUND", "Заменяемое задание не найдено",
                      request_data=request_data)
    if _is_expired(previous):
        return _error(request_id, 410, "RESULT_EXPIRED", "Срок доступности заменяемого результата истёк",
                      request_data=request_data)
    previous_request = previous.get("request_data") or {}
    identity_fields = ("act_number", "engineer_id", "task_type")
    if any(previous_request.get(field) != request_data.get(field) for field in identity_fields):
        return _error(request_id, 409, "REQUEST_ID_CONFLICT", "Замена ссылается на другую заявку",
                      request_data=request_data)
    if (previous.get("result") or {}).get("review_status"):
        return _error(request_id, 409, "REVIEW_ALREADY_COMPLETED",
                      "Ручная проверка заменяемого результата уже завершена", request_data=request_data)
    previous_pages = await get_v2_pages(previous_id)
    by_photo_id = {page.get("source_photo_id"): page for page in previous_pages}
    for page in replacements:
        old_photo_id = page["replaces_photo_id"]
        old_page = by_photo_id.get(old_photo_id)
        if old_page is None:
            return _error(request_id, 404, "PHOTO_NOT_FOUND", "Заменяемая фотография не найдена",
                          page=page, request_data=request_data)
        if page["source_photo_id"] == old_photo_id:
            return _error(request_id, 400, "INVALID_PAGE_SET",
                          "Новая фотография должна иметь новый source_photo_id", page=page,
                          request_data=request_data)
        inherited = ("document_type", "document_subtype", "side", "required")
        if any(page.get(field) != old_page.get(field) for field in inherited):
            return _error(request_id, 400, "INVALID_PAGE_SET",
                          "Тип, подтип, сторона и признак required должны наследоваться от заменяемой фотографии",
                          page=page, request_data=request_data)
        page["replaces_page_id"] = old_page["id"]
    if previous["job_status"] != "COMPLETED":
        return _error(request_id, 409, "REQUEST_NOT_READY",
                      "Сохранённые чтения заменяемого задания ещё не готовы", True, request_data=request_data)
    return None


async def _existing_job_response(job: dict, request_data: dict, doc_hash: str, reference_hash: str | None,
                                 wait: bool = False):
    if _is_expired(job):
        return _error(job["request_id"], 410, "RESULT_EXPIRED", "Срок доступности результата истёк",
                      request_data=request_data)
    if job["document_hash"] != doc_hash or _immutable_request(job["request_data"]) != _immutable_request(request_data):
        return _error(job["request_id"], 409, "REQUEST_ID_CONFLICT",
                      "request_id уже использован для другого документа или реквизитов", request_data=request_data)
    if job["reference_hash"] != reference_hash:
        if (job.get("result") or {}).get("review_status"):
            return _error(job["request_id"], 409, "REVIEW_ALREADY_COMPLETED",
                          "Ручная проверка завершена; для изменения результата используйте новый request_id",
                          request_data=request_data)
        if job["job_status"] != "COMPLETED":
            return _error(job["request_id"], 409, "REQUEST_NOT_READY",
                          "Сохранённые чтения ещё не готовы; повторите сверку после завершения задания", True,
                          request_data=request_data)
        try:
            await service.reverify_job(job["request_id"], request_data["stroybat_data"], reference_hash)
        except service.SavedReadingsNotReady:
            return _error(job["request_id"], 409, "REQUEST_NOT_READY",
                          "Сохранённые чтения недоступны для повторной сверки", True, request_data=request_data)
    elif job["job_status"] == "FAILED":
        await requeue_v2_job(job["request_id"], queue_limit=QUEUE_LIMIT)
    return await _current_job_response(job["request_id"], wait)


async def _current_job_response(request_id: str, wait: bool) -> JSONResponse:
    job = await get_v2_job(request_id)
    if wait and job["job_status"] not in ("COMPLETED", "FAILED"):
        task = service.schedule_job(request_id)
        job = await service.wait_for_job(request_id, WAIT_TIMEOUT, task)
    return _response(job, await get_v2_pages(request_id))


@router.post(
    "/v2/process-act",
    response_model=ProcessActResponse,
    tags=["Acts"],
    operation_id="processActV2",
    summary="Отправить фотографии акта на распознавание и сверку",
    description=(
        "Принимает одну или несколько фотографий Формы-15. Допускаются только лицевая сторона,\n"
        "только оборот, несколько изображений одной стороны и side=null.\n"
        "Файлы передаются повторяемым полем files; files[i] соответствует pages[i] в том же порядке."
    ),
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

    request_id = _form_text(form, "request_id") or ""
    engineer_id = _form_text(form, "engineer_id")
    act_number = _form_text(form, "act_number")
    task_type = _parse_task_type(_form_text(form, "task_type"))
    raw_replaces = form.get("replaces_request_id")
    replaces_request_id = _form_text(form, "replaces_request_id") or None
    raw_act_type = form.get("act_type")
    act_type = "service_order" if raw_act_type is None else _form_text(form, "act_type")
    request_data = {
        "engineer_id": engineer_id if engineer_id and engineer_id.strip() else None,
        "act_number": act_number if act_number and act_number.strip() else None,
        "task_type": task_type,
        "act_type": act_type,
        "replaces_request_id": _valid_identifier(replaces_request_id),
    }
    if not REQUEST_ID_RE.fullmatch(request_id):
        return _error(request_id or None, 400, "INVALID_REQUEST", "Некорректный request_id",
                      request_data=request_data)
    if request_data["engineer_id"] is None or request_data["act_number"] is None:
        return _error(request_id, 400, "INVALID_REQUEST",
                      "Поля engineer_id и act_number обязательны и не должны быть пустыми", request_data=request_data)
    if task_type is None:
        return _error(request_id, 400, "INVALID_REQUEST", "Поле task_type обязательно и принимает значения 1–4",
                      request_data=request_data)
    if not isinstance(raw_act_type, (str, type(None))) or act_type != "service_order":
        return _error(request_id, 400, "INVALID_REQUEST", "Неподдерживаемый act_type", request_data=request_data)
    if raw_replaces is not None and (
            not isinstance(raw_replaces, str)
            or replaces_request_id is not None and request_data["replaces_request_id"] is None
    ):
        return _error(request_id, 400, "INVALID_REQUEST", "Некорректный replaces_request_id",
                      request_data=request_data)
    try:
        pages = _validate_pages(_form_text(form, "pages") or "")
    except ValueError as exc:
        code = str(exc)
        return _error(request_id, 400, code, "Некорректный или неполный набор страниц", request_data=request_data)
    raw_reference = form.get("stroybat_data")
    if not isinstance(raw_reference, str) or not raw_reference.strip():
        return _error(request_id, 400, "INVALID_STROYBAT_DATA",
                      "Поле stroybat_data обязательно", request_data=request_data)
    try:
        parsed = json.loads(raw_reference)
        reference = StroybatReference.model_validate(parsed)
        stroybat_data = reference.model_dump(by_alias=True)
    except (json.JSONDecodeError, ValidationError, TypeError):
        return _error(request_id, 400, "INVALID_STROYBAT_DATA",
                      "stroybat_data должен быть JSON-объектом со schema=stroybat_reference_v1",
                      request_data=request_data)
    if stroybat_data["act_number"] != act_number:
        return _error(request_id, 400, "INVALID_STROYBAT_DATA",
                      "act_number в stroybat_data должен совпадать с верхнеуровневым act_number",
                      request_data=request_data)
    request_data["stroybat_data"] = stroybat_data
    request_data["pages"] = [{
        key: page.get(key) for key in (
            "file_key", "source_photo_id", "replaces_photo_id", "number",
            "document_type", "document_subtype", "side", "required",
        )
    } for page in pages]

    file_items = [(key, value) for key, value in form.multi_items() if isinstance(value, UploadFile)]
    uploads = [value for key, value in file_items if key == "files"]
    if len(uploads) != len(file_items) or len(uploads) != len(pages):
        return _error(request_id, 400, "INVALID_PAGE_SET",
                      "Поле files должно содержать по одному файлу для каждого элемента pages в том же порядке; "
                      "другие имена файловых частей не принимаются",
                      request_data=request_data)
    total_size = 0
    hashes = set()
    written = []
    try:
        for page, upload in zip(pages, uploads):
            content = await upload.read(MAX_IMAGE_BYTES + 1)
            if len(content) > MAX_IMAGE_BYTES:
                return _error(request_id, 413, "PAGE_TOO_LARGE", "Страница превышает 20 МБ", page=page,
                              request_data=request_data)
            total_size += len(content)
            if total_size > MAX_TOTAL_BYTES:
                return _error(request_id, 413, "REQUEST_TOO_LARGE", "Суммарный размер файлов превышает допустимый",
                              request_data=request_data)
            try:
                ext = await asyncio.to_thread(_validate_image, content)
            except ValueError as exc:
                code = str(exc) if str(exc) in ("IMAGE_TOO_COMPLEX", "INVALID_IMAGE_TYPE") else "INVALID_IMAGE"
                return _error(request_id, 415, code, "Файл страницы не является допустимым изображением", page=page,
                              request_data=request_data)
            digest = hashlib.sha256(content).hexdigest()
            if digest in hashes:
                return _error(request_id, 400, "INVALID_PAGE_SET", "В документе есть повторяющиеся страницы",
                              page=page, request_data=request_data)
            hashes.add(digest)
            page["sha256"] = digest
            page["content"] = content
            page["ext"] = ext
        doc_hash = service.document_hash(pages)
        reference_hash = service.canonical_hash(stroybat_data)
        existing = await get_v2_job(request_id)
        if existing:
            return await _existing_job_response(existing, request_data, doc_hash, reference_hash, wait)
        replacement_error = await _validate_replacement(request_id, request_data, pages)
        if replacement_error is not None:
            return replacement_error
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
            "result_ttl_months": RESULT_TTL_MONTHS,
        }, pages, queue_limit=QUEUE_LIMIT)
        if not created:
            for path in written:
                path.unlink(missing_ok=True)
            existing = await get_v2_job(request_id)
            return await _existing_job_response(existing, request_data, doc_hash, reference_hash, wait)
    except QueueFullError:
        for path in written:
            path.unlink(missing_ok=True)
        return _error(request_id, 429, "QUEUE_FULL", "Очередь переполнена; повторите запрос позже", True,
                      request_data=request_data)
    except RuntimeError:
        for path in written:
            path.unlink(missing_ok=True)
        return _error(request_id, 503, "DB_UNAVAILABLE", "База данных временно недоступна", True,
                      request_data=request_data)
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        raise

    try:
        return await _current_job_response(request_id, wait)
    except RuntimeError:
        return _error(request_id, 503, "DB_UNAVAILABLE", "База данных временно недоступна", True,
                      request_data=request_data)


@router.get(
    "/v2/process-act/{request_id}",
    response_model=ProcessActResponse,
    tags=["Acts"],
    operation_id="getActV2",
    summary="Получить состояние и результат отправки",
    description=(
        "Читает сохранённое состояние и никогда не запускает модель. Возвращает HTTP 200 во всех "
        "состояниях существующего задания, включая FAILED."
    ),
)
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
            return _error(request_id, 410, "RESULT_EXPIRED", "Срок доступности результата истёк",
                          request_data=job["request_data"])
        return _response(job, await get_v2_pages(request_id), http_status=200)
    except RuntimeError:
        return _error(request_id, 503, "DB_UNAVAILABLE", "База данных временно недоступна", True)


@router.get(
    "/v2/docs",
    response_class=HTMLResponse,
    tags=["Documentation"],
    operation_id="getActV2Docs",
    summary="Открыть RapiDoc-документацию целевого API v2",
    description=(
        "Read-only HTML-документация. Не принимает фотографии или ПДн и не запускает обработку. "
        "Для TRY требуется Bearer API_KEY."
    ),
)
async def get_act_v2_docs():
    return HTMLResponse(_RAPIDOC_HTML)


@router.get("/v2/docs/rapidoc-15.0.0.min.js", include_in_schema=False)
async def get_act_v2_rapidoc():
    return FileResponse(
        RAPIDOC_JS,
        media_type="text/javascript",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get(
    "/v2/openapi.json",
    tags=["Documentation"],
    operation_id="getActV2OpenApi",
    summary="Получить машиночитаемую спецификацию API v2",
    description=(
        "JSON-представление настоящей OpenAPI 3.1-схемы. Endpoint read-only и не содержит фотографий, "
        "распознанных данных или секретов."
    ),
)
async def get_act_v2_openapi(request: Request):
    return JSONResponse(get_v2_openapi(request.app))
