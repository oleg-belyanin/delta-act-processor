import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
import unicodedata
import uuid
import warnings
from io import BytesIO
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, File, Form, Header, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image, UnidentifiedImageError

from database import get_act_by_request_id, save_act
from models import RecognizedData, StroybatResponse
from services.ocr_service import recognize, recognize_with_reference
from services.postprocess import number_prefix
from services.settings_service import get_integration, get_processing
from services.validation_service import REQUIRED_FIELDS_BY_TYPE, ValidationResult, validate
from services.verification_service import build_verification, normalize_reference

# Защита от decompression bomb: не более ~100 Мпикс
Image.MAX_IMAGE_PIXELS = 100_000_000

router = APIRouter()
logger = logging.getLogger("act_processor.stroybat")

STATIC_DIR = os.getenv("STATIC_DIR", "/app/static/acts")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
APP_ENV = os.getenv("APP_ENV", "development").lower()
API_KEY = os.getenv("API_KEY", "")
REQUIRE_API_KEY = os.getenv("REQUIRE_API_KEY", "true").lower() == "true"
ALLOWED_IMAGE_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")

CYRILLIC_TO_LATIN = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})

# ── test mode responses ─────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _error(request_id: str, status_code: int, message: str, error_code: str):
    return JSONResponse(
        status_code=status_code,
        content={
            "request_id": request_id,
            "status": "ERROR",
            "message": message,
            "error_code": error_code,
        },
    )


def _check_api_key(authorization: Optional[str]) -> bool:
    if not REQUIRE_API_KEY:
        return True
    if not API_KEY:
        return False
    expected = f"Bearer {API_KEY}"
    return secrets.compare_digest(authorization or "", expected)


def _validate_image(content: bytes) -> str:
    try:
        # pillow до 2× лимита только предупреждает; для нас любое превышение MAX_IMAGE_PIXELS — отказ
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as img:
                img.verify()
                fmt = img.format
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("IMAGE_TOO_COMPLEX") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("INVALID_IMAGE") from exc

    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise ValueError("INVALID_IMAGE_TYPE")
    return ALLOWED_IMAGE_FORMATS[fmt]


FORCED = {
    "forced_ACCEPTED": (
        200,
        lambda req: StroybatResponse(
            request_id=req["request_id"],
            status="ACCEPTED",
            message="Акт принят",
            confidence=0.94,
            recognized_data=RecognizedData(
                act_type=req.get("act_type") or "service_delta",
                act_number=req["act_number"],
                date="10.07.2026",
                client="ООО Ромашка",
                address="ул. Ленина, д. 15",
                work_description="Замена блока питания",
                work_volume=2.0,
            ),
            validated_at=_now(),
        ),
    ),
    "forced_PENDING_REVIEW": (
        202,
        lambda req: StroybatResponse(
            request_id=req["request_id"],
            status="PENDING_REVIEW",
            message="Акт на проверке у оператора",
            confidence=0.72,
            recognized_data=RecognizedData(
                act_type=req.get("act_type") or "service_delta",
                act_number=req["act_number"],
                date="10.07.2026",
                client="ООО Ромашка",
                address="ул. Ленина, д. 15",
                work_description="Замена блока питания",
                work_volume=2.0,
            ),
            validation_warnings=[
                "Низкая уверенность распознавания (72%)",
                "Расхождение в адресе: фото 'ул. Ленина, д. 15', заявка 'ул. Ленина, д. 15А'",
            ],
        ),
    ),
    "forced_REJECTED": (
        422,
        lambda req: StroybatResponse(
            request_id=req["request_id"],
            status="REJECTED",
            message="Акт отклонён. Требуется исправление и повторная отправка.",
            confidence=0.91,
            recognized_data=RecognizedData(
                act_type=req.get("act_type") or "service_delta",
                act_number=req["act_number"],
                date="10.07.2026",
                client="ООО Ромашка",
                address="ул. Ленина, д. 15",
                work_description="Замена блока питания",
                work_volume=2.0,
            ),
            rejection_reasons=[
                "Номер заявки не найден в данных Стройбата",
                "Расхождение в объёме работ: 20%",
            ],
        ),
    ),
    "forced_ERROR": (
        500,
        lambda req: StroybatResponse(
            request_id=req["request_id"],
            status="ERROR",
            message="Не удалось обработать акт. Попробуйте переснять фото.",
            error_code="OCR_FAILED",
            error_detail="Модель не смогла распознать текст: плохое качество изображения",
        ),
    ),
}


