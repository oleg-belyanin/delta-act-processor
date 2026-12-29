from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from services import form_schema
from services.postprocess import number_core, number_prefix, table_checks
from services.verification_service import norm_text as _norm_text

# Допуск арифметики таблицы, руб.: копейки и округление цены
AMOUNT_TOLERANCE_RUB = 1.0


@dataclass
class ValidationResult:
    status: str
    message: str
    confidence: Optional[float] = None
    recognized_data: Optional[dict] = None
    validation_warnings: list[str] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    comparison_issues: list[dict[str, Any]] = field(default_factory=list)
    verification: Optional[dict[str, Any]] = None  # сверка с данными заявки: чтения и замечания, для БД
    correction_issues: list[dict[str, Any]] = field(default_factory=list)  # структурированные причины статуса
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    validated_at: Optional[str] = None


# Обязательные поля по типу акта. По мере добавления форм расширяем словарь.
REQUIRED_FIELDS_BY_TYPE: dict[str, list[str]] = {
    form_schema.FORM_DEFAULTS["act_type"]: form_schema.REQUIRED_FIELDS,
    # типы Формы-13 (выведена из работы) — для актов, уже лежащих в БД
    "service_delta": ["act_number", "date", "client", "completed_works"],
    "service_rustelecom": ["act_number", "date", "client", "completed_works"],
    "reglament_delta": ["act_number", "date", "client"],
    "reglament_rustelecom": ["act_number", "date", "client"],
}
DEFAULT_REQUIRED_FIELDS = form_schema.REQUIRED_FIELDS

FIELD_RU = {**form_schema.FIELD_RU, "completed_works": "Выполненные работы"}


def validate(
    recognized: Optional[dict],
    confidence: float,
    act_number: str,
    manual_review_enabled: bool = False,
    act_type: Optional[str] = None,
    stroybat_data: Optional[dict[str, Any]] = None,
    confidence_threshold: float = 0.0,
    verification: Optional[dict[str, Any]] = None,
    status_by_severity: bool = False,
) -> ValidationResult:
    if not recognized:
        return ValidationResult(
            status="ERROR",
            message="Не удалось распознать текст. Проверьте качество фото.",
            error_code="OCR_FAILED",
            error_detail="Модель вернула пустой результат",
            confidence=confidence,
            recognized_data=recognized,
        )

    comparison_issues = compare_with_submitted(recognized, act_number)
    comparison_issues.extend(compare_with_stroybat_data(recognized, stroybat_data, verification))
    correction_issues = _required_field_issues(recognized, act_type)
    correction_issues.extend(issue for issue in comparison_issues if issue["severity"] in {"warning", "error"})
    correction_issues.extend(_ocr_field_issues(recognized))
    correction_issues.extend(table_issues(recognized, verification))
    if confidence_threshold > 0 and confidence < confidence_threshold:
        correction_issues.append({
            "field": None,
            "reason": "low_confidence",
            "severity": "warning",
            "message": f"Низкая уверенность распознавания ({confidence:.2f} при пороге {confidence_threshold:.2f}). Проверьте все поля",
            "recognized_value": None,
            "expected_value": None,
        })
    correction_issues = _dedupe_by_field(correction_issues)

    if correction_issues:
        if status_by_severity:
            status = "REJECTED" if any(issue.get("severity") == "error" for issue in correction_issues) else "PENDING_REVIEW"
        else:
            status = "PENDING_REVIEW" if manual_review_enabled else "REJECTED"
        pending = status == "PENDING_REVIEW"
        message = "Акт ожидает ручной проверки" if pending else "Проверьте распознанные данные и исправьте акт"
        texts = [issue["message"] for issue in correction_issues]
        return ValidationResult(
            status=status,
            message=message,
            confidence=confidence,
            recognized_data=recognized,
            validation_warnings=texts if pending else [],
            rejection_reasons=[] if pending else texts,
            comparison_issues=comparison_issues,
            correction_issues=correction_issues,
            verification=verification,
        )

    return ValidationResult(
        status="ACCEPTED",
        message="Акт распознан",
        confidence=confidence,
        recognized_data=recognized,
        comparison_issues=comparison_issues,
        verification=verification,
    )


def compare_with_submitted(recognized: dict, submitted_number: str = "") -> list[dict[str, Any]]:
    """Сверка распознанного номера акта с номером, переданным Стройбатом."""
    issues: list[dict[str, Any]] = []
    rec_number = recognized.get("act_number")
    if submitted_number and rec_number and not same_act_number(submitted_number, rec_number):
        issues.append({
            "field": "act_number",
            "reason": "submitted_mismatch",
            "severity": "error",
            "message": "Номер на фото не совпадает с номером, переданным Стройбатом",
            "recognized_value": rec_number,
            "expected_value": submitted_number,
        })
    return issues


