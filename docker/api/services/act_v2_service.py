from __future__ import annotations

import asyncio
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
    claim_v2_job,
    complete_v2_job,
    disable_pending_webhooks,
    fail_v2_job,
    get_pending_webhook_events,
    get_v2_job,
    get_v2_pages,
    mark_webhook_delivered,
    mark_webhook_retry,
    requeue_stale_v2_jobs,
    save_v2_page_reading,
    update_v2_reference,
)
from router_stroybat import _build_issues
from services.ocr_service import recognize_page
from services.postprocess import number_core
from services.settings_service import get_processing, get_integration
from services.validation_service import validate
from services.verification_service import build_verification, normalize_reference

logger = logging.getLogger("act_processor.v2")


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
    canonical = [
        {"number": page["number"], "side": page["side"], "sha256": page["sha256"]}
        for page in sorted(pages, key=lambda item: item["number"])
    ]
    return canonical_hash(canonical)


def _with_page(issue: dict, page: dict) -> dict:
    return {**issue, "page_number": page["page_number"], "side": page["side"]}


def _merge_front_pages(pages: list[dict], key: str) -> dict:
    readings = [(page, page.get(key)) for page in pages if page["side"] in ("front", "continuation")]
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
            if field in ("field_issues", "image_quality_issues", "raw_values", "schema_version"):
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


def _aggregate_pages(pages: list[dict]) -> tuple[dict, dict | None, float]:
    recognized = _merge_front_pages(pages, "recognized_data")
    hinted = _merge_front_pages(pages, "hinted_data")
    front_pages = [page for page in pages if page["side"] in ("front", "continuation")]
    if any(page.get("hinted_data") is None for page in front_pages):
        hinted = None
    backs = [page for page in pages if page["side"] == "back"]
    if backs:
        back = copy.deepcopy(backs[0].get("recognized_data") or {})
        page = backs[0]
        back["field_issues"] = [_with_page(issue, page) for issue in back.get("field_issues") or []
                                if isinstance(issue, dict)]
        back["image_quality_issues"] = [_with_page(issue, page) for issue in back.get("image_quality_issues") or []
                                        if isinstance(issue, dict)]
        recognized["back"] = back
        recognized["field_issues"].extend(back["field_issues"])
        recognized["image_quality_issues"].extend(back["image_quality_issues"])
        if recognized.get("act_number") and back.get("order_number") and number_core(recognized["act_number"]) != number_core(back["order_number"]):
            recognized["field_issues"].append(_with_page({
                "field": "back.order_number",
                "reason": "wrong_document",
                "observed_fragment": back["order_number"],
                "message": "Номер заказ-наряда на лицевой стороне и обороте не совпадает",
            }, page))
    page_confidences = [page["confidence"] for page in pages if page.get("confidence") is not None]
    confidence = min(page_confidences) if page_confidences else 0.0
    return recognized, hinted, confidence


def _result_payload(job: dict, pages: list[dict], previous_reference: dict | None = None) -> tuple[dict, dict | None]:
    request = job["request_data"]
    recognized, hinted, confidence = _aggregate_pages(pages)
    integration = get_integration()
    verify_mode = integration.get("verify_mode", "off")
    reference = normalize_reference(request.get("stroybat_data")) if verify_mode in ("shadow", "on") else None
    verification = build_verification(
        request.get("stroybat_data"), hinted, recognized, verify_mode,
        previous=previous_reference, image_sha256=job["document_hash"],
    ) if reference else None
    validated = validate(
        recognized=recognized,
        confidence=confidence,
        act_number=request.get("act_number") or "",
        manual_review_enabled=integration.get("manual_review_enabled", False),
        act_type=request.get("act_type"),
        stroybat_data=request.get("stroybat_data"),
        confidence_threshold=get_processing().get("confidence_threshold", 0.0),
        verification=verification,
    )
    if validated.status == "ERROR":
        raise RuntimeError(validated.error_detail or validated.message)
    validated.validated_at = _now()
    issues = _build_issues(validated.recognized_data, validated.correction_issues)
    source_issues = (
        list(validated.correction_issues or [])
        + list(recognized.get("field_issues") or [])
        + list(recognized.get("image_quality_issues") or [])
    )
    for issue in issues:
        source = next((candidate for candidate in source_issues
                       if candidate.get("message") == issue.get("message")
                       and (candidate.get("field") or candidate.get("reason"))), None)
        if source and "page_number" in source:
            issue["page_number"] = source["page_number"]
            issue["side"] = source.get("side")
        else:
            field = issue.get("field") or ""
            page = next((item for item in pages if item["side"] == "continuation" and field.startswith("items")), None)
            if page is None and field:
                page = next((item for item in pages if item["side"] == "front"), None)
            issue["page_number"] = page["page_number"] if page else None
            issue["side"] = page["side"] if page else None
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