# ── endpoint ────────────────────────────────────────────────────────

@router.post("/process-act")
async def process_act(
    request_id: str = Form(...),
    engineer_id: str = Form(...),
    act_number: str = Form(...),
    image: UploadFile = File(...),
    act_type: Optional[str] = Form(None),
    stroybat_data: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    x_test_mode: Optional[str] = Header(None, alias="X-Test-Mode"),
):
    if not _check_api_key(authorization):
        return _error(request_id, 401, "Неверный API-ключ", "UNAUTHORIZED")

    if not REQUEST_ID_RE.match(request_id):
        return _error(request_id, 400, "Некорректный request_id", "INVALID_REQUEST_ID")

    stroybat_reference = None
    if stroybat_data:
        try:
            parsed = json.loads(stroybat_data)
        except (json.JSONDecodeError, TypeError):
            return _error(request_id, 400, "Поле stroybat_data содержит некорректный JSON", "INVALID_STROYBAT_DATA")
        if not isinstance(parsed, dict):
            return _error(request_id, 400, "Поле stroybat_data должно быть JSON-объектом", "INVALID_STROYBAT_DATA")
        stroybat_reference = parsed

    # reject oversized uploads by header before reading the body into memory
    declared_size = getattr(image, "size", None)
    if declared_size is not None and declared_size > MAX_IMAGE_BYTES:
        return _error(request_id, 413, "Фото превышает допустимый размер (20 МБ)", "IMAGE_TOO_LARGE")

    # read & validate image (с жёстким ограничением, чтобы не буферизовать гигабайты)
    content = await image.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        return _error(request_id, 413, "Фото превышает допустимый размер (20 МБ)", "IMAGE_TOO_LARGE")

    try:
        ext = await asyncio.to_thread(_validate_image, content)
    except ValueError as exc:
        return _error(request_id, 415, "Файл не является допустимым изображением", str(exc))

    filename = f"_incoming_{uuid.uuid4().hex}.{ext}"
    image_path = os.path.join(STATIC_DIR, filename)
    os.makedirs(STATIC_DIR, exist_ok=True)
    with open(image_path, "wb") as f:
        f.write(content)

    base = {
        "request_id": request_id,
        "engineer_id": engineer_id,
        "act_number": act_number,
        "act_type": act_type,
        "image_path": image_path,
        "stroybat_data": stroybat_reference,
    }

    # test mode
    if x_test_mode and x_test_mode in FORCED:
        if APP_ENV != "development":
            os.remove(image_path)
            return _error(request_id, 403, "Тестовый режим отключён", "TEST_MODE_DISABLED")
        base["act_type"] = act_type or _infer_type(act_number)
        base["image_path"] = _rename_stroybat_image(image_path, engineer_id, base["act_type"], ext)
        http_code, fn = FORCED[x_test_mode]
        resp = fn(base)
        payload = resp.model_dump()
        # выдуманные тестовые акты не пишем в БД — иначе они попадут в список оператора и аналитику
        if os.path.exists(base["image_path"]):
            os.remove(base["image_path"])
        return JSONResponse(content=payload, status_code=http_code)

    # real pipeline
    confidence = 0.0
    recognized = None

    integration = get_integration()
    manual_review_enabled = integration.get("manual_review_enabled", False)
    verify_mode = integration.get("verify_mode", "off")
    reference = normalize_reference(stroybat_reference) if verify_mode in ("shadow", "on") else None
    image_sha256 = hashlib.sha256(content).hexdigest()
    hinted = None
    previous_reference = None

    started = time.perf_counter()
    try:
        # тип из запроса влияет на выбор промпта; неизвестное значение игнорируем (оно же имя файла промпта)
        known_type = act_type if act_type in REQUIRED_FIELDS_BY_TYPE else None
        cached = await _cached_reading(request_id, image_sha256) if reference else None
        if cached:
            # то же фото, поля в приложении исправлены: заново читать бланк не нужно, сверяем сохранённые чтения
            recognized, confidence, hinted, previous_reference = cached
            logger.info("Повторная проверка %s без обращения к модели", request_id)
        elif reference:
            recognized, confidence, hinted = await recognize_with_reference(image_path, known_type, reference)
        else:
            recognized, confidence = await recognize(image_path, known_type)
    except Exception as e:
        base["processing_ms"] = round((time.perf_counter() - started) * 1000)
        logger.error("Распознавание %s не удалось: %s", request_id, e)
        base["act_type"] = act_type or _infer_type(act_number)
        base["image_path"] = _rename_stroybat_image(image_path, engineer_id, base["act_type"], ext)
        base["internal_error"] = str(e)  # только в БД для оператора; во внешний ответ не попадает
        if manual_review_enabled:
            result = ValidationResult(
                status="PENDING_REVIEW",
                message="Акт ожидает ручной проверки (сервис распознавания недоступен)",
                confidence=0.0,
                validation_warnings=["Автоматическое распознавание недоступно"],
            )
        else:
            result = ValidationResult(
                status="ERROR",
                message="Сервис распознавания временно недоступен. Повторите отправку позже.",
                confidence=0.0,
                error_code="MODEL_UNAVAILABLE",
            )
        result.validated_at = _now()
        return await _save_and_respond(request_id, result, base)

    base["processing_ms"] = round((time.perf_counter() - started) * 1000)
    logger.info("Распознавание %s: %d мс, уверенность %.2f", request_id, base["processing_ms"], confidence)
    inferred_type = _classify_type(act_type, recognized, act_number)
    base["act_type"] = inferred_type
    base["image_path"] = _rename_stroybat_image(image_path, engineer_id, inferred_type, ext)

    verification = (build_verification(stroybat_reference, hinted, recognized, verify_mode,
                                       previous=previous_reference, image_sha256=image_sha256)
                    if reference else None)
    result: ValidationResult = validate(
        recognized=recognized,
        confidence=confidence,
        act_number=act_number,
        manual_review_enabled=manual_review_enabled,
        act_type=inferred_type,
        stroybat_data=stroybat_reference,
        confidence_threshold=get_processing().get("confidence_threshold", 0.0),
        verification=verification,
    )

    result.validated_at = _now()

    return await _save_and_respond(request_id, result, base)