def same_act_number(submitted: Any, recognized: Any) -> bool:
    """Номера совпадают, если совпали рукописные цифры. Префикс напечатан на бланке и модель его
    часто теряет или читает «З» как «3», поэтому он сравнивается, только если есть с обеих сторон."""
    sub_core, rec_core = number_core(submitted), number_core(recognized)
    if not sub_core or not rec_core:
        return _norm_text(submitted) == _norm_text(recognized)
    if sub_core != rec_core:
        return False
    sub_prefix, rec_prefix = number_prefix(submitted), number_prefix(recognized)
    return not (sub_prefix and rec_prefix and sub_prefix != rec_prefix)


def table_issues(recognized: dict, verification: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """Бланк сам себя проверяет: сумма строк против «Итого» и цена × количество против суммы строки.
    Значения не исправляются — расхождение бывает и ошибкой чтения, и ошибкой заполнения бланка."""
    checks = table_checks(recognized, AMOUNT_TOLERANCE_RUB)
    included_rows = {issue.get("row") + 1 for issue in (verification or {}).get("issues") or []
                     if issue.get("reason") == "tm_included" and issue.get("row") is not None}
    checks["rows_bad"] = [row for row in checks["rows_bad"] if row not in included_rows]
    issues = []
    if checks["total_check"] == "mismatch":
        issues.append({
            "field": "grand_total",
            "reason": "items_total_mismatch",
            "severity": "warning",
            "message": f"Сумма строк таблицы ({_money(checks['rows_sum'])}) не равна «Итого» ({_money(checks['grand_total'])}). Проверьте суммы",
            "recognized_value": checks["grand_total"],
            "expected_value": checks["rows_sum"],
        })
    if checks["rows_bad"]:
        rows = ", ".join(str(i) for i in checks["rows_bad"])
        issues.append({
            "field": "items",
            "reason": "row_arithmetic",
            "severity": "warning",
            "message": f"Цена × количество не равно сумме в строке таблицы: {rows}. Проверьте числа",
            "recognized_value": None,
            "expected_value": None,
        })
    return issues


def _money(value: Optional[float]) -> str:
    if value is None:
        return "—"
    text = f"{value:,.2f}".replace(",", " ")
    return (text[:-3] if text.endswith(".00") else text).replace(".", ",")


def compare_with_stroybat_data(recognized: dict, stroybat_data: Optional[dict[str, Any]],
                               verification: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """Сверка с данными заявки Стройбата. Само сравнение и предохранитель: services/verification_service.py.

    В режиме shadow замечания считаются и сохраняются (ValidationResult.verification), но в ответ не попадают.
    """
    if not isinstance(verification, dict) or verification.get("mode") != "on":
        return []
    return list(verification.get("issues") or [])


def _required_field_issues(recognized: dict, act_type: Optional[str]) -> list[dict[str, Any]]:
    required = REQUIRED_FIELDS_BY_TYPE.get(act_type or "", DEFAULT_REQUIRED_FIELDS)
    issues = []
    for field in required:
        value = recognized.get(field)
        if value in (None, "", []):
            issues.append({
                "field": field,
                "reason": "required_missing",
                "severity": "warning",
                "message": f"Обязательное поле не распознано: {FIELD_RU.get(field, field)}",
                "recognized_value": None,
                "expected_value": None,
            })
    return issues


def _dedupe_by_field(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    result = []
    for issue in issues:
        key = (issue.get("field"), issue.get("reason"), issue.get("page_number"),
               issue.get("source_photo_id"), issue.get("side"))
        if key in seen:
            continue
        seen.add(key)
        result.append(issue)
    return result


def _ocr_field_issues(recognized: dict) -> list[dict[str, Any]]:
    result = []
    for issue in recognized.get("field_issues") or []:
        # качество фото — подсказка, а не причина отказа
        if not isinstance(issue, dict) or issue.get("field") == "image":
            continue
        result.append({
            "field": issue.get("field"),
            "reason": issue.get("reason") or "ambiguous",
            "severity": "warning",
            "message": issue.get("message") or "Поле требует проверки",
            "recognized_value": issue.get("observed_fragment"),
            "expected_value": None,
            "page_number": issue.get("page_number"),
            "source_photo_id": issue.get("source_photo_id"),
            "side": issue.get("side"),
        })
    return result
