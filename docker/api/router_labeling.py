import asyncio
import copy
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from services import form_schema
from services.ocr_service import recognize
from utils.auth import require_role
from utils.parsing import as_bool, to_number

router = APIRouter()
logger = logging.getLogger("act_processor.labeling")

ACTS_TRAIN_DIR = Path(os.getenv("ACTS_TRAIN_DIR", "/app/acts_train"))
LABELS_DIR = Path(os.getenv("LABELS_DIR", "/app/labels"))
TEMPLATE_FILE = Path(os.getenv("LABEL_TEMPLATE_FILE", f"/app/labels/{form_schema.LABEL_TEMPLATE_NAME}"))
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp"}
PREFILL_IMAGE_TIMEOUT = int(os.getenv("PREFILL_IMAGE_TIMEOUT", "180"))

# Ключи, которые нельзя перезаписывать из ответа модели
EXCLUDED_KEYS = {"schema_version", "act_type", "form_kind", "form_number", "field_issues", "image_quality_issues"}
ITEM_KEYS = ["code", "name", "unit", "price", "quantity", "total"]
BOOL_KEYS = set(form_schema.BOOL_FIELDS)
PREFILL_JOBS: dict[str, dict[str, Any]] = {}
PREFILL_ACTIVE_JOB_ID: str | None = None
PREFILL_TASKS: set[asyncio.Task] = set()  # держим ссылки, чтобы GC не убил задачу
PREFILL_MAX_JOBS = 20  # не даём памяти расти бесконечно
_prefill_lock = asyncio.Lock()
_rename_lock = threading.Lock()

_require_admin = Depends(require_role("admin"))


def _load_template() -> dict:
    if not TEMPLATE_FILE.exists():
        raise HTTPException(status_code=500, detail="Шаблон разметки не найден")
    with TEMPLATE_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


_LABEL_NAME_RE = re.compile(r"^[0-9A-Za-z_-]+\.json$")


def _label_path(name: str) -> Path:
    if not _LABEL_NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="Некорректное имя файла")
    return LABELS_DIR / name


def _image_files() -> list[str]:
    if not ACTS_TRAIN_DIR.exists():
        return []
    _rename_new_images()
    return sorted(
        p.name for p in ACTS_TRAIN_DIR.iterdir()
        if p.suffix.lower() in ALLOWED_EXT
    )


def _rename_new_images() -> list[tuple[str, str]]:
    """Переименовать новые фото с произвольными именами в следующие 001, 002, ..."""
    if not ACTS_TRAIN_DIR.exists():
        return []

    with _rename_lock:
        images = [p for p in ACTS_TRAIN_DIR.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_EXT]
        numeric = [int(p.stem) for p in images if p.stem.isdigit()]
        next_number = max(numeric, default=0) + 1
        width = max(3, max((len(p.stem) for p in images if p.stem.isdigit()), default=3))
        renamed = []

        new_images = sorted(
            (p for p in images if not p.stem.isdigit()),
            key=lambda p: (p.stat().st_mtime_ns, p.name.lower()),
        )
        for source in new_images:
            while True:
                target = ACTS_TRAIN_DIR / f"{next_number:0{width}d}{source.suffix.lower()}"
                next_number += 1
                if not target.exists():
                    break

            old_stem = source.stem
            source.rename(target)
            _rename_paired_label(old_stem, target)
            renamed.append((source.name, target.name))
            logger.info("Training photo renamed: %s -> %s", source.name, target.name)
        return renamed


def _rename_paired_label(old_stem: str, image_path: Path) -> None:
    """Если вместе с фото добавили JSON, сохранить связь после переименования."""
    old_label = LABELS_DIR / f"{old_stem}.json"
    if not old_label.exists():
        return
    new_label = LABELS_DIR / f"{image_path.stem}.json"
    try:
        data = json.loads(old_label.read_text(encoding="utf-8"))
        data["image"] = f"../acts_train/{image_path.name}"
        new_label.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        if new_label != old_label:
            old_label.unlink()
    except Exception as exc:
        logger.warning("Could not rename paired label %s: %s", old_label, exc)


def _image_name_for_stem(stem: str) -> str | None:
    for name in _image_files():
        if Path(name).stem == stem:
            return name
    return None


