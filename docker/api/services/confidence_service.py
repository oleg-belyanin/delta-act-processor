"""Оценка уверенности распознавания по проверяемым признакам.

Это не вероятность правильности и не самооценка модели: число собирается из того, что можно
проверить по результату — все ли ключевые поля прочитаны, есть ли по ним замечания, сошлись ли
полный и зонные проходы, бьётся ли арифметика таблицы, валидна ли дата. Годится для сравнения
актов между собой (сортировка очереди проверки, средняя по инженеру), но не как «процент точности».
"""
import re
from typing import Any, Optional

from services import form_schema
from utils.parsing import as_float

# (поле, вес): вклад в итог пропорционален весу
FIELD_WEIGHTS: dict[str, float] = form_schema.FIELD_WEIGHTS

# насколько замечание обесценивает поле: 0 — поле не засчитано, 1 — замечание ничего не стоит
REASON_CREDIT: dict[str, float] = {
    "missing": 0.0,
    "unreadable": 0.0,
    "wrong_document": 0.0,
    "cropped": 0.2,
    "partial": 0.4,
    "ambiguous": 0.5,
    "signature_only": 0.6,   # подпись есть, ФИО нет — известный и ожидаемый случай
}
DEFAULT_REASON_CREDIT = 0.5

NO_CROSS_CHECK_FACTOR = 0.90      # зонных проходов не было — перепроверки нет
ARITHMETIC_FACTOR = 0.85
BAD_DATE_FACTOR = 0.80
WRONG_DOCUMENT_CAP = 0.10
MAX_CONFIDENCE = 0.99             # 1.0 обещать нельзя
DATE_RE = re.compile(r"^(0[1-9]|[12]\d|3[01])\.(0[1-9]|1[0-2])\.(20\d{2})$")
TOLERANCE = 0.02                  # допуск арифметики: копейки и округление


def estimate_confidence(data: dict, cross_check: Optional[dict] = None) -> tuple[float, dict]:
    """Возвращает (оценка 0..1, детали для лога).

    cross_check: {"compared": N, "agreed": M} — сколько полей прочитали оба прохода и сколько из них совпало.
    None — зонные проходы не выполнялись.
    """
    issues_by_field = _issues_by_field(data.get("field_issues"))
    details: dict[str, Any] = {}

    earned = total = 0.0
    for field, weight in FIELD_WEIGHTS.items():
        total += weight
        earned += weight * _field_credit(field, data.get(field), issues_by_field.get(field, []))
    score = earned / total if total else 0.0
    details["fields"] = round(score, 3)

    if cross_check is None:
        score *= NO_CROSS_CHECK_FACTOR
        details["cross_check"] = "none"
    elif cross_check.get("compared"):
        agreement = cross_check["agreed"] / cross_check["compared"]
        score *= 0.85 + 0.15 * agreement     # полное согласие — без штрафа, полное расхождение — −15%
        details["cross_check"] = round(agreement, 3)

    if not _arithmetic_consistent(data):
        score *= ARITHMETIC_FACTOR
        details["arithmetic"] = "mismatch"
    date = data.get("date")
    if date and not DATE_RE.match(str(date).strip()):
        score *= BAD_DATE_FACTOR
        details["date"] = "bad_format"

    if any(i.get("reason") == "wrong_document" for issues in issues_by_field.values() for i in issues) or _has_global(data, "wrong_document"):
        score = min(score, WRONG_DOCUMENT_CAP)
        details["wrong_document"] = True

    return round(max(0.0, min(score, MAX_CONFIDENCE)), 2), details


def _issues_by_field(issues: Any) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for issue in issues if isinstance(issues, list) else []:
        if isinstance(issue, dict) and issue.get("field"):
            result.setdefault(issue["field"], []).append(issue)
    return result


def _has_global(data: dict, reason: str) -> bool:
    issues = data.get("field_issues")
    return any(isinstance(i, dict) and not i.get("field") and i.get("reason") == reason for i in (issues if isinstance(issues, list) else []))


def _has_value(value: Any) -> bool:
    return value not in (None, "", [])


def _field_credit(field: str, value: Any, issues: list[dict]) -> float:
    if not _has_value(value):
        return 0.0
    credit = 1.0
    for issue in issues:
        credit = min(credit, REASON_CREDIT.get(issue.get("reason"), DEFAULT_REASON_CREDIT))
    return credit


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.01, TOLERANCE * max(abs(a), abs(b)))


def _arithmetic_consistent(data: dict) -> bool:
    """price × quantity = total по строкам и сумма строк = grand_total. Чего не хватает для проверки — не штрафуем."""
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return True
    totals = []
    for item in items:
        if not isinstance(item, dict):
            continue
        price, qty, total = as_float(item.get("price")), as_float(item.get("quantity")), as_float(item.get("total"))
        if price is not None and qty is not None and total is not None and not _close(price * qty, total):
            return False
        if total is not None:
            totals.append(total)
    grand = as_float(data.get("grand_total"))
    if grand is not None and totals and len(totals) == len(items) and not _close(sum(totals), grand):
        return False
    return True
