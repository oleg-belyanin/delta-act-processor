import asyncio
import base64
import io
import json
import logging
import os
import re
import tempfile
import weakref
from pathlib import Path
from typing import Any, Optional

import httpx
from PIL import Image, ImageOps

from services import form_schema
from services.confidence_service import estimate_confidence
from services import image_quality
from services.postprocess import normalize_date as _normalize_date
from services.prompt_template import render_prompt
from services.postprocess import number_core, number_prefix, postprocess
from utils.parsing import as_bool as _as_bool
from utils.parsing import to_number as _to_number
from services.sheet_service import rectify_sheet
from services.settings_service import get_neural as get_neural_settings
from services.settings_service import get_processing as get_processing_settings

logger = logging.getLogger("act_processor.ocr")

OCR_OLLAMA_NUM_CTX = int(os.getenv("OCR_OLLAMA_NUM_CTX", "8192"))


# Счётчики вызовов нейросети (число вызовов, токены) — для отчётов замеров, на работу не влияют
CALL_STATS = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}


def _record_usage(data: dict) -> None:
    usage = data.get("usage") or {}
    CALL_STATS["calls"] += 1
    CALL_STATS["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
    CALL_STATS["completion_tokens"] += int(usage.get("completion_tokens") or 0)


def _recognize_attempts() -> int:
    from_settings = get_processing_settings().get("ocr_attempts", 0)
    return max(1, from_settings or int(os.getenv("OCR_RECOGNIZE_ATTEMPTS", "2")))


def _ocr_timeout() -> float:
    from_settings = get_processing_settings().get("ocr_timeout", 0)
    return float(from_settings or os.getenv("OCR_TIMEOUT", "300"))


def _ocr_error_message(exc: Exception, url: str) -> str:
    raw = str(exc)
    if isinstance(exc, httpx.ConnectError):
        return f"LLM-шлюз или сервис нейросети недоступен ({url}). Проверьте сетевой маршрут и состояние модели."
    if isinstance(exc, httpx.RemoteProtocolError):
        return f"Соединение с сервисом нейросети ({url}) оборвано. Повторите запрос после восстановления сервиса."
    if isinstance(exc, httpx.TimeoutException):
        return f"Сервис нейросети ({url}) не ответил за отведённое время. Возможна перегрузка модели."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return f"LLM-шлюз отклонил ключ OCR (HTTP 401). Проверьте LLM_GATEWAY_API_KEY."
        if code == 403:
            return f"LLM-шлюз запретил доступ к модели (HTTP 403). Проверьте права ключа OCR."
        if code == 429:
            return f"LLM-шлюз ограничил частоту запросов (HTTP 429). Повторите запрос позже."
        if code == 500:
            return f"Сервис нейросети ({url}) вернул внутреннюю ошибку (HTTP 500)."
        if code == 503:
            return f"Сервис нейросети ({url}) временно недоступен (HTTP 503). Повторите запрос позже."
        if code == 400:
            return f"Сервис нейросети ({url}) отклонил запрос (HTTP 400). Проверьте max_tokens и параметры модели."
        return f"Сервис нейросети ({url}) вернул ошибку HTTP {code}."
    if isinstance(exc, EmptyOCRResponse):
        return f"Нейросеть ({url}) вернула пустой ответ. Попробуйте ещё раз."
    if isinstance(exc, json.JSONDecodeError):
        return "Нейросеть вернула нечитаемый ответ (не JSON). Попробуйте ещё раз."
    if isinstance(exc, KeyError):
        return "Нейросеть вернула ответ неожиданной структуры. Проверьте совместимость модели."
    return f"Не удалось распознать акт: {raw}"


VLLM_URL_ENV = os.getenv("VLLM_URL", "")
MODEL_NAME_ENV = os.getenv("VLLM_MODEL", "")
DEFAULT_LLM_GATEWAY_URL = "https://llmgate.delta.local:8443"
DEFAULT_LLM_GATEWAY_MODEL = "qwen3.8-ocr"
OCR_PROMPT_FILE = os.getenv("OCR_PROMPT_FILE")
PROMPT_DIR = Path(os.getenv("OCR_PROMPT_DIR", "/app/prompts"))
DEFAULT_PROMPT_NAME = form_schema.PROMPT_NAME
OCR_VERIFY_PROMPT_FILE = os.getenv("OCR_VERIFY_PROMPT_FILE")
DEFAULT_VERIFY_PROMPT_NAME = form_schema.VERIFY_PROMPT_NAME
_fallback_warned = False
OCR_PROVIDER = os.getenv("OCR_PROVIDER", "auto").lower()


def _max_image_side() -> int:
    """0 = без ресайза. Настройка из UI перебивает env."""
    s = get_neural_settings()
    return int(s.get("max_image_side") or 0) or int(os.getenv("OCR_MAX_IMAGE_SIDE", "1600"))


def _openai_max_tokens() -> int:
    s = get_neural_settings()
    return int(s.get("max_tokens") or 0) or int(os.getenv("OCR_OPENAI_MAX_TOKENS", "1500"))


def _region_max_tokens() -> int:
    return min(_openai_max_tokens(), int(os.getenv("OCR_REGION_MAX_TOKENS", "700")))


BLIND_MODES = ("full+zones", "zones", "full")
# служебные поля бланка: в режиме «только зоны» полный проход, который их возвращал, не выполняется
FORM_DEFAULTS = form_schema.FORM_DEFAULTS
_semaphores: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _blind_mode() -> str:
    """Как читается бланк без справочника: полный проход и зоны (как раньше), только зоны или только полный проход."""
    mode = os.getenv("OCR_BLIND_MODE", "full+zones").strip().lower()
    return mode if mode in BLIND_MODES else "full+zones"


def _max_inflight() -> int:
    """Сколько вызовов модели может быть в полёте одновременно (на процесс API); остальные ждут очереди здесь,
    а не по таймауту внутри vLLM."""
    try:
        return max(1, int(os.getenv("OCR_MAX_INFLIGHT", "4")))
    except ValueError:
        return 4


def _inflight_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _semaphores.get(loop)
    if semaphore is None:
        semaphore = _semaphores[loop] = asyncio.Semaphore(_max_inflight())
    return semaphore


def _region_passes_enabled() -> bool:
    s = get_neural_settings()
    if s.get("region_passes") is not None:
        return bool(s["region_passes"])
    return os.getenv("OCR_REGION_PASSES", "true").lower() == "true"

ISSUE_REASONS = {"missing", "unreadable", "partial", "ambiguous", "signature_only", "cropped", "glare", "blur", "wrong_document"}
REGIONS = form_schema.REGIONS
ZONES_ONLY_BOXES = form_schema.ZONES_ONLY_BOXES

# Дописывается к промпту следующей попытки, если ответ не разобрался как JSON: при temperature 0
# повтор того же промпта возвращает тот же битый ответ.
JSON_RETRY_SUFFIX = "\n\nПредыдущий ответ не удалось разобрать как JSON. Верни строго один JSON-объект по описанной схеме, без пояснений и без markdown."

FALLBACK_PROMPT = """Ты OCR/VLM-модуль для Формы-15 (Заказ-наряд). Верни только JSON. Никогда не угадывай. Дата только ДД.ММ.ГГГГ. Подпись не является ФИО. Для неясных полей верни null и field_issues."""


class EmptyOCRResponse(ValueError):
    pass


def _endpoint_config() -> tuple[str, str]:
    gateway_url = os.getenv("LLM_GATEWAY_BASE_URL", "").strip()
    if gateway_url:
        model = os.getenv("LLM_GATEWAY_MODEL", "").strip() or DEFAULT_LLM_GATEWAY_MODEL
        return gateway_url.rstrip("/"), model
    settings = get_neural_settings()
    legacy_url = settings.get("vllm_url") or VLLM_URL_ENV
    if legacy_url:
        model = settings.get("model") or MODEL_NAME_ENV or "qwen3-vl"
        return legacy_url, model
    model = os.getenv("LLM_GATEWAY_MODEL", "").strip() or DEFAULT_LLM_GATEWAY_MODEL
    return DEFAULT_LLM_GATEWAY_URL, model


def _chat_completions_url(base_url: str) -> str:
    base_url = base_url.rstrip("/")
    suffix = "/chat/completions" if base_url.endswith("/v1") else "/v1/chat/completions"
    return base_url + suffix


def _tls_verify() -> bool | str:
    return os.getenv("LLM_GATEWAY_CA_CERT", "").strip() or True


def _get_prompt(act_type: str | None = None, side: str = "front") -> str:
    """
    Промпт под тип акта. Подготовка к нескольким формам:
    /app/prompts/{act_type}_prompt.txt (например service_delta_prompt.txt),
    иначе общий OCR_PROMPT_FILE (по умолчанию {PROMPT_DIR}/form15_order_front_prompt.txt),
    иначе встроенный fallback с предупреждением в логе.
    Сейчас (этап 1) тип один — используется общий промпт.
    """
    if side == "back":
        path = PROMPT_DIR / form_schema.BACK_PROMPT_NAME
        if not path.exists():
            raise RuntimeError(f"Файл промпта оборота не найден: {path}")
        return render_prompt(path.read_text(encoding="utf-8").strip(), path.parent)
    if act_type:
        typed = PROMPT_DIR / f"{act_type}_prompt.txt"
        if typed.exists():
            return render_prompt(typed.read_text(encoding="utf-8").strip(), PROMPT_DIR)
    prompt_file = Path(OCR_PROMPT_FILE) if OCR_PROMPT_FILE else PROMPT_DIR / DEFAULT_PROMPT_NAME
    if prompt_file.exists():
        return render_prompt(prompt_file.read_text(encoding="utf-8").strip(), prompt_file.parent)
    global _fallback_warned
    if not _fallback_warned:
        # без полного промпта модель не знает схему ответа — качество резко падает
        logger.warning("Файл промпта %s не найден, используется однострочный FALLBACK_PROMPT", prompt_file)
        _fallback_warned = True
    return FALLBACK_PROMPT


def _extract_json(text: str) -> dict:
    text = text.strip()
    if not text:
        raise EmptyOCRResponse("Пустой ответ нейросети")
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    candidate = match.group() if match else text
    result = json.loads(candidate, strict=False)
    if not isinstance(result, dict):
        raise ValueError("Ответ нейросети не является JSON-объектом")
    return _normalize_result(result)


def _normalize_result(result: dict) -> dict:
    result.pop("field_confidence", None)
    legacy_warnings = result.pop("warnings", None) or []
    issues = result.get("field_issues")
    if not isinstance(issues, list):
        issues = []
    for warning in legacy_warnings:
        issues.append({"field": None, "reason": "ambiguous", "observed_fragment": None, "message": str(warning)})
    result["field_issues"] = _normalize_issues(issues)
    result["schema_version"] = form_schema.SCHEMA_VERSION
    return result


def _normalize_issues(issues: list) -> list[dict]:
    normalized = []
    seen = set()
    for issue in issues:
        if isinstance(issue, str):
            item = {"field": None, "reason": "ambiguous", "observed_fragment": None, "message": issue}
        elif isinstance(issue, dict):
            reason = str(issue.get("reason") or "ambiguous")
            if reason not in ISSUE_REASONS:
                reason = "ambiguous"
            item = {
                "field": issue.get("field") or None,
                "reason": reason,
                "observed_fragment": issue.get("observed_fragment") or None,
                "message": str(issue.get("message") or "Поле требует проверки"),
            }
        else:
            continue
        key = (item["field"], item["reason"], item["message"])
        if key not in seen:
            normalized.append(item)
            seen.add(key)
    return normalized


# Что сказать инженеру, если лист на фото не нашёлся (отчёт sheet_service.rectify_sheet)
SHEET_ISSUES = {
    "sheet_not_found": "Лист акта не найден в кадре. Снимите акт целиком на контрастном фоне.",
    "sheet_too_small": "Лист занимает малую часть кадра. Снимите акт ближе, чтобы он заполнил кадр.",
}


def assess_image_quality(image_path: str, sheet_report: Optional[dict] = None) -> list[dict]:
    """Подсказки о качестве снимка. Меряется выровненный лист: фон кадра искажает яркость и резкость."""
    with Image.open(image_path) as image:
        _, issues = image_quality.assess(ImageOps.exif_transpose(image).convert("RGB"))
    reason = (sheet_report or {}).get("reason")
    if reason in SHEET_ISSUES:
        issues.append({"field": "image", "reason": "cropped", "observed_fragment": reason, "message": SHEET_ISSUES[reason]})
    return issues


def _prepare_image(image: Image.Image, max_side: int | None = None) -> bytes:
    if max_side is None:
        max_side = _max_image_side()
    image = ImageOps.exif_transpose(image)  # учитываем поворот с телефона
    image = image.convert("RGB")
    width, height = image.size
    if max_side > 0 and max(width, height) > max_side:
        scale = max_side / max(width, height)
        image = image.resize((int(width * scale), int(height * scale)), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=95)
    return buffer.getvalue()


def _encode_image(image_path: str, max_side: int | None = None) -> str:
    with Image.open(image_path) as image:
        return base64.b64encode(_prepare_image(image, max_side)).decode("ascii")


def _crop_autocontrast_enabled() -> bool:
    """Автоконтраст кропов зон. Для замера влияния на чтение (OCR_INSPECTOR: на фото нейтрален)."""
    return os.getenv("OCR_CROP_AUTOCONTRAST", "true").lower() != "false"


def _encode_crop(image_path: str, box: tuple[float, float, float, float]) -> str:
    with Image.open(image_path) as image:
        image = ImageOps.exif_transpose(image)
        width, height = image.size
        crop = image.crop((int(box[0] * width), int(box[1] * height), int(box[2] * width), int(box[3] * height)))
        crop = crop.convert("RGB")
        if _crop_autocontrast_enabled():
            crop = ImageOps.autocontrast(crop, cutoff=1)
        if max(crop.size) < 1600:
            scale = 1600 / max(crop.size)
            crop = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.LANCZOS)
        return base64.b64encode(_prepare_image(crop, 2048)).decode("ascii")


