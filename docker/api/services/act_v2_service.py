from __future__ import annotations

import asyncio
import calendar
import copy
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

import httpx

from database import (
    JobAttemptLost,
    claim_v2_job,
    complete_v2_job,
    disable_pending_webhooks,
    fail_v2_job,
    get_pending_webhook_events,
    get_v2_job,
    get_v2_pages,
    mark_webhook_delivered,
    mark_webhook_retry,
    release_v2_job,
    requeue_stale_v2_jobs,
    save_v2_page_reading,
    update_v2_reference,
)
from router_stroybat import _build_issues
from services import form_schema
from services.ocr_service import recognize_page
from services.postprocess import number_core
from services.settings_service import get_processing, get_integration
from services.validation_service import validate
from services.verification_service import API_V2_CONFIG, build_verification, normalize_reference

logger = logging.getLogger("act_processor.v2")
RESULT_TTL_MONTHS = int(os.getenv("API_V2_RESULT_TTL_MONTHS", "3"))


class SavedReadingsNotReady(RuntimeError):
    pass


def add_calendar_months(value: datetime, months: int) -> datetime:
    month_index = value.year * 12 + value.month - 1 + months
    year, month = divmod(month_index, 12)
    month += 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    text = value.isoformat()
    return text + "Z" if value.tzinfo is None else text


def canonical_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def document_hash(pages: list[dict]) -> str:
    fields = (
        "number", "file_key", "source_photo_id", "replaces_photo_id",
        "document_type", "document_subtype", "side", "required", "sha256",
    )
    canonical = [
        {field: page.get(field) for field in fields}
        for page in sorted(pages, key=lambda item: item["number"])
    ]
    return canonical_hash(canonical)


def _with_page(issue: dict, page: dict) -> dict:
    return {
        **issue,
        "page_number": page["page_number"],
        "source_photo_id": page.get("source_photo_id"),
        "side": page.get("detected_side"),
    }


def _job_pages(job: dict, pages: list[dict]) -> list[dict]:
    metadata = {
        page["file_key"]: page
        for page in (job.get("request_data") or {}).get("pages") or []
        if isinstance(page, dict) and page.get("file_key")
    }
    return [{**page, **metadata.get(page["file_key"], {})} for page in pages]


def _heading_side(heading: Any) -> str | None:
    if not isinstance(heading, str) or not heading.strip():
        return None
    normalized = " ".join(heading.upper().replace("Ё", "Е").replace("–", "-").replace("—", "-").split())
    front = "ЗАКАЗ-НАРЯД №" in normalized
    back = ("АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ" in normalized
            or "АКТ О ПРИЕМЕ ВЫПОЛНЕННЫХ РАБОТ" in normalized)
    if front == back:
        return None
    return "front" if front else "back"


def _detect_page_side(page: dict, recognized: dict) -> dict:
    heading = recognized.pop("document_heading", None)
    heading_side = _heading_side(heading)
    client_side = page.get("side")
    if heading_side:
        detected_side = heading_side
        side_source = "heading"
    elif client_side:
        detected_side = client_side
        side_source = "client"
    else:
        detected_side = None
        side_source = "unknown"
    page["detected_side"] = detected_side
    page["side_source"] = side_source
    issues = recognized.setdefault("field_issues", [])
    compatible = client_side == heading_side or {client_side, heading_side} <= {"front", "continuation"}
    if heading_side and client_side and not compatible:
        issues.append({
            "field": "side",
            "reason": "side_mismatch",
            "observed_fragment": str(heading),
            "message": f"Переданная сторона «{client_side}» не совпадает с заголовком: определена «{heading_side}»",
        })
    if detected_side is None:
        issues.append({
            "field": "side",
            "reason": "side_unknown",
            "observed_fragment": str(heading) if heading else None,
            "message": "Не удалось определить сторону по заголовку; признак стороны от клиента также отсутствует",
        })
    return recognized


