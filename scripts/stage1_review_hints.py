"""Подсказки проверяющему эталонов Формы-15: что в черновике разметки сомнительно и что подтверждается другой стороной.

На обороте листа («Акт о приеме выполненных работ») второй раз написаны номер и дата заказ-наряда, договор,
стороны, ФИО и сумма. Совпадение двух записей — довод в пользу прочтения, расхождение — повод посмотреть на фото.
Каждая сторона проверяется по СВОЕМУ фото; значение одной стороны по другой НЕ исправляется: стороны на бланке
расходятся и сами.

build_hints(front, back)      -> подсказки к лицевой стороне (back — разметка оборота или None);
build_back_hints(back, front) -> подсказки к обороту (front — разметка лицевой или None).
Результат: {ключ: {"status": "check" | "ok" | "", "text": str}}. Ключи — имена полей, "items[N]" (с 1) и
"items_count" (только лицевая), как в скрытом столбце J книги проверки.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docker" / "api"))
from services.postprocess import normalize_date, table_checks  # noqa: E402

CHECK, OK = "check", "ok"
# пометки, которые совпадение с оборотом не снимает: значение прочитано не целиком
HARD_REASONS = {"partial", "unreadable", "cropped", "glare", "blur"}

# ── сумма прописью ────────────────────────────────────────────────────────────────────────────

_UNITS = {
    "ноль": 0, "один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6,
    "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13,
    "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18,
    "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60,
    "семьдесят": 70, "восемьдесят": 80, "девяносто": 90, "сто": 100, "двести": 200, "триста": 300,
    "четыреста": 400, "пятьсот": 500, "шестьсот": 600, "семьсот": 700, "восемьсот": 800, "девятьсот": 900,
}
_THOUSAND = ("тысяча", "тысячи", "тысяч", "тысячу")


def words_to_number(text: Any) -> Optional[int]:
    """«одна тысяча сто девяносто три» -> 1193. Незнакомое слово — None (не угадываем)."""
    if not text or not str(text).strip():
        return None
    total = current = 0
    for word in re.findall(r"[а-яё]+", str(text).lower().replace("ё", "е")):
        if word in _THOUSAND:
            total += (current or 1) * 1000
            current = 0
        elif word in _UNITS:
            current += _UNITS[word]
        elif word in ("рубль", "рубля", "рублей", "руб"):
            continue
        else:
            return None
    return total + current


# ── сравнения ────────────────────────────────────────────────────────────────────────────────

def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _plain(value: Any) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", str(value or "").lower().replace("ё", "е"))


_LEGAL = {"ооо", "ип", "зао", "ао", "пао", "чоп", "чоо"}


def _words(value: Any) -> list[str]:
    return [w for w in re.findall(r"[0-9a-zа-я]+", str(value or "").lower().replace("ё", "е")) if w not in _LEGAL]


def names_compatible(a: Any, b: Any) -> bool:
    """«ИП Сидорова Анна Петровна» и «ИП Сидорова А.П.» — одно и то же: инициал совпадает с первой буквой слова."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    short, long = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    rest = list(long)
    for word in short:
        match = next((x for x in rest if x == word or (len(word) == 1 and x.startswith(word))
                      or (len(x) == 1 and word.startswith(x))), None)
        if match is None:
            return False
        rest.remove(match)
    return True


def _same(kind: str, front: Any, back: Any) -> bool:
    if kind == "digits":
        return _digits(front) == _digits(back)
    if kind == "code":
        return _plain(front) == _plain(back)
    if kind == "date":
        return normalize_date(front) == normalize_date(back) and normalize_date(front) is not None
    if kind == "name":
        return names_compatible(front, back)
    return _plain(front) == _plain(back)


def cost_value(rub: Any, kop: Any = None) -> Optional[float]:
    """Стоимость работ с оборота: «160», «сто шестьдесят» + копейки -> число; не разобралось — None."""
    if _empty(rub):
        return None
    text = str(rub).strip().replace(" ", "").replace(",", ".")
    try:
        whole = float(text)
    except ValueError:
        parsed = words_to_number(rub)
        if parsed is None:
            return None
        whole = float(parsed)
    kopecks = int(_digits(kop) or 0) if not _empty(kop) else 0
    return whole + kopecks / 100 if whole == int(whole) else whole