# Модель может придумать свои имена ключей (document_id вместо act_number и т.п.).
# Значения при этом, как правило, верные — нормализуем ключи к целевой схеме.
KEY_ALIASES = form_schema.KEY_ALIASES

ITEM_KEY_ALIASES: dict[str, list[str]] = {
    "code": ["code", "item_code"],
    "name": ["name", "item_description", "item_name"],
    "unit": ["unit"],
    "price": ["price"],
    "quantity": ["quantity"],
    "total": ["total", "total_price"],
}

BOOL_TARGETS = set(form_schema.BOOL_FIELDS)


def _normalize_item(item: Any) -> dict:
    if not isinstance(item, dict):
        return {}
    out: dict = {}
    for target, aliases in ITEM_KEY_ALIASES.items():
        for alias in aliases:
            if alias in item and _has_value(item[alias]):
                out[target] = item[alias]
                break
    for num_field in ("price", "quantity", "total"):
        if num_field in out:
            out[num_field] = _to_number(out[num_field])
    return out


def _postprocess(result: dict) -> dict:
    """Приводит date и grand_total к контракту. Что привести не удалось — null и замечание, а не мусор в ответе."""
    issues = list(result.get("field_issues") or [])
    for date_field in form_schema.DATE_FIELDS:
        raw_date = result.get(date_field)
        if _has_value(raw_date):
            normalized = _normalize_date(raw_date)
            if normalized is None:
                issues.append({"field": date_field, "reason": "unreadable", "observed_fragment": str(raw_date),
                               "message": "Дата не распознана как ДД.ММ.ГГГГ"})
            result[date_field] = normalized
    raw_total = result.get("grand_total")
    if _has_value(raw_total):
        number = _to_number(raw_total)
        if not isinstance(number, (int, float)) or isinstance(number, bool):
            issues.append({"field": "grand_total", "reason": "unreadable", "observed_fragment": str(raw_total),
                           "message": "Итоговая сумма не распознана как число"})
            number = None
        result["grand_total"] = number
    result["field_issues"] = _normalize_issues(issues)
    return result


