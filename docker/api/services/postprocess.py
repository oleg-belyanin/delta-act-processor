"""Постобработка распознанного акта: то, что делает код, а не модель.

Модель не обязана чистить свой вывод, поэтому защита стоит здесь: пустые линейки бланка и строка
«ИТОГО» в таблице, повтор одной строки, латинские буквы внутри русских слов, потерянный печатный
префикс номера. Правила детерминированы и ничего не угадывают: что не удаётся привести уверенно,
остаётся как прочитано. Исходные значения изменённых полей сохраняются в `raw_values`.

Подход и часть правил перенесены из OCR_INSPECTOR (svodka/parse.py::_clean_raw_rows,
spravka_rows.is_total_label, normalize_values.fix_latin_in_cyrillic; см. FORMA13_ALGORITHM.md §6–7).
"""
from __future__ import annotations

import datetime
import logging
import re
from typing import Any, Optional

from services import form_schema
from utils.parsing import as_float

logger = logging.getLogger("act_processor.postprocess")

# ── номера «СЗ 11-10001» / «ОБ 120-3000» ────────────────────────────────────────────────────────

# «СЗ» и «ОБ» напечатаны на бланке, рукописные только цифры. Модель часто теряет префикс или читает
# «З» как цифру 3 («С312-20002»). Канон — вид из контракта Стройбата: «СЗ12-20001», «ОБ121-3001».
ACT_PREFIXES = {"СЗ": "service", "РЗ": "reglament"}
OBJECT_PREFIX = "ОБ"
_HOMOGLYPHS = str.maketrans({
    "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М", "O": "О", "P": "Р", "T": "Т",
    "X": "Х", "Y": "У", "3": "З",
})
_NUMBER_RE = re.compile(r"^\s*(?P<prefix>(?:[A-Za-zА-Яа-яЁё]{2,3}|[A-Za-zА-Яа-яЁё]3?)?)\s*[-–—:./№]?\s*(?P<a>\d+)\s*[-–—_.:/ ]+\s*(?P<b>\d+)\s*$")


def _norm_prefix(prefix: str) -> str:
    return prefix.upper().replace("Ё", "Е").translate(_HOMOGLYPHS)


def split_number(value: Any) -> Optional[tuple[str, str, str]]:
    """(префикс как на бланке, первая группа цифр, вторая) или None, если значение не похоже на номер.

    Цифра 3 сразу после букв префикса — это «З», прочитанная как цифра: «С312-20002» → («СЗ», "79", "64212").
    """
    if value is None:
        return None
    text = str(value).strip()
    match = _NUMBER_RE.match(text)
    if not match:
        return None
    return _norm_prefix(match["prefix"]), match["a"], match["b"]


_DATE_RE = re.compile(r"^\s*(\d{1,2})[.\-/ ](\d{1,2})[.\-/ ](\d{2}|\d{4})\s*$")
_ISO_DATE_RE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$")


def normalize_date(value: Any) -> str | None:
    """Дата → ДД.ММ.ГГГГ или None, если это не существующая календарная дата."""
    if value is None:
        return None
    text = str(value)
    iso = _ISO_DATE_RE.match(text)
    if iso:
        year, month, day = (int(g) for g in iso.groups())
    else:
        match = _DATE_RE.match(text)
        if not match:
            return None
        day, month, year = (int(g) for g in match.groups())
        if year < 100:
            year += 2000
    try:
        datetime.date(year, month, day)
    except ValueError:
        return None
    return f"{day:02d}.{month:02d}.{year:04d}"


def number_core(value: Any) -> str:
    """Только цифры номера — то, что написано от руки. По ним сверяются номера с разными префиксами."""
    if value is None:
        return ""
    parts = split_number(value)
    if parts:
        return parts[1] + parts[2]
    return re.sub(r"\D", "", str(value))


def number_prefix(value: Any) -> str:
    """Канонический префикс номера («СЗ», «РЗ», «ОБ») или пустая строка."""
    parts = split_number(value)
    return parts[0] if parts else ""