def _merge_side_pages(pages: list[dict], key: str,
                       sides: tuple[str, ...] = ("front", "continuation")) -> dict:
    readings = [(page, page.get(key)) for page in pages if page.get("detected_side") in sides]
    readings = [(page, reading) for page, reading in readings if isinstance(reading, dict)]
    if not readings:
        return {}
    first_page, first = readings[0]
    result = copy.deepcopy(first)
    result["field_issues"] = [_with_page(issue, first_page) for issue in first.get("field_issues") or []
                              if isinstance(issue, dict)]
    result["image_quality_issues"] = [_with_page(issue, first_page)
                                      for issue in first.get("image_quality_issues") or [] if isinstance(issue, dict)]
    for page, reading in readings[1:]:
        result["field_issues"].extend(_with_page(issue, page) for issue in reading.get("field_issues") or []
                                      if isinstance(issue, dict))
        result["image_quality_issues"].extend(_with_page(issue, page)
                                              for issue in reading.get("image_quality_issues") or []
                                              if isinstance(issue, dict))
        for field, value in reading.items():
            if field in ("field_issues", "image_quality_issues", "raw_values", "schema_version", "document_heading"):
                continue
            current = result.get(field)
            if field == "items":
                if isinstance(value, list):
                    result[field] = list(current or []) + copy.deepcopy(value)
            elif current in (None, "", []):
                result[field] = copy.deepcopy(value)
            elif value not in (None, "", []) and value != current:
                result["field_issues"].append(_with_page({
                    "field": field,
                    "reason": "ambiguous",
                    "observed_fragment": str(value),
                    "message": f"Поле «{field}» на страницах прочитано по-разному",
                }, page))
    result["schema_version"] = "form15_order_v2"
    return result


def _empty_front() -> dict:
    return {
        "schema_version": "form15_order_v2",
        **form_schema.FORM_DEFAULTS,
        **{field: None for field in form_schema.TARGET_FIELDS},
        "field_issues": [],
        "image_quality_issues": [],
    }


def _aggregate_pages(pages: list[dict]) -> tuple[dict, dict | None, float]:
    front_pages = [page for page in pages if page.get("detected_side") in ("front", "continuation")]
    back_pages = [page for page in pages if page.get("detected_side") == "back"]
    recognized = _merge_side_pages(front_pages, "recognized_data") if front_pages else _empty_front()
    hinted = _merge_side_pages(front_pages, "hinted_data")
    if any(page.get("hinted_data") is None for page in front_pages):
        hinted = None
    for page in pages:
        if page in front_pages or page in back_pages:
            continue
        reading = page.get("recognized_data") or {}
        recognized["field_issues"].extend(
            _with_page(issue, page) for issue in reading.get("field_issues") or [] if isinstance(issue, dict)
        )
        recognized["image_quality_issues"].extend(
            _with_page(issue, page) for issue in reading.get("image_quality_issues") or [] if isinstance(issue, dict)
        )
    if back_pages:
        back = _merge_side_pages(back_pages, "recognized_data", sides=("back",))
        back["schema_version"] = form_schema.BACK_SCHEMA_VERSION
        recognized["back"] = back
        recognized["field_issues"].extend(back["field_issues"])
        recognized["image_quality_issues"].extend(back["image_quality_issues"])
        for page in back_pages:
            order_number = (page.get("recognized_data") or {}).get("order_number")
            if recognized.get("act_number") and order_number and number_core(recognized["act_number"]) != number_core(order_number):
                recognized["field_issues"].append(_with_page({
                    "field": "back.order_number",
                    "reason": "wrong_document",
                    "observed_fragment": order_number,
                    "message": "Номер заказ-наряда на лицевой стороне и обороте не совпадает",
                }, page))
    page_confidences = [page["confidence"] for page in pages if page.get("confidence") is not None]
    confidence = min(page_confidences) if page_confidences else 0.0
    return recognized, hinted, confidence


def _attach_comparison_pages(issues: list[dict], pages: list[dict]) -> list[dict]:
    attached = []
    for issue in issues:
        field = issue.get("field") or ""
        if field.startswith("back."):
            candidates = [page for page in pages if page.get("detected_side") == "back"]
        elif field.startswith("items"):
            candidates = [page for page in pages if page.get("detected_side") == "continuation"]
            if not candidates:
                candidates = [page for page in pages if page.get("detected_side") == "front"]
        elif field == "verification":
            candidates = []
        else:
            candidates = [page for page in pages if page.get("detected_side") == "front"]
        page = candidates[0] if candidates else None
        attached.append({
            **issue,
            "page_number": page["page_number"] if page else None,
            "source_photo_id": page.get("source_photo_id") if page else None,
            "side": page.get("detected_side") if page else None,
        })
    return attached


def _with_comparison_issues(issues: list[dict], comparison_issues: list[dict]) -> list[dict]:
    result = list(issues)
    keys = {(issue.get("field"), issue.get("code"), issue.get("page_number"), issue.get("source_photo_id"))
            for issue in result}
    for issue in comparison_issues:
        key = (issue.get("field"), issue.get("reason"), issue.get("page_number"), issue.get("source_photo_id"))
        if key in keys:
            continue
        result.append({
            "field": issue.get("field"),
            "code": issue.get("reason"),
            "severity": issue.get("severity") or "warning",
            "message": issue.get("message"),
            "page_number": issue.get("page_number"),
            "source_photo_id": issue.get("source_photo_id"),
            "side": issue.get("side"),
        })
        keys.add(key)
    return result