def _normalize_keys(data: dict) -> dict:
    if not isinstance(data, dict):
        return {}
    out: dict = {}
    for target, aliases in KEY_ALIASES.items():
        for alias in aliases:
            if alias in data and _has_value(data[alias]):
                val = data[alias]
                if target in BOOL_TARGETS and not isinstance(val, bool):
                    val = _as_bool(val)
                out[target] = val
                break
    items = data.get("items")
    if isinstance(items, list):
        out["items"] = [_normalize_item(i) for i in items]
    elif "items" in out and isinstance(out["items"], list):
        out["items"] = [_normalize_item(i) for i in out["items"]]
    for target in KEY_ALIASES:
        out.setdefault(target, None)  # контракт: непрочитанное поле приходит как null, а не пропадает
    if "field_issues" in data:
        out["field_issues"] = _normalize_issues(data["field_issues"])
    # пробрасываем служебные поля, иначе качество фото теряется
    if "image_quality_issues" in data:
        out["image_quality_issues"] = _normalize_issues(data["image_quality_issues"])
    if "schema_version" in data:
        out["schema_version"] = data["schema_version"]
    return out


def _rectify_enabled() -> bool:
    return os.getenv("OCR_RECTIFY", "true").lower() != "false"


def _prepare_sheet(image_path: str) -> tuple[str, bool, dict]:
    """Выравнивает лист (перспектива, поворот) и возвращает (путь к рабочему файлу, временный ли он, отчёт).

    Временный файл нужно удалить. Зонные кропы режут кадр по фиксированным долям высоты,
    поэтому им нужен ровный лист во весь кадр.
    """
    if not _rectify_enabled():
        return image_path, False, {"applied": False, "reason": "disabled"}
    with Image.open(image_path) as source:
        rectified, report = rectify_sheet(ImageOps.exif_transpose(source).convert("RGB"))
    logger.info("Выравнивание листа %s: %s", image_path, report)
    if not report.get("applied"):
        return image_path, False, report
    handle = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
    handle.close()
    rectified.save(handle.name, format="JPEG", quality=95)
    return handle.name, True, report