def _cost_text(back: dict) -> str:
    return str(back.get("cost_rub")) + (f" {back.get('cost_kop')} коп." if not _empty(back.get("cost_kop")) else "")


# поле лицевой стороны -> (поля оборота, как сравнивать, подпись места на обороте)
BACK_MAP = {
    "act_number": (("order_number",), "digits", "№ заказ-наряда"),
    "date": (("order_date", "act_date"), "date", "дата"),
    "contract_number": (("contract_number",), "code", "№ договора"),
    "contract_date": (("contract_date",), "date", "дата договора"),
    "client": (("client",), "name", "заказчик"),
    "executor_org": (("executor_org",), "name", "исполнитель"),
    "executor_name": (("executor_name",), "name", "ФИО исполнителя"),
    "customer_name": (("customer_name",), "name", "ФИО заказчика"),
}


def _empty(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _issue_text(issues: list[dict]) -> str:
    return "; ".join(dict.fromkeys(str(i.get("message") or "проверьте по фото") for i in issues))


def build_hints(target: dict, back: Optional[dict] = None) -> dict[str, dict]:
    back = back or {}
    issues: dict[str, list[dict]] = {}
    for issue in target.get("field_issues") or []:
        if isinstance(issue, dict) and issue.get("field"):
            issues.setdefault(issue["field"], []).append(issue)

    hints: dict[str, dict] = {}

    def put(key: str, status: str, text: str) -> None:
        old = hints.get(key)
        if old and old["status"] == CHECK and status != CHECK:
            return
        if old and old["status"] == status and old["text"]:
            text = old["text"] + "; " + text
        hints[key] = {"status": status, "text": text}

    for field, (back_fields, kind, label) in BACK_MAP.items():
        front = target.get(field)
        seen = [(name, back.get(name)) for name in back_fields if not _empty(back.get(name))]
        marked = issues.pop(field, None)
        if not seen:
            if marked:
                put(field, CHECK, _issue_text(marked))
            continue
        if _empty(front):
            text = "на лицевой не прочитано" if marked else "на лицевой пусто"
            put(field, CHECK if marked else "", f"{text}; на обороте ({label}): {seen[0][1]}")
            continue
        differ = [value for _, value in seen if not _same(kind, front, value)]
        if differ:
            extra = f"; {_issue_text(marked)}" if marked else ""
            put(field, CHECK, f"на обороте ({label}) иначе: {differ[0]}{extra}")
        elif marked and any(i.get("reason") in HARD_REASONS for i in marked):
            put(field, CHECK, _issue_text(marked))  # совпадение двух неуверенных прочтений ничего не доказывает
        elif marked:
            put(field, OK, f"совпало с оборотом; на лицевой: {_issue_text(marked)}")
        else:
            put(field, OK, "совпало с оборотом")

    # итог против стоимости работ на обороте (цифрами или прописью)
    marked = issues.pop("grand_total", None)
    words = cost_value(back.get("cost_rub"), back.get("cost_kop"))
    total = target.get("grand_total")
    shown = _cost_text(back)
    if words is not None and total is not None:
        if abs(float(total) - words) < 0.005:
            put("grand_total", OK, "совпало со стоимостью работ на обороте")
        else:
            put("grand_total", CHECK, f"на обороте стоимость: {shown}")
    elif marked:
        text = _issue_text(marked)
        if words is not None:
            text += f"; на обороте стоимость: {shown}"
        put("grand_total", CHECK, text)

    # таблица: арифметика самого бланка и пометки по строкам
    items = [it for it in (target.get("items") or []) if isinstance(it, dict)]
    checks = table_checks(target)
    for row in checks["rows_bad"]:
        put(f"items[{row}]", CHECK, "цена × количество не равно сумме строки")
    if checks["total_check"] == "mismatch":
        put("grand_total", CHECK, f"сумма строк {checks['rows_sum']:g} не равна итогу")
    for issue in issues.pop("items", None) or []:
        fragment = _plain(issue.get("observed_fragment"))
        row = next((n for n, it in enumerate(items, 1)
                    if fragment and fragment in (_plain(it.get("code")), _plain(it.get("name")))), None)
        put(f"items[{row}]" if row else "items_count", CHECK, str(issue.get("message") or "проверьте таблицу по фото"))

    for field, marked in issues.items():  # пометки по полям, которых нет на обороте
        put(field, CHECK, _issue_text(marked))
    return hints


# поле оборота -> (поле лицевой, как сравнивать, подпись места на лицевой)
FRONT_MAP = {
    "order_number": ("act_number", "digits", "заказ-наряд №"),
    "order_date": ("date", "date", "дата заказ-наряда"),
    "contract_number": ("contract_number", "code", "договор №"),
    "contract_date": ("contract_date", "date", "дата договора"),
    "client": ("client", "name", "заказчик"),
    "executor_org": ("executor_org", "name", "исполнитель"),
    "executor_name": ("executor_name", "name", "ФИО исполнителя"),
    "customer_name": ("customer_name", "name", "ФИО заказчика"),
}
# повторы внутри самого оборота: «Общие условия» и ФИО внизу против верхней части
OWN_MAP = {
    "terms_contract_number": ("contract_number", "code", "договор в шапке акта"),
    "terms_contract_date": ("contract_date", "date", "дата договора в шапке акта"),
    "terms_customer_name": ("customer_name", "name", "«Работы принял»"),
}


def build_back_hints(back: dict, front: Optional[dict] = None) -> dict[str, dict]:
    """Подсказки к обороту: пометки черновика, расхождения с лицевой стороной и повторы внутри оборота."""
    front = front or {}
    issues: dict[str, list[dict]] = {}
    for issue in back.get("field_issues") or []:
        if isinstance(issue, dict) and issue.get("field"):
            issues.setdefault(issue["field"], []).append(issue)
    hints: dict[str, dict] = {}

    def put(key: str, status: str, text: str) -> None:
        old = hints.get(key)
        if old and old["status"] == CHECK and status != CHECK:
            return
        if old and old["status"] == status and old["text"]:
            text = old["text"] + "; " + text
        hints[key] = {"status": status, "text": text}

    def compare(field: str, other: dict, other_field: str, kind: str, label: str, where: str) -> None:
        mine, theirs = back.get(field), other.get(other_field)
        marked = issues.get(field)
        if _empty(mine) or _empty(theirs):
            return
        if _same(kind, mine, theirs):
            if marked and any(i.get("reason") in HARD_REASONS for i in marked):
                return  # пометка выставит CHECK ниже
            put(field, OK, f"совпало с {where} ({label})")
        else:
            put(field, CHECK, f"на {where} ({label}) иначе: {theirs}")

    for field, (other_field, kind, label) in FRONT_MAP.items():
        compare(field, front, other_field, kind, label, "лицевой")
    for field, (other_field, kind, label) in OWN_MAP.items():
        if field == "terms_customer_name" and issues.get(field):
            continue  # значение взято из соседнего блока: совпадение ничего не доказывает
        compare(field, back, other_field, kind, label, "обороте")

    # стоимость против итога лицевой
    total = front.get("grand_total")
    cost = cost_value(back.get("cost_rub"), back.get("cost_kop"))
    if cost is not None and total is not None:
        if abs(float(total) - cost) < 0.005:
            put("cost_rub", OK, "совпало с итогом на лицевой")
        else:
            put("cost_rub", CHECK, f"итог на лицевой: {total:g}")
    elif cost is None and total not in (None, 0) and _empty(back.get("cost_rub")):
        put("cost_rub", "", f"стоимость не заполнена; итог на лицевой: {float(total):g}")

    # гарантия и недостатки: текст описания без «выявлены» — странно
    if back.get("defects_detected") is False and not _empty(back.get("defects_text")):
        put("defects_detected", CHECK, "подчёркнуто «не выявлены», но описание недостатков заполнено")
    if back.get("defects_detected") is True and _empty(back.get("defects_text")):
        put("defects_text", CHECK, "подчёркнуто «выявлены», но описание пусто")

    for field, marked in issues.items():
        put(field, CHECK, _issue_text(marked))
    return hints


def doubtful(hints: dict[str, dict]) -> int:
    return sum(1 for h in hints.values() if h["status"] == CHECK)