def _result_payload(job: dict, pages: list[dict], previous_reference: dict | None = None) -> tuple[dict, dict | None]:
    request = job["request_data"]
    recognized, hinted, confidence = _aggregate_pages(pages)
    integration = get_integration()
    verify_mode = integration.get("verify_mode", "off")
    reference = normalize_reference(request.get("stroybat_data")) if verify_mode in ("shadow", "on") else None
    verification = build_verification(
        request.get("stroybat_data"), hinted, recognized, verify_mode,
        previous=previous_reference, image_sha256=job["document_hash"],
        config=API_V2_CONFIG, task_type=request.get("task_type"),
    ) if reference else None
    if verification:
        verification["issues"] = _attach_comparison_pages(verification.get("issues") or [], pages)
    validated = validate(
        recognized=recognized,
        confidence=confidence,
        act_number=request.get("act_number") or "",
        manual_review_enabled=integration.get("manual_review_enabled", False),
        act_type=request.get("act_type"),
        stroybat_data=request.get("stroybat_data"),
        confidence_threshold=get_processing().get("confidence_threshold", 0.0),
        verification=verification,
        status_by_severity=True,
    )
    if validated.status == "ERROR":
        raise RuntimeError(validated.error_detail or validated.message)
    validated.validated_at = _now()
    issues = _build_issues(validated.recognized_data, validated.correction_issues)
    issues = _with_comparison_issues(issues, validated.comparison_issues)
    source_issues = (
        list(validated.correction_issues or [])
        + list(recognized.get("field_issues") or [])
        + list(recognized.get("image_quality_issues") or [])
    )
    for issue in issues:
        if issue.get("page_number") is not None:
            continue
        source = next((candidate for candidate in source_issues
                       if candidate.get("message") == issue.get("message")
                       and (candidate.get("field") or candidate.get("reason"))), None)
        if source and "page_number" in source:
            issue["page_number"] = source["page_number"]
            issue["source_photo_id"] = source.get("source_photo_id")
            issue["side"] = source.get("side")
        else:
            field = issue.get("field") or ""
            page = next((item for item in pages if item.get("detected_side") == "continuation"
                         and field.startswith("items")), None)
            if page is None and field:
                page = next((item for item in pages if item.get("detected_side") == "front"), None)
            issue["page_number"] = page["page_number"] if page else None
            issue["source_photo_id"] = page.get("source_photo_id") if page else None
            issue["side"] = page.get("detected_side") if page else None
    return {
        "message": validated.message,
        "confidence": validated.confidence,
        "recognized_data": validated.recognized_data,
        "issues": issues,
        "comparison_issues": validated.comparison_issues,
        "validation_warnings": validated.validation_warnings,
        "rejection_reasons": validated.rejection_reasons,
        "validated_at": validated.validated_at,
        "verification_status": validated.status,
    }, verification


async def _previous_effective_pages(job: dict) -> list[dict]:
    previous_id = (job.get("request_data") or {}).get("replaces_request_id")
    if not previous_id:
        return []
    previous_job = await get_v2_job(previous_id)
    if previous_job is None:
        raise RuntimeError("Previous V2 job not found")
    previous_pages = _job_pages(previous_job, await get_v2_pages(previous_id))
    return await _effective_pages(previous_job, previous_pages)


async def _effective_pages(job: dict, pages: list[dict],
                           previous_pages: list[dict] | None = None) -> list[dict]:
    if not (job.get("request_data") or {}).get("replaces_request_id"):
        return pages
    if previous_pages is None:
        previous_pages = await _previous_effective_pages(job)
    if len(pages) != 1 or not pages[0].get("replaces_photo_id") or len(previous_pages) <= 1:
        return pages
    replacements = {page["replaces_photo_id"]: page for page in pages}
    combined = []
    for previous in previous_pages:
        replacement = replacements.get(previous.get("source_photo_id"))
        if replacement is None:
            combined.append(previous)
            continue
        current = copy.deepcopy(replacement)
        current["page_number"] = previous["page_number"]
        combined.append(current)
    return combined


def _reusable_reading(page: dict, previous_pages: list[dict]) -> dict | None:
    if page.get("replaces_photo_id"):
        return None
    fields = ("source_photo_id", "sha256", "document_type", "document_subtype", "side", "required")
    return next((previous for previous in previous_pages
                 if previous.get("recognized_data") is not None
                 and all(previous.get(field) == page.get(field) for field in fields)), None)