async def recognize(image_path: str, act_type: str | None = None) -> tuple[dict, float]:
    result, confidence, _ = await _recognize(image_path, act_type, None)
    return result, confidence


async def recognize_with_reference(image_path: str, act_type: str | None, reference: dict) -> tuple[dict, float, Optional[dict]]:
    """recognize() плюс чтение того же бланка со справочником заявки (промпт v2, см. docs/hint_verification.md).

    Обычное чтение остаётся основным результатом и предохранителем от «поддакивания», чтение со справочником
    возвращается отдельно. Не удалось выполнить проход со справочником — третий элемент None, акт всё равно распознан.
    """
    return await _recognize(image_path, act_type, reference)


async def recognize_page(image_path: str, act_type: str | None, reference: dict | None,
                         side: str | None) -> tuple[dict, float, Optional[dict]]:
    return await _recognize(image_path, act_type, reference, side, include_heading=True)


async def _recognize(image_path: str, act_type: str | None, reference: dict | None,
                     side: str | None = "front", include_heading: bool = False) -> tuple[dict, float, Optional[dict]]:
    prompt = _get_prompt(act_type) if side == "front" else _get_prompt(act_type, side)
    hinted = None
    url, model = _endpoint_config()
    provider = OCR_PROVIDER
    if provider == "auto":
        provider = "ollama" if "11434" in url or "ollama" in url else "openai"

    # тяжёлая работа PIL/OpenCV — в thread pool, чтобы не блокировать event loop
    work_path, is_temp, sheet_report = await asyncio.to_thread(_prepare_sheet, image_path)
    try:
        quality_issues = await asyncio.to_thread(assess_image_quality, work_path, sheet_report)  # по выровненному листу
        img_b64 = await asyncio.to_thread(_encode_image, work_path)

        mode = _blind_mode()
        regions = {} if side == "back" else REGIONS
        run_full = side == "back" or mode in ("full+zones", "full")
        region_ran = bool(regions) and (mode == "zones" or (mode == "full+zones" and _region_passes_enabled()))

        async def read_zone(name: str, config: dict) -> dict:
            box = ZONES_ONLY_BOXES.get(name, config["box"]) if mode == "zones" else config["box"]
            crop_b64 = await asyncio.to_thread(_encode_crop, work_path, box)
            return await _recognize_once(_region_prompt(config["prompt"], config["fields"]), crop_b64, work_path,
                                         url, model, provider, _region_max_tokens())

        # все вызовы акта зависят только от изображения, поэтому идут одновременно (ограничитель — _inflight_semaphore)
        calls: dict[str, Any] = {}
        if run_full:
            calls["full"] = _recognize_once(prompt, img_b64, work_path, url, model, provider, _openai_max_tokens())
        if region_ran:
            for name, config in regions.items():
                calls[f"zone:{name}"] = read_zone(name, config)
        if reference:
            verify_prompt = _verify_prompt(reference) if side == "front" else _verify_prompt(reference, side)
            calls["hinted"] = _recognize_once(verify_prompt, img_b64, work_path, url, model, provider,
                                              _openai_max_tokens())
        outcome = dict(zip(calls, await asyncio.gather(*calls.values(), return_exceptions=True)))

        if run_full:
            if isinstance(outcome["full"], BaseException):
                raise outcome["full"]
            full = outcome["full"]
        else:
            full = dict(FORM_DEFAULTS)
        if region_ran:
            merged = 0
            for name, config in regions.items():
                partial = outcome[f"zone:{name}"]
                if isinstance(partial, BaseException):
                    logger.warning("Region OCR %s failed: %s", name, partial)
                    continue
                try:
                    full = _merge_region(full, partial, config["fields"])  # порядок слияния прежний: шапка, таблица, подвал
                    merged += 1
                except Exception as exc:
                    logger.warning("Region OCR %s failed: %s", name, exc)
            if not run_full and not merged:
                raise RuntimeError("Не удалось прочитать ни одну зону бланка")
        if reference:
            hinted = outcome["hinted"]
            if isinstance(hinted, BaseException):
                logger.warning("Проход со справочником %s не удался: %s", image_path, hinted)
                hinted = None
    finally:
        if is_temp:
            Path(work_path).unlink(missing_ok=True)

    # качество фото — подсказка инженеру, на статус акта не влияет
    full["image_quality_issues"] = quality_issues
    full["field_issues"] = _normalize_issues(full.get("field_issues") or [])
    cross_check = full.pop("_cross_check", None) if region_ran and run_full else None  # без полного прохода сравнивать не с чем
    if side == "back":
        result = _postprocess_back(full)
        checked = ("act_date", "order_number", "customer_signature_present")
        confidence = 0.99 * sum(result.get(field) is not None for field in checked) / len(checked)
        details = "оборот: полнота ключевых полей"
    else:
        result = postprocess(_postprocess(_normalize_keys(full)), act_type)
        confidence, details = estimate_confidence(result, cross_check)
    if include_heading:
        result["document_heading"] = full.get("document_heading")
    logger.info("Уверенность %s: %.2f %s", image_path, confidence, details)
    return result, confidence, hinted