async def _cached_reading(request_id: str, image_sha256: str):
    """Сохранённые чтения прежней обработки этого request_id, если фото то же: (распознано, уверенность, чтение
    со справочником, прежний справочник). Иначе None, и акт обрабатывается заново."""
    try:
        prior = await get_act_by_request_id(request_id)
    except Exception as exc:
        logger.warning("Не удалось прочитать прежнюю обработку %s: %s", request_id, exc)
        return None
    verification = ((prior or {}).get("validation_result") or {}).get("verification")
    if not isinstance(verification, dict) or verification.get("image_sha256") != image_sha256:
        return None
    hinted, reference, recognized = verification.get("hinted"), verification.get("reference"), prior.get("recognized_data")
    if not (isinstance(hinted, dict) and isinstance(reference, dict) and isinstance(recognized, dict) and recognized):
        return None
    return recognized, float(prior.get("confidence_score") or 0.0), hinted, reference


async def _save_and_respond(
    request_id: str,
    result: ValidationResult,
    base: dict,
):
    issues = _build_issues(result.recognized_data, result.correction_issues)
    payload = {
        "request_id": request_id,
        "status": result.status,
        "message": result.message,
        "confidence": result.confidence,
        "recognized_data": result.recognized_data,
        "validation_warnings": result.validation_warnings,
        "rejection_reasons": result.rejection_reasons,
        "issues": issues,
        "comparison_issues": result.comparison_issues,
        "error_code": result.error_code,
        "error_detail": result.error_detail,
        "validated_at": result.validated_at,
    }

    db_record = {
        **base,
        **payload,
        "confidence": result.confidence,
        "validation_result": {
            "status": result.status,
            "message": result.message,
            "confidence": result.confidence,
            "validation_warnings": result.validation_warnings,
            "rejection_reasons": result.rejection_reasons,
            "issues": issues,
            "comparison_issues": result.comparison_issues,
            "error_code": result.error_code,
            "error_detail": result.error_detail,
            "validated_at": result.validated_at,
            "verification": result.verification,
        },
    }
    if base.get("internal_error"):
        db_record["error_detail"] = base["internal_error"]
    try:
        await save_act(db_record)
    except Exception as e:
        logger.error("save_act failed for %s: %s", request_id, e)
        return _error(request_id, 503, "Не удалось сохранить акт в базу данных", "DB_SAVE_FAILED")

    if result.error_code == "MODEL_UNAVAILABLE":
        # сбой на нашей стороне, а не плохое фото: клиент должен повторить запрос позже
        return JSONResponse(content=payload, status_code=503, headers={"Retry-After": "60"})

    status_map = {
        "ACCEPTED": 200,
        "PENDING_REVIEW": 202,
        "REJECTED": 422,
        "ERROR": 500,
    }
    return JSONResponse(
        content=payload,
        status_code=status_map.get(result.status, 200),
    )


