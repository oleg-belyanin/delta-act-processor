"""Общий разбор значений, которые приходят от модели, из разметки и из форм оператора."""
import re
from typing import Any

_TRUE = {"true", "да", "есть", "присутствует", "1", "yes"}
_FALSE = {"false", "нет", "отсутствует", "0", "no"}


def as_bool(value: Any) -> bool | None:
    """True/False для явных значений, None для пустого, «null» и всего непонятного (непонятное ≠ False)."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    return None


def to_number(value: Any) -> Any:
    """Число из строки вида «1 500,00», «1500 руб.»; не получилось — исходное значение."""
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    cleaned = re.sub(r"[^\d,.\-]", "", str(value).replace(" ", " "))
    cleaned = cleaned.replace(",", ".")
    if cleaned.count(".") > 1:  # «1.500.00» — точки как разделители тысяч, последняя — дробная
        head, _, tail = cleaned.rpartition(".")
        cleaned = head.replace(".", "") + "." + tail
    try:
        return float(cleaned)
    except ValueError:
        return value


def as_float(value: Any) -> float | None:
    """Число для проверок арифметики: float или None, если числа нет (bool числом не считается)."""
    number = to_number(value)
    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return None
    return float(number)
