"""Сверка акта с данными заявки Стройбата (схема stroybat_reference_v1), вариант V2-guard.

Модель дважды читает бланк: со справочником заявки (prompt v2) и без него (обычный проход).
Здесь только сравнение, без обращения к модели и к БД. Подробности и цифры: docs/hint_verification.md.

  hinted — чтение со справочником: заголовок плюс sheet_rows/items (все заполненные строки бланка);
  blind  — чтение без справочника, предохранитель от «поддакивания» (модель копирует справочник вместо бланка).

Тексты сравниваются строго (регистр, ё/е, пробелы, знаки не важны), нечёткого допуска нет: он прячет
замену одной буквы. Предохранитель срабатывает только там, где чтение без справочника надёжно: числа в строках
таблицы, цифры адреса, сильно непохожее имя клиента или исполнителя. Номера и дату он не трогает.
"""
from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass
from typing import Any, Optional

from services.postprocess import normalize_date, number_core
from utils.parsing import as_float

SCHEMA = "stroybat_reference_v1"

HEADER_FIELDS = ["act_number", "date", "client", "object_number", "address", "executor_name", "grand_total"]
ITEM_FIELDS = ["code", "name", "quantity", "price", "total"]
NUMERIC_FIELDS = {"grand_total", "quantity", "price", "total"}
NUMBER_FIELDS = {"act_number", "object_number"}  # сверяются по цифрам рукописной части
CONFUSABLE_FIELDS = {"act_number", "object_number", "date"}  # здесь путаница цифр даёт предупреждение
CONFUSABLE_PAIRS = {frozenset("47"), frozenset("17")}  # рукописные 4↔7 и 1↔7 читаются неверно систематически
GUARD_NAME_SIMILARITY = 0.6
ROW_NAME_SIMILARITY = 0.7  # сопоставление строки по наименованию, когда коды не помогли



@dataclass(frozen=True)
class VerifyConfig:
    """Что сверяем и как строго. Чтение со справочником и предохранитель от набора полей не зависят.

    text_similarity — порог сходства для клиента, адреса, исполнителя и наименований при тех же цифрах:
    1.0 — строго после нормализации (по умолчанию: с подсказкой модель читает текст почти без ошибок, а допуск
    прячет замену одной буквы), меньше 1.0 — нечётко.
    """
    header_fields: tuple = ("act_number", "date", "client", "object_number", "address", "grand_total")
    item_fields: tuple = ("code", "quantity", "price", "total")
    text_similarity: float = 1.0


# Все поля, как в исследовании (docs/hint_verification.md)
FULL_CONFIG = VerifyConfig(header_fields=tuple(HEADER_FIELDS), item_fields=tuple(ITEM_FIELDS))


def default_config() -> VerifyConfig:
    """Требования MVP (встреча 08.10.2026): значение сверяется у номеров, клиента, адреса, даты, итога и позиций
    по коду, количеству, цене и сумме; исполнитель и наименования — только наличие. Настраивается через
    VERIFY_FIELDS, VERIFY_ITEM_FIELDS, VERIFY_TEXT_SIMILARITY."""
    base = VerifyConfig()

    def names(env: str, fallback: tuple, allowed: list) -> tuple:
        raw = os.getenv(env)
        return tuple(n for n in (x.strip() for x in raw.split(",")) if n in allowed) if raw else fallback

    try:
        similarity = float(os.getenv("VERIFY_TEXT_SIMILARITY", base.text_similarity))
    except ValueError:
        similarity = base.text_similarity
    return VerifyConfig(names("VERIFY_FIELDS", base.header_fields, HEADER_FIELDS),
                        names("VERIFY_ITEM_FIELDS", base.item_fields, ITEM_FIELDS),
                        min(1.0, max(0.5, similarity)))


# Старые названия из первой версии контракта
_LEGACY_ALIASES = {"engineer_name": "executor_name", "expected_works": "items"}

FIELD_RU = {
    "act_number": "Номер акта",
    "date": "Дата",
    "client": "Клиент",
    "object_number": "Номер объекта",
    "address": "Адрес",
    "executor_name": "Исполнитель",
    "grand_total": "Итог",
    "code": "код",
    "name": "наименование",
    "quantity": "количество",
    "price": "цена",
    "total": "сумма",
}


# --- нормализация -------------------------------------------------------------------------------------------

def norm_text(value: Any) -> str:
    """Регистр, ё/е, пробелы и знаки препинания не важны."""
    return re.sub(r"[^0-9a-zа-я]+", "", str(value).lower().replace("ё", "е")) if value is not None else ""


def digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value)) if value is not None else ""


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def normalize_reference(raw: Any) -> Optional[dict]:
    """Справочник заявки в виде {поле шапки: значение, "items": [строки]} или None, если сверять не с чем.

    Все поля необязательные: чего Стройбат не прислал, то не сверяется. Старые названия
    (engineer_name, expected_works) принимаются; expected_works как текст сверять нечем и он игнорируется.
    """
    if not isinstance(raw, dict):
        return None
    data = {_LEGACY_ALIASES.get(key, key): value for key, value in raw.items()}
    reference: dict = {}
    for name in HEADER_FIELDS:
        value = data.get(name)
        if _empty(value):
            continue
        if name == "date":
            value = normalize_date(value) or str(value)
        reference[name] = value
    rows = data.get("items")
    if isinstance(rows, list):
        items = [{key: row[key] for key in ITEM_FIELDS if not _empty(row.get(key))}
                 for row in rows if isinstance(row, dict)]
        items = [row for row in items if row]
        if items:
            reference["items"] = items
    return reference or None


# --- сравнение значений -------------------------------------------------------------------------------------

def _num(value: Any) -> Optional[float]:
    return as_float(value)


def same(field: str, expected: Any, observed: Any, text_similarity: float = 1.0) -> bool:
    """Сравнение значения поля шапки или ячейки строки; тексты строго, если text_similarity не меньше 1."""
    if field in NUMERIC_FIELDS:
        a, b = _num(expected), _num(observed)
        return a is not None and a == b
    if field in NUMBER_FIELDS:
        core = number_core(expected)
        return core != "" and core == number_core(observed)
    if field == "code":
        return digits(expected) == digits(observed) and norm_text(expected) == norm_text(observed)
    a, b = norm_text(expected), norm_text(observed)
    if a == b:
        return True
    if text_similarity >= 1.0 or field == "date" or not a or not b:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= text_similarity and digits(expected) == digits(observed)


def confusable(field: str, expected: Any, observed: Any) -> bool:
    """Расходятся ли значения только в легко путаемых рукописных цифрах (4↔7, 1↔7)."""
    if field not in CONFUSABLE_FIELDS:
        return False
    a = number_core(expected) if field in NUMBER_FIELDS else digits(expected)
    b = number_core(observed) if field in NUMBER_FIELDS else digits(observed)
    if not a or len(a) != len(b) or a == b:
        return False
    return all(x == y or frozenset((x, y)) in CONFUSABLE_PAIRS for x, y in zip(a, b))


def blind_contradicts(field: str, expected: Any, blind: Any) -> bool:
    """Предохранитель: чтение без справочника противоречит заявке в поле, где оно надёжно."""
    if _empty(blind) or _empty(expected):
        return False
    if field in ("quantity", "price", "total"):
        return _num(blind) is not None and _num(blind) != _num(expected)
    if field == "address":
        return digits(blind) != digits(expected)
    if field in ("client", "executor_name"):
        return difflib.SequenceMatcher(None, norm_text(blind), norm_text(expected)).ratio() < GUARD_NAME_SIMILARITY
    return False


# --- строки таблицы -----------------------------------------------------------------------------------------

def match_rows(expected_rows: list[dict], actual_rows: list[Any]) -> tuple[dict[int, dict], list[dict]]:
    """Каждой ожидаемой строке — прочитанная (по коду, затем по цифрам кода, затем по наименованию);
    плюс прочитанные строки, не сопоставленные ни с одной ожидаемой."""
    used: set[int] = set()
    found: dict[int, dict] = {}
    for step in range(3):
        for i, exp in enumerate(expected_rows):
            if i in found:
                continue
            for j, act in enumerate(actual_rows):
                if j in used or not isinstance(act, dict):
                    continue
                if step == 0:
                    ok = bool(norm_text(exp.get("code"))) and norm_text(exp.get("code")) == norm_text(act.get("code"))
                elif step == 1:
                    ok = bool(digits(exp.get("code"))) and digits(exp.get("code")) == digits(act.get("code"))
                else:
                    a, b = norm_text(exp.get("name")), norm_text(act.get("name"))
                    ok = bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= ROW_NAME_SIMILARITY
                if ok:
                    used.add(j)
                    found[i] = act
                    break
    rest = [a for j, a in enumerate(actual_rows)
            if j not in used and isinstance(a, dict) and (a.get("code") or a.get("name"))]
    return found, rest


def _rows(data: dict) -> list:
    rows = data.get("sheet_rows")
    if rows is None:
        rows = data.get("items")
    return rows if isinstance(rows, list) else []


# --- сверка -------------------------------------------------------------------------------------------------

def _issue(field: str, reason: str, severity: str, message: str, expected: Any, recognized: Any,
           blind: Any = None, row: Optional[int] = None) -> dict:
    issue = {
        "field": field,
        "reason": reason,
        "severity": severity,
        "message": message,
        "recognized_value": recognized,
        "expected_value": expected,
        "blind_value": blind,
    }
    if row is not None:
        issue["row"] = row
    return issue