async def process_job(request_id: str) -> None:
    job = await claim_v2_job(request_id)
    if job is None:
        return
    try:
        pages = await get_v2_pages(request_id)
        request = job["request_data"]
        integration = get_integration()
        reference = normalize_reference(request.get("stroybat_data")) if integration.get("verify_mode") in ("shadow", "on") else None
        for page in pages:
            recognized, confidence, hinted = await recognize_page(
                page["image_path"], request.get("act_type"), reference, page["side"]
            )
            page["recognized_data"] = recognized
            page["hinted_data"] = hinted
            page["confidence"] = confidence
            await save_v2_page_reading(request_id, page["page_number"], recognized, hinted, confidence)
        result, verification = _result_payload(job, pages)
        await complete_v2_job(request_id, result, verification)
    except Exception as exc:
        logger.exception("Обработка V2 %s не удалась", request_id)
        await fail_v2_job(request_id, {
            "code": "MODEL_UNAVAILABLE",
            "message": "Сервис распознавания временно недоступен",
            "retryable": True,
            "page_number": locals().get("page", {}).get("page_number"),
            "side": locals().get("page", {}).get("side"),
        })


async def reverify_job(request_id: str, stroybat_data: dict | None, reference_hash: str | None) -> None:
    job = await get_v2_job(request_id)
    if job is None or job["job_status"] != "COMPLETED":
        raise RuntimeError("Saved readings are not ready")
    pages = await get_v2_pages(request_id)
    if any(page.get("recognized_data") is None for page in pages):
        raise RuntimeError("Saved readings are not ready")
    previous = (job.get("verification") or {}).get("reference")
    job = copy.deepcopy(job)
    job["request_data"]["stroybat_data"] = stroybat_data
    job["reference_hash"] = reference_hash
    result, verification = _result_payload(job, pages, previous_reference=previous)
    await update_v2_reference(request_id, stroybat_data, reference_hash)
    await complete_v2_job(request_id, result, verification)


def response_payload(job: dict, pages: list[dict]) -> dict:
    return {
        "contract_version": "2.0",
        "request_id": job["request_id"],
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
            "side": page["side"],
            "file_key": page["file_key"],
            "sha256": page["sha256"],
            "status": page["status"],
        } for page in pages],
        "result": job.get("result"),
        "error": job.get("error"),
    }


async def run_worker(stop: asyncio.Event) -> None:
    tasks: set[asyncio.Task] = set()
    concurrency = max(1, int(os.getenv("API_V2_WORKER_CONCURRENCY", "2")))
    try:
        await requeue_stale_v2_jobs(max(60, int(os.getenv("API_V2_JOB_STALE_SECONDS", "900"))))
    except Exception as exc:
        logger.warning("Не удалось восстановить прерванные V2 задания: %s", exc)
    try:
        while not stop.is_set():
            tasks = {task for task in tasks if not task.done()}
            if len(tasks) < concurrency:
                request_id = None
                try:
                    job = await claim_v2_job()
                    request_id = job["request_id"] if job else None
                except Exception as exc:
                    logger.warning("V2 queue is unavailable: %s", exc)
                if request_id:
                    task = asyncio.create_task(process_job(request_id))
                    tasks.add(task)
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
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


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