def _read_label(path: Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _num_or_none(value: Any) -> Any:
    return None if value is None or value == "" else to_number(value)


def _bool_or_none(value: Any) -> bool | None:
    return as_bool(value)


def _normalize_items(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    items = []
    for item in value:
        if not isinstance(item, dict):
            continue
        normalized = {key: item.get(key) for key in ITEM_KEYS}
        normalized["price"] = _num_or_none(normalized.get("price"))
        normalized["quantity"] = _num_or_none(normalized.get("quantity"))
        normalized["total"] = _num_or_none(normalized.get("total"))
        if any(v not in (None, "") for v in normalized.values()):
            items.append(normalized)
    return items


def _label_status(path: Path) -> str:
    """missing | ai | draft | final"""
    if not path.exists():
        return "missing"
    data = _read_label(path)
    if not data:
        return "ai"
    meta = data.get("meta", {})
    status = meta.get("status")
    if status in {"ai", "draft", "final"}:
        return status
    # обратная совместимость со старыми файлами
    return "draft" if meta.get("verified_by_human") else "ai"


def _build_label(template: dict, recognized: dict, image_name: str) -> dict:
    target = copy.deepcopy(template["target"])
    for key, value in recognized.items():
        if key in EXCLUDED_KEYS or key not in target or value is None:
            continue  # null от распознавания не затирает значения шаблона
        if key == "items":
            target[key] = _normalize_items(value) or [{k: None for k in ITEM_KEYS}]
            continue
        if key in BOOL_KEYS:
            target[key] = _bool_or_none(value)
            continue
        if key == "grand_total":
            target[key] = _num_or_none(value)
            continue
        target[key] = value

    target["schema_version"] = form_schema.SCHEMA_VERSION
    target["field_issues"] = recognized.get("field_issues") or []

    return {
        "image": f"../acts_train/{image_name}",
        "target": target,
        "meta": {
            "quality": "good",
            "handwritten": True,
            "verified_by_human": False,
            "used_for_training": False,
            "status": "ai",
            "notes": "предразметка нейросетью",
            "image_quality_issues": recognized.get("image_quality_issues") or [],
        },
    }


def _new_job(images: list[str]) -> tuple[str, dict[str, Any]]:
    job_id = uuid.uuid4().hex
    job = {
        "job_id": job_id,
        "status": "queued",
        "total": len(images),
        "done": 0,
        "skipped": 0,
        "failed": [],
        "current": None,
        "current_started_at": None,
        "error": None,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
    }
    PREFILL_JOBS[job_id] = job
    return job_id, job


async def _run_prefill_job(job_id: str, images: list[str]) -> None:
    global PREFILL_ACTIVE_JOB_ID
    job = PREFILL_JOBS[job_id]
    try:
        job["status"] = "running"
        template = _load_template()
        LABELS_DIR.mkdir(parents=True, exist_ok=True)

        for img in images:
            job["current"] = img
            job["current_started_at"] = datetime.now(timezone.utc).isoformat()
            stem = Path(img).stem
            label_path = LABELS_DIR / f"{stem}.json"
            if label_path.exists():
                job["skipped"] += 1
                continue

            image_path = ACTS_TRAIN_DIR / img
            logger.info("Prefill %s: recognizing %s", job_id, img)
            try:
                recognized, confidence = await asyncio.wait_for(
                    recognize(str(image_path)),
                    timeout=PREFILL_IMAGE_TIMEOUT,
                )
                label = _build_label(template, recognized, img)
                label["meta"]["confidence"] = confidence
                # перепроверяем перед записью: оператор мог финализировать акт,
                # пока шло распознавание — его работу не затираем
                if label_path.exists():
                    job["skipped"] += 1
                    continue
                with label_path.open("x", encoding="utf-8") as f:
                    json.dump(label, f, ensure_ascii=False, indent=2)
                job["done"] += 1
                logger.info("Prefill %s: saved %s", job_id, label_path.name)
            except asyncio.TimeoutError:
                msg = f"Таймаут распознавания {PREFILL_IMAGE_TIMEOUT} сек. Проверьте Ollama/vLLM или качество фото."
                job["failed"].append({"image": img, "error": msg})
                logger.warning("Prefill %s: %s: %s", job_id, img, msg)
            except Exception as e:
                job["failed"].append({"image": img, "error": str(e)})
                logger.exception("Prefill %s: failed %s", job_id, img)

        job["status"] = "completed"
    except Exception as e:
        job["status"] = "failed"
        job["error"] = str(e)
        logger.exception("Prefill %s: job failed", job_id)
    finally:
        job["current"] = None
        job["current_started_at"] = None
        job["finished_at"] = datetime.now(timezone.utc).isoformat()
        if PREFILL_ACTIVE_JOB_ID == job_id:
            PREFILL_ACTIVE_JOB_ID = None


@router.get("/labels", dependencies=[_require_admin])
async def list_labels():
    images = _image_files()
    items = []
    for img in images:
        stem = Path(img).stem
        label_path = LABELS_DIR / f"{stem}.json"
        items.append({
            "image": img,
            "label": f"{stem}.json",
            "status": _label_status(label_path),
        })
    return {"items": items, "total": len(items)}


@router.get("/labels/{name}", dependencies=[_require_admin])
async def get_label(name: str):
    path = _label_path(name)
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    # create from template for the matching image
    stem = Path(name).stem
    image_name = _image_name_for_stem(stem)
    if not image_name:
        raise HTTPException(status_code=404, detail="Акт не найден")

    label = _load_template()
    label["image"] = f"../acts_train/{image_name}"
    label["meta"]["used_for_training"] = False
    return label


@router.put("/labels/{name}", dependencies=[_require_admin])
async def save_label(name: str, payload: dict):
    path = _label_path(name)
    if "image" not in payload or "target" not in payload:
        raise HTTPException(status_code=400, detail="Некорректная структура разметки")

    LABELS_DIR.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    # финализированная разметка → автоматически пересобираем датасет (если уже ≥10)
    dataset_result = None
    if (payload.get("meta") or {}).get("status") == "final":
        try:
            from services.dataset_service import build_dataset, load_operator_labels
            result = build_dataset(await load_operator_labels())
            if result["status"] == "OK":
                dataset_result = result
                logger.info("Dataset auto-rebuilt after finalizing %s", name)
                from services import training_service
                await training_service.maybe_auto_retrain(trigger="finalize")
        except Exception as exc:
            logger.warning("Auto dataset rebuild failed: %s", exc)

    resp = {"status": "saved", "label": name}
    if dataset_result:
        resp["dataset"] = dataset_result
    return resp


@router.post("/labels/prefill", dependencies=[_require_admin])
async def prefill_labels():
    """Запускает предразметку в фоне, чтобы nginx не отдавал Gateway Time-out."""
    global PREFILL_ACTIVE_JOB_ID
    _load_template()
    async with _prefill_lock:
        if PREFILL_ACTIVE_JOB_ID:
            active = PREFILL_JOBS.get(PREFILL_ACTIVE_JOB_ID)
            if active and active.get("status") in {"queued", "running"}:
                return active
            PREFILL_ACTIVE_JOB_ID = None

        images = _image_files()
        job_id, job = _new_job(images)
        PREFILL_ACTIVE_JOB_ID = job_id
        _evict_old_jobs()
        task = asyncio.create_task(_run_prefill_job(job_id, images))
        PREFILL_TASKS.add(task)
        task.add_done_callback(PREFILL_TASKS.discard)
        return job


def _evict_old_jobs() -> None:
    """Оставляем только последние PREFILL_MAX_JOBS задач (сначала удаляем завершённые)."""
    if len(PREFILL_JOBS) <= PREFILL_MAX_JOBS:
        return
    finished = [jid for jid, j in PREFILL_JOBS.items() if j.get("status") in {"completed", "failed"}]
    for jid in finished[: max(0, len(PREFILL_JOBS) - PREFILL_MAX_JOBS)]:
        PREFILL_JOBS.pop(jid, None)


@router.get("/labels/prefill/{job_id}", dependencies=[_require_admin])
async def get_prefill_job(job_id: str):
    job = PREFILL_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача предразметки не найдена")
    return job


@router.get("/labels/images/{filename}", dependencies=[_require_admin])
async def get_label_image(filename: str):
    if os.path.basename(filename) != filename:
        raise HTTPException(status_code=400, detail="Некорректное имя файла")
    if Path(filename).suffix.lower() not in ALLOWED_EXT:
        raise HTTPException(status_code=400, detail="Недопустимый тип файла")
    path = ACTS_TRAIN_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Фото не найдено")
    return FileResponse(path)
