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

from services.postprocess import normalize_date, number_core, number_prefix
from utils.parsing import as_float

SCHEMA = "stroybat_reference_v1"

HEADER_FIELDS = ["act_number", "date", "client", "object_number", "address", "executor_name", "grand_total"]
REFERENCE_FIELDS = HEADER_FIELDS + ["contract_number", "executor_org"]
ITEM_FIELDS = ["code", "name", "quantity", "price", "total"]
NUMERIC_FIELDS = {"grand_total", "quantity", "price", "total"}
NUMBER_FIELDS = {"act_number", "object_number"}  # сверяются по цифрам рукописной части
TASK_PREFIXES = {1: "МЗ", 2: "СЗ", 3: "РЗ", 4: "ОЗ"}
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
API_V2_CONFIG = VerifyConfig(
    header_fields=("act_number", "date", "object_number", "contract_number", "client", "address",
                   "executor_org", "grand_total"),
    item_fields=tuple(ITEM_FIELDS),
)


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
    "contract_number": "Номер договора",
    "address": "Адрес",
    "executor_name": "Исполнитель",
    "executor_org": "Юридическое лицо исполнителя",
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


def _without_postal_code(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    return re.sub(r"(?<!\d)\d{6}(?!\d)", "", value)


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
    for name in REFERENCE_FIELDS:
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


def same(field: str, expected: Any, observed: Any, text_similarity: float = 1.0,
         task_type: int | None = None) -> bool:
    """Сравнение значения поля шапки или ячейки строки; тексты строго, если text_similarity не меньше 1."""
    if field in NUMERIC_FIELDS:
        a, b = _num(expected), _num(observed)
        return a is not None and a == b
    if field in NUMBER_FIELDS:
        core = number_core(expected)
        if core == "" or core != number_core(observed):
            return False
        if field == "act_number" and task_type in TASK_PREFIXES:
            prefix = number_prefix(observed)
            return not prefix or prefix == TASK_PREFIXES[task_type]
        return True
    if field == "code":
        return digits(expected) == digits(observed) and norm_text(expected) == norm_text(observed)
    if field == "address":
        expected = _without_postal_code(expected)
        observed = _without_postal_code(observed)
    a, b = norm_text(expected), norm_text(observed)
    if a == b:
        return True
    if text_similarity >= 1.0 or field == "date" or not a or not b:
        return False
    expected_digits = digits(_without_postal_code(expected)) if field == "address" else digits(expected)
    observed_digits = digits(_without_postal_code(observed)) if field == "address" else digits(observed)
    return (difflib.SequenceMatcher(None, a, b).ratio() >= text_similarity
            and expected_digits == observed_digits)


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
        return digits(_without_postal_code(blind)) != digits(_without_postal_code(expected))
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
                 similarity: float = 1.0, task_type: int | None = None) -> Optional[dict]:
    """Одно значение: расхождение со справочником, неразборчивое или поддакивание.

    changed — значение исправлено после первой проверки. Чтение со справочником делалось по старой заявке и могло
    перенять старое неверное значение, поэтому для исправленного поля достаточно, чтобы любое из двух чтений
    совпало с новым значением.
    """
    if changed and not _empty(blind) and same(field, expected, blind, similarity, task_type):
        return None
    if _empty(hinted):
        return _issue(issue_field, "submitted_unreadable", "warning",
                      f"{label}: на бланке не удалось прочитать, в заявке «{expected}». Проверьте поле",
                      expected, None, blind, row)
    if not same(field, expected, hinted, similarity, task_type):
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