async def process_job(request_id: str, claimed_job: dict | None = None) -> None:
    job = None
    attempt = None
    try:
        job = claimed_job or await claim_v2_job(request_id)
        if job is None:
            return
        attempt = job["attempt_count"]
        task = asyncio.current_task()
        if task is not None:
            task.act_v2_attempt = attempt
        request = job["request_data"]
        pages = _job_pages(job, await get_v2_pages(request_id))
        previous_pages = await _previous_effective_pages(job)
        integration = get_integration()
        reference = normalize_reference(request.get("stroybat_data")) if integration.get("verify_mode") in ("shadow", "on") else None
        for page in pages:
            if page.get("recognized_data") is not None:
                continue
            reusable = _reusable_reading(page, previous_pages)
            if reusable is not None:
                recognized = copy.deepcopy(reusable["recognized_data"])
                hinted = copy.deepcopy(reusable.get("hinted_data"))
                confidence = reusable.get("confidence")
                page["detected_side"] = reusable.get("detected_side")
                page["side_source"] = reusable.get("side_source") or "unknown"
            else:
                recognized, confidence, hinted = await recognize_page(
                    page["image_path"], request.get("act_type"), reference, page["side"]
                )
                recognized = _detect_page_side(page, recognized)
            page["recognized_data"] = recognized
            page["hinted_data"] = hinted
            page["confidence"] = confidence
            await save_v2_page_reading(
                request_id, page["page_number"], recognized, hinted, confidence,
                detected_side=page.get("detected_side"), side_source=page.get("side_source"),
                expected_attempt=attempt,
            )
        effective_pages = await _effective_pages(job, pages, previous_pages)
        result, verification = _result_payload(job, effective_pages)
        await complete_v2_job(
            request_id, result, verification, result_ttl_months=RESULT_TTL_MONTHS, expected_attempt=attempt
        )
    except JobAttemptLost:
        logger.info("Попытка V2 %s устарела и не будет записана", request_id)
    except Exception:
        logger.exception("Обработка V2 %s не удалась", request_id)
        if attempt is not None:
            await fail_v2_job(request_id, {
                "code": "MODEL_UNAVAILABLE",
                "message": "Сервис распознавания временно недоступен",
                "retryable": True,
                "page_number": locals().get("page", {}).get("page_number"),
                "source_photo_id": locals().get("page", {}).get("source_photo_id"),
                "side": locals().get("page", {}).get("side"),
            }, expected_attempt=attempt)


_active_jobs: dict[str, asyncio.Task] = {}


def schedule_job(request_id: str, claimed_job: dict | None = None) -> asyncio.Task:
    existing = _active_jobs.get(request_id)
    if existing is not None and not existing.done():
        return existing
    task = asyncio.create_task(process_job(request_id, claimed_job=claimed_job))
    _active_jobs[request_id] = task

    def finished(done: asyncio.Task) -> None:
        if _active_jobs.get(request_id) is done:
            _active_jobs.pop(request_id, None)
        if not done.cancelled() and done.exception() is not None:
            logger.error("Задача V2 %s завершилась с ошибкой: %s", request_id, done.exception())

    task.add_done_callback(finished)
    return task


async def wait_for_job(request_id: str, timeout: float, task: asyncio.Task | None = None) -> dict | None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, timeout)
    if task is not None:
        done, _ = await asyncio.wait({task}, timeout=max(0.0, deadline - loop.time()))
        if done:
            await task
    while True:
        job = await get_v2_job(request_id)
        remaining = deadline - loop.time()
        if job is None or job["job_status"] in ("COMPLETED", "FAILED") or remaining <= 0:
            return job
        await asyncio.sleep(min(0.1, remaining))


async def reverify_job(request_id: str, stroybat_data: dict | None, reference_hash: str | None) -> None:
    job = await get_v2_job(request_id)
    if job is None or job["job_status"] != "COMPLETED":
        raise SavedReadingsNotReady("Saved readings are not ready")
    pages = _job_pages(job, await get_v2_pages(request_id))
    if any(page.get("recognized_data") is None for page in pages):
        raise SavedReadingsNotReady("Saved readings are not ready")
    pages = await _effective_pages(job, pages)
    if any(page.get("recognized_data") is None for page in pages):
        raise SavedReadingsNotReady("Saved readings are not ready")
    previous = (job.get("verification") or {}).get("reference")
    job = copy.deepcopy(job)
    job["request_data"]["stroybat_data"] = stroybat_data
    job["reference_hash"] = reference_hash
    result, verification = _result_payload(job, pages, previous_reference=previous)
    await update_v2_reference(request_id, stroybat_data, reference_hash)
    await complete_v2_job(request_id, result, verification, revision_kind="reverify",
                          result_ttl_months=RESULT_TTL_MONTHS)