def act_prefix_for(act_type: Optional[str], form_kind: Optional[str] = None) -> Optional[str]:
    """Какой префикс напечатан на бланке акта этого типа."""
    for kind in (act_type, form_kind):
        for prefix, family in ACT_PREFIXES.items():
            if kind and str(kind).startswith(family):
                return prefix
    return None


def canonical_number(value: Any, allowed: set[str], default_prefix: Optional[str]) -> Any:
    """Номер в каноне «{префикс}{a}-{b}». Прочитанный префикс из allowed сохраняется, отсутствующий
    восстанавливается из default_prefix. Чужой префикс или нестандартный вид — значение не трогаем."""
    parts = split_number(value)
    if not parts:
        return value
    prefix, a, b = parts
    if prefix and prefix not in allowed:
        return value
    prefix = prefix or default_prefix or ""
    return f"{prefix}{a}-{b}"


# ── таблица ───────────────────────────────────────────────────────────────────────────────────

_TOTAL_WORD_RE = re.compile(r"^\s*(итого|всего)", re.IGNORECASE)
ITEM_KEYS = ("code", "name", "unit", "price", "quantity", "total")


def _blank(value: Any) -> bool:
    return value is None or not str(value).strip()


def is_total_label(text: Any) -> bool:
    return not _blank(text) and bool(_TOTAL_WORD_RE.match(str(text)))


def clean_items(items: Any, grand_total: Any) -> tuple[list[dict], list[dict]]:
    """Убирает из таблицы то, что не является строкой акта. Возвращает (строки, замечания).

    - пустая линейка бланка (нет ни наименования, ни кода, ни суммы) — молча: терять нечего;
    - строка «ИТОГО»/«Всего», а также строка, где есть только сумма и она равна «Итого», — молча:
      итог уже есть в grand_total;
    - подряд идущий полный повтор строки — с замечанием: изредка это две настоящие одинаковые услуги.
    """
    if not isinstance(items, list):
        return items, []
    grand = as_float(grand_total)
    kept: list[dict] = []
    issues: list[dict] = []
    dropped = {"blank": 0, "total": 0}
    for item in items:
        if not isinstance(item, dict):
            continue
        if all(_blank(item.get(k)) for k in ("name", "code", "total")):
            dropped["blank"] += 1
            continue
        only_total = all(_blank(item.get(k)) for k in ("name", "code", "price", "quantity"))
        if is_total_label(item.get("name")) or is_total_label(item.get("code")) or (
                only_total and grand is not None and as_float(item.get("total")) == grand):
            dropped["total"] += 1
            continue
        if kept and all(kept[-1].get(k) == item.get(k) for k in ITEM_KEYS):
            issues.append({"field": "items", "reason": "ambiguous", "observed_fragment": str(item.get("name") or item.get("code")),
                           "message": "Строка таблицы прочитана дважды подряд, повтор убран. Проверьте число строк по фото"})
            continue
        kept.append(item)
    if dropped["blank"] or dropped["total"]:
        logger.info("Таблица: убрано пустых линеек %d, строк итога %d", dropped["blank"], dropped["total"])
    return kept, issues


def table_checks(data: dict, tolerance: float = 1.0) -> dict:
    """Самопроверка таблицы по избыточности самого бланка, без исправлений.

    rows_bad — номера строк (с 1), где цена × количество ≠ сумма; total_check — сумма строк против
    «Итого»: "ok" / "mismatch" / "unknown" (не хватает данных — не судим)."""
    items = data.get("items") if isinstance(data.get("items"), list) else []
    rows_bad: list[int] = []
    totals: list[Optional[float]] = []
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        price, qty, total = as_float(item.get("price")), as_float(item.get("quantity")), as_float(item.get("total"))
        if price is not None and qty is not None and total is not None and abs(price * qty - total) > tolerance:
            rows_bad.append(i)
        totals.append(total)
    grand = as_float(data.get("grand_total"))
    rows_sum = round(sum(totals), 2) if totals and all(t is not None for t in totals) else None
    if grand is None or rows_sum is None:
        total_check = "unknown"
    else:
        total_check = "ok" if abs(grand - rows_sum) <= tolerance else "mismatch"
    return {"rows_bad": rows_bad, "rows_sum": rows_sum, "grand_total": grand, "total_check": total_check}