def reference_missing_issues(raw: Any) -> list[dict]:
    if not isinstance(raw, dict):
        return []
    issues = []
    for field in (*API_V2_CONFIG.header_fields, "items"):
        if raw.get(field) is None:
            issues.append(_issue(field, "reference_missing", "warning",
                                 f"В эталоне заявки отсутствует значение «{FIELD_RU.get(field, 'Позиции')}»; сверка поля пропущена",
                                 None, None))
    rows = raw.get("items")
    if isinstance(rows, list):
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            for cell in ITEM_FIELDS:
                if row.get(cell) is None:
                    issues.append(_issue(f"items[{index}].{cell}", "reference_missing", "warning",
                                         f"В позиции {index + 1} эталона отсутствует «{FIELD_RU[cell]}»; сверка ячейки пропущена",
                                         None, None, row=index))
    return issues


def _tm_reference_total(rows: list[dict]) -> float:
    total = 0.0
    for row in rows:
        if not norm_text(row.get("code")).startswith("тм"):
            continue
        value = _num(row.get("total"))
        if value is None:
            price, quantity = _num(row.get("price")), _num(row.get("quantity"))
            value = price * quantity if price is not None and quantity is not None else 0.0
        total += value
    return total


def _special_item_check(expected: dict, actual: dict, cell: str, index: int,
                        tm_total: float) -> tuple[bool, Optional[dict]]:
    code = norm_text(expected.get("code"))
    value = actual.get(cell)
    if code.startswith("тм") and cell in ("price", "total") and not _empty(value):
        number = _num(value)
        if number is not None:
            if number != 0:
                return True, _issue(f"items[{index}].{cell}", "tm_nonzero", "error",
                                    f"Строка {index + 1} с кодом ТМ должна иметь нулевую стоимость",
                                    0, value, row=index)
            return True, None
    if code.startswith("усл") and cell == "total" and tm_total > 0:
        expected_total, actual_total = _num(expected.get(cell)), _num(value)
        if (expected_total is not None and actual_total is not None
                and abs(actual_total - expected_total - tm_total) < 0.005):
            return True, _issue(f"items[{index}].{cell}", "tm_included", "info",
                                f"В стоимость услуги включена стоимость ТМЦ {tm_total}",
                                expected.get(cell), value, row=index)
    return False, None


_WORD_NUMBERS = {
    "ноль": 0, "один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4,
    "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
    "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14,
    "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18,
    "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50,
    "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90,
    "сто": 100, "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500,
    "шестьсот": 600, "семьсот": 700, "восемьсот": 800, "девятьсот": 900,
}


def words_to_number(value: Any) -> Optional[int]:
    if _empty(value):
        return None
    total = current = 0
    for word in re.findall(r"[а-яё]+", str(value).lower().replace("ё", "е")):
        if word in ("тысяча", "тысячи", "тысяч", "тысячу"):
            total += (current or 1) * 1000
            current = 0
        elif word in _WORD_NUMBERS:
            current += _WORD_NUMBERS[word]
        elif word not in ("рубль", "рубля", "рублей", "руб", "копейка", "копейки", "копеек", "коп"):
            return None
    return total + current


def _amount_value(value: Any) -> Optional[float]:
    number = _num(value)
    if number is not None:
        return number
    words = words_to_number(value)
    return float(words) if words is not None else None


def _amount_issues(hinted: dict, blind: dict) -> list[dict]:
    back = blind.get("back")
    if not isinstance(back, dict) or _empty(back.get("cost_rub")):
        return []
    total = _num(hinted.get("grand_total"))
    if total is None:
        total = _num(blind.get("grand_total"))
    if total is None:
        return []
    rub = _amount_value(back.get("cost_rub"))
    kop = 0.0 if _empty(back.get("cost_kop")) else _amount_value(back.get("cost_kop"))
    recognized = {"cost_rub": back.get("cost_rub"), "cost_kop": back.get("cost_kop")}
    if rub is None or kop is None:
        return [_issue("back.cost_rub", "amount_unreadable", "warning",
                       "Сумму прописью на обороте не удалось разобрать для сверки с числовым итогом",
                       total, recognized)]
    amount = rub + kop / 100
    if abs(amount - total) >= 0.005:
        return [_issue("back.cost_rub", "amount_words_mismatch", "error",
                       f"Сумма прописью на обороте ({amount}) не совпадает с числовым итогом ({total})",
                       total, recognized)]
    return []