def _check_value(field: str, label: str, expected: Any, hinted: Any, blind: Any,
                 issue_field: str, row: Optional[int] = None, changed: bool = False,
                 similarity: float = 1.0) -> Optional[dict]:
    """Одно значение: расхождение со справочником, неразборчивое или поддакивание.

    changed — значение исправлено после первой проверки. Чтение со справочником делалось по старой заявке и могло
    перенять старое неверное значение, поэтому для исправленного поля достаточно, чтобы любое из двух чтений
    совпало с новым значением.
    """
    if changed and not _empty(blind) and same(field, expected, blind, similarity):
        return None
    if _empty(hinted):
        return _issue(issue_field, "submitted_unreadable", "warning",
                      f"{label}: на бланке не удалось прочитать, в заявке «{expected}». Проверьте поле",
                      expected, None, blind, row)
    if not same(field, expected, hinted, similarity):
        if confusable(field, expected, hinted):
            return _issue(issue_field, "confusable_digits", "warning",
                          f"{label}: на бланке «{hinted}», в заявке «{expected}». Похожие рукописные цифры (4/7, 1/7), "
                          "проверьте по бланку",
                          expected, hinted, blind, row)
        return _issue(issue_field, "submitted_mismatch", "error",
                      f"{label}: на бланке «{hinted}», в заявке «{expected}»",
                      expected, hinted, blind, row)
    if blind_contradicts(field, expected, blind):
        return _issue(issue_field, "blind_disagreement", "warning",
                      f"{label}: прочитано как в заявке («{expected}»), но независимое чтение бланка даёт «{blind}». "
                      "Проверьте поле",
                      expected, hinted, blind, row)
    return None


def verify(reference: Optional[dict], hinted: dict, blind: Optional[dict] = None,
           previous: Optional[dict] = None, config: Optional[VerifyConfig] = None) -> list[dict]:
    """Замечания по расхождениям между справочником заявки и прочитанным бланком.

    reference — результат normalize_reference. Без справочника сверять нечего: пустой список.
    Без чтения «без справочника» предохранитель не работает и остаётся только строгое сравнение.
    previous — справочник первой проверки того же фото; поля, которые с тех пор исправлены, проверяются мягче
    (см. _check_value).
    """
    if not reference or not isinstance(hinted, dict):
        return []
    config = config or default_config()
    blind = blind if isinstance(blind, dict) else {}
    issues: list[dict] = []
    previous_rows = (previous or {}).get("items") or []

    for field in config.header_fields:
        if field not in reference:
            continue
        changed = previous is not None and previous.get(field) != reference[field]
        issue = _check_value(field, FIELD_RU[field], reference[field], hinted.get(field), blind.get(field), field,
                             changed=changed, similarity=config.text_similarity)
        if issue:
            issues.append(issue)

    expected_rows = reference.get("items")
    if not expected_rows:
        return issues

    actual_rows = _rows(hinted)
    found, extra = match_rows(expected_rows, actual_rows)
    blind_found, _ = match_rows(expected_rows, _rows(blind))
    for i, expected in enumerate(expected_rows):
        number = i + 1
        title = expected.get("code") or expected.get("name") or f"№{number}"
        actual = found.get(i)
        if actual is None:
            issues.append(_issue(f"items[{i}]", "missing_row", "error",
                                 f"Строки «{title}» из заявки нет на бланке", expected, None, row=i))
            continue
        blind_row = blind_found.get(i) or {}
        changed = previous is not None and expected not in previous_rows
        for cell in config.item_fields:
            if cell not in expected:
                continue
            issue = _check_value(cell, f"Строка {number} ({title}), {FIELD_RU[cell]}", expected[cell],
                                 actual.get(cell), blind_row.get(cell), f"items[{i}].{cell}", i, changed,
                                 config.text_similarity)
            if issue:
                issues.append(issue)
    for k, row in enumerate(extra):
        title = row.get("code") or row.get("name")
        issues.append(_issue(f"items_extra[{k}]", "extra_row", "error",
                             f"На бланке есть строка «{title}», которой нет в заявке", None, row))
    return issues


def build_verification(stroybat_data: Any, hinted: Optional[dict], blind: Optional[dict], mode: str,
                       previous: Optional[dict] = None, image_sha256: Optional[str] = None,
                       config: Optional[VerifyConfig] = None) -> Optional[dict]:
    """Результат сверки для сохранения вместе с актом. None — сверять не с чем или сверка выключена.

    Хранится и чтение со справочником: по нему повторная проверка после исправления прорабом проходит без модели.
    """
    reference = normalize_reference(stroybat_data)
    if mode not in ("shadow", "on") or not reference:
        return None
    if hinted is None:
        issues = [_issue("verification", "verification_unavailable", "warning",
                         "Не удалось сверить акт с данными заявки автоматически. Проверьте поля вручную",
                         None, None)]
    else:
        issues = verify(reference, hinted, blind, previous, config)
    return {"schema": SCHEMA, "mode": mode, "reference": reference, "hinted": hinted, "issues": issues,
            "image_sha256": image_sha256}