def _postprocess_back(data: dict) -> dict:
    result = {"schema_version": form_schema.BACK_SCHEMA_VERSION, **form_schema.BACK_FORM_DEFAULTS}
    issues = list(data.get("field_issues") or [])
    for field in form_schema.BACK_TARGET_FIELDS:
        value = data.get(field)
        if field in form_schema.BACK_BOOL_FIELDS and value is not None:
            value = _as_bool(value)
        if field in form_schema.BACK_DATE_FIELDS and value not in (None, ""):
            raw = value
            value = _normalize_date(value)
            if value is None:
                issues.append({"field": field, "reason": "unreadable", "observed_fragment": str(raw),
                               "message": "Дата не распознана как ДД.ММ.ГГГГ"})
        result[field] = value
    result["field_issues"] = _normalize_issues(issues)
    result["image_quality_issues"] = data.get("image_quality_issues") or []
    return result


def _verify_prompt(reference: dict, side: str = "front") -> str:
    """Промпт v2: справочник заявки подставляется вместо {{EXPECTED}}, модель только читает бланк."""
    if side == "back":
        prompt = _get_prompt("service_order", "back")
        return prompt + "\n\nЭталонные данные заявки для сверки, а не для копирования:\n" + json.dumps(
            reference, ensure_ascii=False, indent=2
        )
    path = Path(OCR_VERIFY_PROMPT_FILE) if OCR_VERIFY_PROMPT_FILE else PROMPT_DIR / DEFAULT_VERIFY_PROMPT_NAME
    return path.read_text(encoding="utf-8").replace("{{EXPECTED}}", json.dumps(reference, ensure_ascii=False, indent=2))