# ── латиница в русских словах ─────────────────────────────────────────────────────────────────

# Подмены, которые реально встречаются у VLM: латинская буква того же вида внутри кириллического слова.
# Чисто латинские слова (марки, модели оборудования) не трогаются.
_LATIN_IN_WORD = str.maketrans({
    "a": "а", "c": "с", "e": "е", "i": "и", "o": "о", "p": "р", "r": "р", "x": "х", "y": "у", "k": "к", "m": "м",
    "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М", "O": "О", "P": "Р", "T": "Т", "X": "Х", "Y": "У",
})
TEXT_FIELDS = form_schema.TEXT_FIELDS


def fix_latin_in_cyrillic(text: Any) -> Any:
    if not isinstance(text, str):
        return text

    def fix_word(match: re.Match) -> str:
        word = match.group(0)
        if re.search(r"[а-яА-ЯёЁ]", word) and re.search(r"[a-zA-Z]", word):
            return word.translate(_LATIN_IN_WORD)
        return word

    return re.sub(r"[a-zA-Zа-яА-ЯёЁ]+", fix_word, text)


_CODE_RE = re.compile(r"^([A-Za-zА-Яа-яЁё]{2,4})([-–—]\s*\d.*)$")  # дефис обязателен: «CR123A» — не код, а марка


def fix_item_code(code: Any) -> Any:
    """Код позиции: буквы кодов на бланке кириллические («УСЛ-01-01», «ТМ-00005»), а модель часто пишет похожие
    латинские. Меняются только латинские буквы, похожие на русские, и только в буквенной части кода;
    что не похоже на код, остаётся как есть. Регистр не трогаем: так написано на бланке."""
    if not isinstance(code, str):
        return code
    match = _CODE_RE.match(code.strip())
    if not match:
        return code
    letters, rest = match.groups()
    if not re.search(r"[a-zA-Z]", letters):
        return code
    return letters.translate(_LATIN_IN_WORD) + rest


# ── флажки ────────────────────────────────────────────────────────────────────────────────────

LIST_FIELDS = form_schema.LIST_FIELDS


def as_list(value: Any) -> Any:
    """Отмеченные флажки по контракту — список; модель иногда отдаёт одну строку «а, б»."""
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,;\n]", value) if part.strip()] or None
    return value


# ── точка входа ───────────────────────────────────────────────────────────────────────────────

def postprocess(result: dict, act_type: Optional[str] = None) -> dict:
    """Применяет правила к результату распознавания (после приведения ключей, даты и итога)."""
    raw: dict[str, Any] = dict(result.get("raw_values") or {})
    issues = list(result.get("field_issues") or [])

    def setv(field: str, new: Any) -> None:
        old = result.get(field)
        if new != old:
            raw.setdefault(field, old)
            result[field] = new

    items, item_issues = clean_items(result.get("items"), result.get("grand_total"))
    if isinstance(items, list):
        items = [{**i, "name": fix_latin_in_cyrillic(i.get("name")), "code": fix_item_code(i.get("code"))}
                 if isinstance(i, dict) else i for i in items]
        if items != result.get("items"):
            raw.setdefault("items", result.get("items"))
            result["items"] = items
    issues.extend(item_issues)

    for field in TEXT_FIELDS:
        setv(field, fix_latin_in_cyrillic(result.get(field)))
    for field in LIST_FIELDS:
        if isinstance(result.get(field), str):
            result[field] = as_list(result[field])  # тот же смысл в типе контракта — не изменение прочтения

    if form_schema.NUMBER_PREFIXES:  # у бланков с печатными префиксами («СЗ», «ОБ»); Форма-15 их не имеет
        act_prefix = act_prefix_for(act_type or result.get("act_type"), result.get("form_kind"))
        setv("act_number", canonical_number(result.get("act_number"), set(ACT_PREFIXES), act_prefix))
        setv("object_number", canonical_number(result.get("object_number"), {OBJECT_PREFIX}, OBJECT_PREFIX))

    result["field_issues"] = issues
    if raw:
        result["raw_values"] = raw
    return result
