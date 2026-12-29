"""Очистка активных данных по независимым срокам хранения; 0 отключает соответствующий срок.

RETENTION_RECORD_DAYS сохранён как общий срок для v1/v2, если не заданы RETENTION_V1_RECORD_DAYS
и RETENTION_V2_RECORD_DAYS. Разметка, обучающий датасет и резервные копии имеют отдельные регламенты.
"""
import asyncio
import logging
import os
import time
from pathlib import Path

logger = logging.getLogger("act_processor.retention")

STATIC_DIR = Path(os.getenv("STATIC_DIR", "/app/static/acts"))
INCOMING_MAX_AGE_SECONDS = 24 * 3600
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}


def _days(name: str, legacy_name: str | None = None) -> int:
    if not os.getenv(name) and legacy_name:
        name = legacy_name
    try:
        return max(0, int(os.getenv(name, "0") or 0))
    except ValueError:
        return 0


def get_settings() -> dict:
    return {
        "photo_days": _days("RETENTION_PHOTO_DAYS"),
        "v1_record_days": _days("RETENTION_V1_RECORD_DAYS", "RETENTION_RECORD_DAYS"),
        "v2_record_days": _days("RETENTION_V2_RECORD_DAYS", "RETENTION_RECORD_DAYS"),
        "revision_days": _days("RETENTION_V2_REVISION_DAYS"),
        "webhook_days": _days("RETENTION_WEBHOOK_DAYS"),
        "audit_days": _days("RETENTION_AUDIT_DAYS"),
    }


def purge_photos(directory: Path, photo_days: int, now: float | None = None) -> dict:
    """Удаляет фото старше photo_days (0 — не трогать) и брошенные _incoming_* старше суток."""
    now = now or time.time()
    removed_old = removed_incoming = 0
    if not directory.exists():
        return {"photos": 0, "incoming": 0}
    for path in directory.iterdir():
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        age = now - path.stat().st_mtime
        try:
            if path.name.startswith("_incoming_") and age > INCOMING_MAX_AGE_SECONDS:
                path.unlink()
                removed_incoming += 1
            elif photo_days and age > photo_days * 86400:
                path.unlink()
                removed_old += 1
        except OSError as exc:
            logger.warning("Не удалось удалить %s: %s", path.name, exc)
    return {"photos": removed_old, "incoming": removed_incoming}


async def run_once() -> dict:
    from database import (
        anonymize_v1_acts_older_than,
        anonymize_v2_jobs_older_than,
        delete_audit_older_than,
        delete_v2_revisions_older_than,
        delete_webhook_events_older_than,
    )
    from services import audit_service

    cfg = get_settings()
    result = await asyncio.to_thread(purge_photos, STATIC_DIR, cfg["photo_days"])
    result["records"] = (
        await anonymize_v1_acts_older_than(cfg["v1_record_days"]) if cfg["v1_record_days"] else 0
    )
    result["v2_records"] = (
        await anonymize_v2_jobs_older_than(cfg["v2_record_days"]) if cfg["v2_record_days"] else 0
    )
    result["revisions"] = (
        await delete_v2_revisions_older_than(cfg["revision_days"]) if cfg["revision_days"] else 0
    )
    result["webhooks"] = (
        await delete_webhook_events_older_than(cfg["webhook_days"]) if cfg["webhook_days"] else 0
    )
    result["audit"] = await delete_audit_older_than(cfg["audit_days"]) if cfg["audit_days"] else 0
    if any(result.values()):
        logger.info("Очистка по сроку хранения: %s", result)
        await audit_service.write({
            "username": "system", "role": "system", "ip": None, "method": "JOB", "action": "retention",
            "object_id": None, "status_code": 200, "success": True, "details": {"removed": result, "settings": cfg},
        })
    return result