# Признанные типы актов и их метаданные (form_kind → act_type)
ACT_TYPES = {
    "service_order": {"label": "Заказ-наряд (Форма-15)"},
    "service_delta": {"label": "СЗ Дельта"},
    "service_rustelecom": {"label": "СЗ Рустелеком"},
    "reglament_delta": {"label": "РЗ Дельта"},
    "reglament_rustelecom": {"label": "РЗ Рустелеком"},
}

FORM_KIND_TO_TYPE = {
    "order_form15": "service_order",
    "service_dk_delta": "service_delta",
    "service_rustelecom": "service_rustelecom",
    "reglament_dk_delta": "reglament_delta",
    "reglament_rustelecom": "reglament_rustelecom",
}

# Как определять тип по номеру акта (заглушка: по префиксу)
TYPE_PREFIXES = {
    "СЗ": "service_delta",
    "РЗ": "reglament_delta",
}


def _infer_type_from_number(act_number: str) -> Optional[str]:
    if not act_number:
        return None
    n = act_number.strip().upper()
    read_prefix = number_prefix(n)  # «С3…» и латинские буквы приводятся к «СЗ»
    for prefix, act_type in TYPE_PREFIXES.items():
        if n.startswith(prefix) or read_prefix == prefix:
            return act_type
    return None


def _classify_type(explicit: Optional[str], recognized: Optional[dict], act_number: str) -> Optional[str]:
    """
    Порядок: явный параметр → тип, который вернула нейросеть → form_kind → номер акта.
    Нейросеть лучше номера, потому что номер может быть пустым (stub) или написан вручную.
    """
    if explicit and explicit in ACT_TYPES:
        return explicit
    rec = recognized or {}
    rec_type = rec.get("act_type")
    if rec_type in ACT_TYPES:
        return rec_type
    form_kind = rec.get("form_kind")
    if form_kind in FORM_KIND_TO_TYPE:
        return FORM_KIND_TO_TYPE[form_kind]
    rec_number = rec.get("act_number") or act_number
    return _infer_type_from_number(rec_number)


def _infer_type(act_number: str) -> Optional[str]:
    # обратная совместимость
    return _infer_type_from_number(act_number)


def _latin_slug(value: str, fallback: str = "unknown") -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).lower().translate(CYRILLIC_TO_LATIN)
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or fallback