def _individual(value: Any) -> bool:
    text = " ".join(str(value or "").lower().replace("ё", "е").split())
    if not text:
        return False
    if re.match(r"^ип\W", text):
        return True
    return not re.match(r"^(ооо|ао|пао|зао|оао|чоп|чоо|нко|фонд|гу|мбу|мку|администрация)\W", text)


def _passport_issues(reference: dict, hinted: dict, blind: dict) -> list[dict]:
    client = reference.get("client") or hinted.get("client") or blind.get("client")
    if not _individual(client):
        return []
    back = blind.get("back") if isinstance(blind.get("back"), dict) else {}
    issues = []
    for field in ("passport_series", "passport_number"):
        if _empty(back.get(field)):
            issues.append(_issue(f"back.{field}", "passport_missing", "error",
                                 "Для физического лица на обороте должны быть заполнены паспортные данные",
                                 "заполнено", back.get(field)))
    return issues


def _document_issues(reference: dict, hinted: dict, blind: dict) -> list[dict]:
    return _amount_issues(hinted, blind) + _passport_issues(reference, hinted, blind)


def verify(reference: Optional[dict], hinted: dict, blind: Optional[dict] = None,
           previous: Optional[dict] = None, config: Optional[VerifyConfig] = None,
           task_type: int | None = None) -> list[dict]:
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
                             changed=changed, similarity=config.text_similarity, task_type=task_type)
        if issue:
            issues.append(issue)

    expected_rows = reference.get("items")
    if not expected_rows:
        if task_type is not None:
            issues.extend(_document_issues(reference, hinted, blind))
        return issues

    actual_rows = _rows(hinted)
    found, extra = match_rows(expected_rows, actual_rows)
    blind_found, _ = match_rows(expected_rows, _rows(blind))
    tm_total = _tm_reference_total(expected_rows) if task_type is not None else 0.0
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
            handled, special = _special_item_check(expected, actual, cell, i, tm_total)
            if handled:
                if special:
                    issues.append(special)
                continue
            issue = _check_value(cell, f"Строка {number} ({title}), {FIELD_RU[cell]}", expected[cell],
                                 actual.get(cell), blind_row.get(cell), f"items[{i}].{cell}", i, changed,
                                 config.text_similarity, task_type)
            if issue:
                issues.append(issue)
    for k, row in enumerate(extra):
        title = row.get("code") or row.get("name")
        issues.append(_issue(f"items_extra[{k}]", "extra_row", "error",
                             f"На бланке есть строка «{title}», которой нет в заявке", None, row))
    if task_type is not None:
        issues.extend(_document_issues(reference, hinted, blind))
    return issues


def build_verification(stroybat_data: Any, hinted: Optional[dict], blind: Optional[dict], mode: str,
                       previous: Optional[dict] = None, image_sha256: Optional[str] = None,
                       config: Optional[VerifyConfig] = None, task_type: int | None = None) -> Optional[dict]:
    """Результат сверки для сохранения вместе с актом. None — сверять не с чем или сверка выключена.

    Хранится и чтение со справочником: по нему повторная проверка после исправления прорабом проходит без модели.
    """
    reference = normalize_reference(stroybat_data)
    if mode not in ("shadow", "on") or not reference:
        return None
    if task_type is not None and config is None:
        config = API_V2_CONFIG
    if hinted is None:
        issues = [_issue("verification", "verification_unavailable", "warning",
                         "Не удалось сверить акт с данными заявки автоматически. Проверьте поля вручную",
                         None, None)]
    else:
        issues = verify(reference, hinted, blind, previous, config, task_type)
    if task_type is not None:
        issues = reference_missing_issues(stroybat_data) + issues
    return {"schema": SCHEMA, "mode": mode, "reference": reference, "hinted": hinted, "issues": issues,
            "image_sha256": image_sha256}