def response_payload(job: dict, pages: list[dict]) -> dict:
    request = job["request_data"]
    pages = _job_pages(job, pages)
    return {
        "contract_version": "2.0",
        "request_id": job["request_id"],
        "engineer_id": request.get("engineer_id"),
        "act_number": request.get("act_number"),
        "task_type": request.get("task_type"),
        "replaces_request_id": request.get("replaces_request_id"),
        "job_status": job["job_status"],
        "verification_status": job.get("verification_status"),
        "document_hash": job.get("document_hash"),
        "status_url": f"/v2/process-act/{job['request_id']}",
        "created_at": _iso(job.get("created_at")),
        "started_at": _iso(job.get("started_at")),
        "completed_at": _iso(job.get("completed_at")),
        "expires_at": _iso(job.get("expires_at")),
        "pages": [{
            "number": page["page_number"],
            "source_photo_id": page.get("source_photo_id"),
            "replaces_photo_id": page.get("replaces_photo_id"),
            "document_type": page.get("document_type"),
            "document_subtype": page.get("document_subtype"),
            "side": page["side"],
            "detected_side": page.get("detected_side", page["side"]),
            "side_source": page.get("side_source") or ("client" if page["side"] else "unknown"),
            "file_key": page["file_key"],
            "sha256": page["sha256"],
            "status": page["status"],
        } for page in pages],
        "result": job.get("result"),
        "error": job.get("error"),
    }


async def run_worker(stop: asyncio.Event) -> None:
    concurrency = max(1, int(os.getenv("API_V2_WORKER_CONCURRENCY", "2")))
    try:
        await requeue_stale_v2_jobs(max(1, int(os.getenv("API_V2_JOB_STALE_SECONDS", "900"))))
    except Exception as exc:
        logger.warning("Не удалось восстановить прерванные V2 задания: %s", exc)
    try:
        while not stop.is_set():
            active_count = sum(not task.done() for task in _active_jobs.values())
            if active_count < concurrency:
                try:
                    job = await claim_v2_job()
                except Exception as exc:
                    logger.warning("V2 queue is unavailable: %s", exc)
                    job = None
                if job:
                    schedule_job(job["request_id"], claimed_job=job)
                    continue
            try:
                await deliver_webhooks()
            except Exception as exc:
                logger.warning("V2 webhook delivery failed: %s", exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.5)
            except TimeoutError:
                pass
    finally:
        active = dict(_active_jobs)
        for task in active.values():
            if not task.done():
                task.cancel()
        if active:
            await asyncio.gather(*active.values(), return_exceptions=True)
        for request_id, task in active.items():
            attempt = getattr(task, "act_v2_attempt", None)
            if attempt is None:
                continue
            try:
                await release_v2_job(request_id, attempt)
            except Exception as exc:
                logger.warning("Не удалось вернуть V2 %s в очередь при остановке: %s", request_id, exc)


async def deliver_webhooks() -> None:
    events = await get_pending_webhook_events()
    if not events:
        return
    url = os.getenv("STROYBAT_WEBHOOK_URL", "").strip()
    if not url:
        await disable_pending_webhooks()
        return
    secret = os.getenv("STROYBAT_WEBHOOK_SECRET", "")
    if not secret:
        for event in events:
            await mark_webhook_retry(event["event_id"], event["attempts"] + 1, "STROYBAT_WEBHOOK_SECRET is not configured")
        return
    async with httpx.AsyncClient(timeout=15.0) as client:
        for event in events:
            payload = {**event["payload"], "occurred_at": _iso(event["occurred_at"])}
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            timestamp = str(int(datetime.now(timezone.utc).timestamp()))
            signature = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()
            attempts = event["attempts"] + 1
            try:
                response = await client.post(url, content=body, headers={
                    "Content-Type": "application/json",
                    "X-Act-Event-Id": event["event_id"],
                    "X-Act-Timestamp": timestamp,
                    "X-Act-Signature": f"sha256={signature}",
                })
                if 200 <= response.status_code < 300:
                    await mark_webhook_delivered(event["event_id"])
                else:
                    await mark_webhook_retry(event["event_id"], attempts, f"HTTP {response.status_code}")
            except Exception as exc:
                await mark_webhook_retry(event["event_id"], attempts, str(exc))