def _rename_stroybat_image(image_path: str, engineer_id: str, act_type: Optional[str], ext: str) -> str:
    """Имя: инженер_тип_YYYYMMDD_HHMMSS[_N].jpg, только латиница/цифры."""
    source = os.path.abspath(image_path)
    if not os.path.exists(source):
        return image_path

    engineer = _latin_slug(engineer_id, "unknown-engineer")
    type_slug = _latin_slug(act_type or "unknown-type", "unknown-type")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    base_name = f"{engineer}_{type_slug}_{timestamp}"
    directory = os.path.dirname(source)
    target = os.path.join(directory, f"{base_name}.{ext}")
    counter = 2
    while os.path.exists(target) and os.path.abspath(target) != source:
        target = os.path.join(directory, f"{base_name}_{counter}.{ext}")
        counter += 1

    if os.path.abspath(target) != source:
        os.replace(source, target)
    return target


# Чем меньше число, тем важнее запись, когда по одному полю несколько замечаний
_REASON_RANK = {"submitted_mismatch": 0, "wrong_document": 0, "missing_row": 0, "extra_row": 0, "unreadable": 1,
                "missing": 1, "submitted_unreadable": 1, "confusable_digits": 1, "partial": 2, "signature_only": 2,
                "blind_disagreement": 2, "ambiguous": 3, "verification_unavailable": 3, "required_missing": 4}
_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}

_GENERIC_FIELD_MESSAGES = [
    ("act_number", "Номер акта/заявки не распознан"),
    ("date", "Дата не распознана"),
    ("client", "Клиент не распознан"),
    ("object_number", "Номер объекта не распознан"),
    ("address", "Адрес не распознан или не читается"),
    ("customer_name", "ФИО заказчика не распознано. Если видна только подпись, попросите написать ФИО разборчиво."),
    ("executor_name", "ФИО исполнителя не распознано. Если видна только подпись, попросите написать ФИО разборчиво."),
    ("items", "Таблица работ/материалов не распознана"),
    ("grand_total", "Итоговая сумма не распознана"),
]


def _build_issues(recognized: Optional[dict], correction_issues: Optional[list[dict]] = None) -> list[dict]:
    """Единый чек-лист для инженера: по одной записи на поле и страницу {field, code, severity, message}.

    Источники: причины статуса (correction_issues), замечания модели, проверка пустых полей и подсказки о качестве фото.
    Если по полю на одной странице несколько замечаний, остаётся самое важное и конкретное.
    """
    candidates: list[dict] = []

    def add(field, code, severity, message, context=None):
        item = {"field": field, "code": code, "severity": severity, "message": message}
        if context and context.get("page_number") is not None:
            item.update(page_number=context.get("page_number"), source_photo_id=context.get("source_photo_id"),
                        side=context.get("side"))
        candidates.append(item)

    for issue in correction_issues or []:
        add(issue.get("field"), issue.get("reason") or "ambiguous", issue.get("severity") or "warning",
            issue.get("message") or "Проверьте поле", issue)
    if recognized:
        for issue in recognized.get("field_issues") or []:
            if isinstance(issue, dict) and issue.get("field") != "image":
                add(issue.get("field"), issue.get("reason") or "ambiguous", "warning",
                    issue.get("message") or "Поле требует проверки", issue)
        for field, message in _GENERIC_FIELD_MESSAGES:
            if recognized.get(field) in (None, "", []):
                add(field, "required_missing", "warning", message)
        for issue in recognized.get("image_quality_issues") or []:
            if isinstance(issue, dict):
                add("image", issue.get("reason") or "blur", "info", issue.get("message") or "Проверьте качество фото",
                    issue)

    best: dict[tuple, dict] = {}
    issues: list[dict] = []
    for item in candidates:
        field = item["field"]
        if not field:  # замечания без поля (например, низкая уверенность) — отдельными записями без повторов
            if item not in issues:
                issues.append(item)
            continue
        key = (field, item.get("page_number"), item.get("source_photo_id"), item.get("side"))
        current = best.get(key)
        rank = (_SEVERITY_RANK.get(item["severity"], 1), _REASON_RANK.get(item["code"], 3))
        if current is None or rank < current["rank"]:
            best[key] = {"item": item, "rank": rank, "pos": current["pos"] if current else len(issues)}
            if current is None:
                issues.append(None)  # место под запись поля, чтобы порядок остался стабильным
    for field, entry in best.items():
        issues[entry["pos"]] = entry["item"]
    return [i for i in issues if i is not None]