def _is_retryable_ocr_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {429, 500, 503}
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)):
        return True
    return isinstance(exc, (ValueError, KeyError, IndexError))


async def _recognize_once(prompt: str, img_b64: str, image_path: str, url: str, model: str, provider: str, max_tokens: int) -> dict:
    attempts = _recognize_attempts()
    attempt_prompt = prompt
    for attempt in range(attempts):
        try:
            async with _inflight_semaphore():  # на повтор и паузу между попытками слот не занимается
                if provider == "ollama":
                    content = await _call_ollama(attempt_prompt, img_b64, url, model, max_tokens)
                else:
                    content = await _call_openai_compatible(attempt_prompt, img_b64, image_path, url, model, max_tokens)
            return _extract_json(content)
        except Exception as exc:
            if isinstance(exc, ValueError):  # не JSON, пустой ответ, не объект
                attempt_prompt = prompt + JSON_RETRY_SUFFIX
            msg = _ocr_error_message(exc, url)
            logger.warning("OCR attempt %d/%d failed for %s: %s", attempt + 1, attempts, image_path, msg)
            if attempt + 1 >= attempts or not _is_retryable_ocr_error(exc):
                raise RuntimeError(msg) from exc
            delay = min(2 ** attempt, 8)
            if (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 500
                    and provider != "ollama"):
                smaller_side = max(640, _max_image_side() // 2)
                logger.info("Retrying %s at %dpx", image_path, smaller_side)
                img_b64 = await asyncio.to_thread(_encode_image, image_path, smaller_side)
            await asyncio.sleep(delay)


def _region_prompt(task: str, fields: list[str]) -> str:
    return f"""Ты распознаешь увеличенный фрагмент Формы-15. {task}
Верни только JSON с ключами: {json.dumps(fields + ['field_issues'], ensure_ascii=False)}.
Дата только ДД.ММ.ГГГГ. Не угадывай. Для неясного значения верни null и field_issues.
Подпись не является ФИО. Не вычисляй числа."""


def _merge_region(full: dict, region: dict, fields: list[str]) -> dict:
    """Арбитраж полного и зонного проходов.

    Зона снята в большем разрешении, поэтому её непустое значение приоритетнее,
    но предупреждения полного прохода не теряются, а расхождение проходов
    само становится предупреждением — иначе уверенная галлюцинация зоны
    тихо заменит честное «не читается».
    """
    conflicts: list[dict] = []
    stats = full.setdefault("_cross_check", {"compared": 0, "agreed": 0})  # для оценки уверенности, наружу не уходит
    for field in fields:
        new = region.get(field)
        if not _has_value(new):
            # не затираем значение полного прохода пустым значением зоны
            continue
        old = full.get(field)
        if _has_value(old):
            stats["compared"] += 1
        if field == "items":
            if _has_value(old) and isinstance(old, list) and isinstance(new, list) and len(new) < len(old):
                # кроп таблицы мог обрезать строки — оставляем полный список
                conflicts.append(_merge_issue(field, "partial", f"{len(new)} строк в зоне из {len(old)}",
                                              "Число строк таблицы в проходах различается"))
                continue
            if _has_value(old):
                stats["agreed"] += 1
        elif _has_value(old):
            if _norm_value(field, old) != _norm_value(field, new):
                conflicts.append(_merge_issue(field, "ambiguous", str(old),
                                              "Полный и зонный проходы прочитали поле по-разному"))
            else:
                stats["agreed"] += 1
                if field in ("act_number", "object_number") and number_prefix(old) and not number_prefix(new):
                    continue  # цифры те же, а префикс сохранил только полный проход
        full[field] = new
    full["field_issues"] = _normalize_issues(
        (full.get("field_issues") or []) + (region.get("field_issues") or []) + conflicts
    )
    return full


def _merge_issue(field: str, reason: str, fragment: str, message: str) -> dict:
    return {"field": field, "reason": reason, "observed_fragment": fragment, "message": message}


def _norm_value(field: str, value: Any) -> str:
    """Сравнимое представление значения: «да»/True, «500»/500.0 и регистр не считаются расхождением."""
    if field in BOOL_TARGETS:
        return str(_as_bool(value))
    if field in ("act_number", "object_number"):
        # печатный префикс «СЗ»/«ОБ» зона часто теряет — это не расхождение прочтений
        return number_core(value) or str(value)
    if field == "grand_total":
        number = _to_number(value)
        if isinstance(number, (int, float)):
            return str(float(number))
    if isinstance(value, (list, dict)):
        return re.sub(r"[^0-9a-zа-я]+", "", json.dumps(value, ensure_ascii=False, sort_keys=True).lower().replace("ё", "е"))
    return re.sub(r"[^0-9a-zа-я]+", "", str(value).lower().replace("ё", "е"))


def _has_value(value: Any) -> bool:
    if value in (None, ""):
        return False
    if isinstance(value, list):
        return len(value) > 0
    return True


async def _call_ollama(prompt: str, img_b64: str, url: str, model: str, max_tokens: int) -> str:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "messages": [{"role": "user", "content": prompt, "images": [img_b64]}],
        "options": {"temperature": 0.0, "num_predict": max_tokens, "num_ctx": OCR_OLLAMA_NUM_CTX},
    }
    async with httpx.AsyncClient(timeout=_ocr_timeout()) as client:
        response = await client.post(f"{url}/api/chat", json=payload)
        response.raise_for_status()
        data = response.json()
    return data.get("message", {}).get("content", "")


def _message_text(data: dict) -> str:
    """Текст ответа: content бывает строкой, списком частей или None (например, при reasoning/отказе)."""
    content = data["choices"][0]["message"].get("content")
    if content is None:
        return ""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content)


async def _call_openai_compatible(prompt: str, img_b64: str, image_path: str, url: str, model: str, max_tokens: int) -> str:
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}},
                {"type": "text", "text": prompt},
            ],
        }],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    api_key = os.getenv("LLM_GATEWAY_API_KEY", "").strip()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient(timeout=_ocr_timeout(), verify=_tls_verify()) as client:
        response = await client.post(_chat_completions_url(url), json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()
    _record_usage(data)
    return _message_text(data)
