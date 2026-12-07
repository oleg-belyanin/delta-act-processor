"""Пакет для проверки эталонов Формы-15 человеком: Excel (лист на акт с фото) + папка с фото. Обе стороны листа.

    python3 scripts/stage1_review_package.py --out "Проверка_эталонов_Форма-15"

На листе акта два блока: лицевая сторона («Заказ-наряд», разметка stage1_demo/labels) и оборот («Акт о приеме»,
разметка stage1_demo/labels_back; ключи в скрытом столбце J с префиксом «back.»). К каждому полю даётся подсказка
(stage1_review_hints): что сомнительно и что подтверждается другой стороной листа. Каждая сторона проверяется
по своему фото. Исходные разметки и фото не изменяются.
Если в папке уже есть книга (например, только с лицевой стороной), она сохраняется рядом под именем «…_до_оборота»,
а отметки проверяющего переносятся в новую книгу. Заполненную книгу переносит в разметку
scripts/stage1_review_apply.py. Формулы «Сводки» считает Excel при открытии.

Прежняя версия для Формы-13 — в истории git (до перехода на Форму-15).
"""
import argparse
import io
import json
import re
import shutil
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docker" / "api"))
from services import form_schema  # noqa: E402
from stage1_compare import ROOT, as_list  # noqa: E402
from stage1_compare import num as _num  # noqa: E402
from stage1_review_hints import CHECK, OK, build_back_hints, build_hints, doubtful  # noqa: E402


def num(value):
    """Число из значения; допускает «950 р», «1 200,50 руб.» — единицы и пробелы отбрасываются."""
    parsed = _num(value)
    if parsed is not None or value is None:
        return parsed
    cleaned = re.sub(r"[^0-9,.\-]", "", str(value)).replace(",", ".")
    try:
        return float(cleaned) if cleaned not in ("", "-", ".") else None
    except ValueError:
        return None


VERDICTS = ["да", "нет", "не читается"]
FORM = "Форма-15"
XLSX_NAME = f"Проверка_эталонов_{FORM}.xlsx"
BACK_SUFFIX = "_оборот"

# (ключ, подпись, тип) в порядке расположения на бланке
HEAD_FIELDS = [
    ("act_number", "Заказ-наряд №", "id"),
    ("contract_number", "Договор №", "id"),
    ("contract_date", "Дата договора", "date"),
    ("city", "Город (строка «г.»)", "text"),
    ("date", "Дата заказ-наряда", "date"),
    ("client", "Заказчик (ФИО / наименование)", "text"),
    ("customer_person_name", "Заказчик — в лице", "text"),
    ("object_number", "Номер объекта", "id"),
    ("contact_phone", "Контактный телефон", "id"),
    ("address", "Адрес объекта", "text"),
    ("executor_org", "Исполнитель (Подрядчик)", "text"),
    ("executor_person_name", "Исполнитель — в лице", "text"),
]
TAIL_FIELDS = [
    ("grand_total", "Итого, сумма", "num"),
    ("executor_name", "Исполнитель: ФИО (у подписи)", "text"),
    ("executor_signature_present", "Исполнитель: подпись", "bool"),
    ("customer_name", "Заказчик: ФИО (у подписи)", "text"),
    ("customer_signature_present", "Заказчик: подпись", "bool"),
    ("stamp_present", "Печать (хотя бы одна)", "bool"),
]
ITEM_COLS = [("code", "Код", "text"), ("name", "Наименование", "text"), ("unit", "Ед.", "text"),
             ("price", "Цена", "num"), ("quantity", "Кол-во", "num"), ("total", "Сумма", "num")]
EMPTY = "(пусто)"
# Оборот: (ключ, подпись, тип) в порядке расположения на бланке; подписи — из form_schema.BACK_FIELD_RU
_BACK_KINDS = {
    "act_date": "date", "order_date": "date", "contract_date": "date", "terms_contract_date": "date",
    "defects_detected": "bool", "warranty": "bool", "executor_signature_present": "bool",
    "customer_signature_present": "bool", "terms_customer_signature_present": "bool", "stamp_present": "bool",
    "passport_series": "id", "passport_number": "id", "order_number": "id", "contract_number": "id",
    "terms_contract_number": "id", "cost_rub": "id", "cost_kop": "id",
}
# «есть/нет» у флажков бланка: в подписи сказано, что значит «есть»
_BACK_LABELS = {
    "defects_detected": "Недостатки (есть = подчёркнуто «выявлены», нет = «не выявлены»)",
    "warranty": "Гарантия (есть = отмечено «ДА», нет = отмечено «НЕТ»)",
}
BACK_FIELDS = [(key, _BACK_LABELS.get(key, form_schema.BACK_FIELD_RU[key]), _BACK_KINDS.get(key, "text"))
               for key in form_schema.BACK_TARGET_FIELDS]
BACK_PREFIX = "back."

FONT = "Arial"
BASE = Font(name=FONT, size=10)
BOLD = Font(name=FONT, size=10, bold=True)
SMALL = Font(name=FONT, size=9, italic=True, color="595959")
LINK = Font(name=FONT, size=10, color="0563C1", underline="single")
TITLE = Font(name=FONT, size=14, bold=True)
HEADER_FONT = Font(name=FONT, size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="305496")
INPUT_FILL = PatternFill("solid", fgColor="FFF9C4")    # ячейки для заполнения
HINT_CHECK = PatternFill("solid", fgColor="FCE4D6")    # «обратите внимание»
HINT_OK = PatternFill("solid", fgColor="EDF7ED")
BACK_FILL = PatternFill("solid", fgColor="F2F2F2")
GREEN = PatternFill("solid", bgColor="C6EFCE", fgColor="C6EFCE")
RED = PatternFill("solid", bgColor="FFC7CE", fgColor="FFC7CE")
GREY = PatternFill("solid", bgColor="D9D9D9", fgColor="D9D9D9")
ORANGE = PatternFill("solid", bgColor="FFC000", fgColor="FFC000")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="top", wrap_text=True)
WIDTHS = {"A": 26, "B": 30, "C": 36, "D": 11, "E": 9, "F": 9, "G": 9, "H": 11, "I": 46, "J": 3, "K": 3, "L": 2}
LAST_COL = 9            # A–H как в книге Формы-13, I — подсказка
PHOTO_ANCHOR = "M1"
PHOTO_STORE_W, PHOTO_SHOW_W = 1400, 700
BACK_TOP, BACK_BOTTOM = 0.52, 0.88   # части оборота: заполняемая верхняя (до договора в общих условиях) и нижняя подпись
TEXT = "@"              # текстовый формат: Excel не превращает «01-05» и «83-65769» в дату или число


def display(value, kind: str):
    """Значение так, как его увидит проверяющий."""
    if kind == "bool":
        return EMPTY if value is None else ("есть" if value else "нет")
    if kind == "list":
        items = [str(x) for x in as_list(value)]
        return ", ".join(items) if items else EMPTY
    if value is None or value == "":
        return EMPTY
    if kind == "num":
        n = num(value)
        if n is None:
            return str(value)
        return str(int(n)) if n == int(n) else str(n)
    return str(value)


def lines_needed(text, width: int) -> int:
    text = str(text)
    return sum(max(1, -(-len(part) // max(1, width))) for part in text.split("\n"))


def set_height(ws, row: int, *cells: tuple) -> None:
    """cells: (текст, ширина столбца в символах). Высота строки под самый длинный текст."""
    lines = max((lines_needed(t, w) for t, w in cells if t not in (None, "")), default=1)
    ws.row_dimensions[row].height = max(18, 13.5 * lines + 4)


def style_row(ws, row: int, first: int = 1, last: int = LAST_COL) -> None:
    for col in range(first, last + 1):
        cell = ws.cell(row, col)
        cell.border = BORDER
        if cell.font == Font():
            cell.font = BASE
        if not cell.alignment.wrap_text:
            cell.alignment = WRAP


def header(ws, row: int, labels: list) -> None:
    for col, label in labels:
        cell = ws.cell(row, col, label)
        cell.font, cell.fill, cell.border, cell.alignment = HEADER_FONT, HEADER_FILL, BORDER, CENTER
    for col in range(1, LAST_COL + 1):
        ws.cell(row, col).fill, ws.cell(row, col).border = HEADER_FILL, BORDER
    ws.row_dimensions[row].height = 30


def field_header(ws, row: int) -> None:
    header(ws, row, [(1, "Поле"), (2, "Значение в эталоне"), (4, "Верно?"), (5, "Правильное значение (если «нет»)"),
                     (9, "На что обратить внимание")])
    ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=3)
    ws.merge_cells(start_row=row, start_column=5, end_row=row, end_column=8)


def put_hint(ws, row: int, hint: dict | None) -> str:
    """Подсказка в столбце I; возвращает текст (для расчёта высоты строки)."""
    if not hint or not hint.get("text"):
        return ""
    check = hint["status"] == CHECK
    text = ("⚠ " if check else "") + hint["text"]
    cell = ws.cell(row, LAST_COL, text)
    cell.font = BOLD if check else SMALL
    cell.alignment = WRAP
    if check:
        cell.fill = HINT_CHECK
        ws.cell(row, 1).fill = HINT_CHECK
    elif hint["status"] == OK:
        cell.fill = HINT_OK
    return text


def field_rows(ws, row: int, fields: list, target: dict, hints: dict, prefix: str = "") -> tuple[int, int]:
    """Пишет строки полей; возвращает (первая строка, следующая свободная)."""
    first = row
    for key, label, kind in fields:
        shown = display(target.get(key), kind)
        ws.cell(row, 1, label).font = BOLD
        value = ws.cell(row, 2, shown)
        value.font = SMALL if shown == EMPTY else BASE
        value.alignment = Alignment(wrap_text=True, vertical="top", horizontal="left")
        value.number_format = TEXT
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=3)
        ws.cell(row, 4).fill = INPUT_FILL
        ws.cell(row, 4).alignment = CENTER
        ws.merge_cells(start_row=row, start_column=5, end_row=row, end_column=8)
        for col in (5, 6, 7, 8):
            ws.cell(row, col).fill = INPUT_FILL
            ws.cell(row, col).number_format = TEXT
        ws.cell(row, 10, prefix + key)
        hint = put_hint(ws, row, hints.get(key))
        style_row(ws, row)
        set_height(ws, row, (label, WIDTHS["A"]), (shown, WIDTHS["B"] + WIDTHS["C"]), (hint, WIDTHS["I"] - 10))
        row += 1
    return first, row


def embed_photos(ws, front: Path, back: Path | None, keep: list) -> None:
    """Одна картинка: лицевая сторона, под ней заполняемая верхняя часть оборота и нижняя полоса с подписью
    «ознакомлен» (отдельные картинки наезжали бы друг на друга — высоты строк на листе разные)."""
    parts = []
    with Image.open(front) as image:
        parts.append(ImageOps.exif_transpose(image).convert("RGB"))
    if back and back.exists():
        with Image.open(back) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            parts.append(image.crop((0, 0, image.width, int(image.height * BACK_TOP))))
            parts.append(image.crop((0, int(image.height * BACK_BOTTOM), image.width, image.height)))
    scaled = [p.resize((PHOTO_STORE_W, int(p.height * PHOTO_STORE_W / p.width)), Image.LANCZOS) for p in parts]
    gap = 24
    sheet = Image.new("RGB", (PHOTO_STORE_W, sum(p.height for p in scaled) + gap * (len(scaled) - 1)), "white")
    y = 0
    for part in scaled:
        sheet.paste(part, (0, y))
        y += part.height + gap
    buffer = io.BytesIO()
    sheet.save(buffer, format="JPEG", quality=80)
    buffer.seek(0)
    keep.append(buffer)  # openpyxl читает буфер при сохранении книги
    picture = XLImage(buffer)
    picture.width, picture.height = PHOTO_SHOW_W, int(PHOTO_SHOW_W * sheet.height / sheet.width)
    ws.add_image(picture, PHOTO_ANCHOR)


def act_sheet(wb, name: str, image_name: str, target: dict, photo: Path, keep: list,
              back_photo: Path | None = None, back: dict | None = None) -> int:
    """Лист акта. back — разметка оборота (или None). Возвращает число строк, отмеченных «обратите внимание»."""
    hints = build_hints(target, back)
    back_hints = build_back_hints(back, target) if back else {}
    ws = wb.create_sheet(name)
    for col, width in WIDTHS.items():
        ws.column_dimensions[col].width = width
    ws.column_dimensions["J"].hidden = ws.column_dimensions["K"].hidden = True
    ws.sheet_view.zoomScale = 90

    ws["A1"] = f"Акт {name} — проверка эталона"
    ws["A1"].font = TITLE
    ws["A2"], ws["B2"] = "Фото:", f'=HYPERLINK("photos/{image_name}","лицевая {image_name} в полном размере")'
    ws["B2"].font = LINK
    if back_photo:
        ws["C2"] = f'=HYPERLINK("photos/{back_photo.name}","оборот в полном размере")'
        ws["C2"].font = LINK
    ws["D2"] = '=HYPERLINK("#\'Сводка\'!A1","← к сводке")'
    ws["D2"].font = LINK
    ws["A3"] = "Прогресс:"
    ws["B3"] = '=K2&" из "&K1&" проверено; «нет»: "&K3&"; «не читается»: "&K4'
    ws["A4"] = "Внимание:"
    count = doubtful(hints) + doubtful(back_hints)
    ws["B4"] = (f"строк с пометкой ⚠: {count} — начните с них" if count else "сомнительных строк нет")
    for ref in ("A2", "A3", "A4"):
        ws[ref].font = BOLD
    ws["B3"].font = BASE
    ws["B4"].font = BOLD if count else BASE

    row = 5
    field_header(ws, row)
    head_first, row = field_rows(ws, row + 1, HEAD_FIELDS, target, hints)
    head_last = row - 1

    row += 1
    ws.cell(row, 1, "Таблица работ (товары и услуги)").font = Font(name=FONT, size=11, bold=True)
    row += 1
    header(ws, row, [(1, "Строка"), (2, "Код"), (3, "Наименование"), (4, "Ед."), (5, "Цена"), (6, "Кол-во"), (7, "Сумма"),
                     (8, "Верно?"), (9, "На что обратить внимание")])
    row += 1
    items_first = row
    items = [it for it in (target.get("items") or []) if isinstance(it, dict)]
    for index, item in enumerate(items):
        ws.cell(row, 1, f"Строка {index + 1}").font = BOLD
        for col, (key, _, kind) in enumerate(ITEM_COLS, 2):
            shown = display(item.get(key), kind)
            cell = ws.cell(row, col, shown)
            cell.font = SMALL if shown == EMPTY else BASE
            cell.alignment = Alignment(wrap_text=True, vertical="top", horizontal="left")
            cell.number_format = TEXT
        ws.cell(row, 8).fill = INPUT_FILL
        ws.cell(row, 8).alignment = CENTER
        ws.cell(row, 10, f"items[{index + 1}]")
        hint = put_hint(ws, row, hints.get(f"items[{index + 1}]"))
        style_row(ws, row)
        set_height(ws, row, (item.get("code"), WIDTHS["B"]), (item.get("name"), WIDTHS["C"]), (hint, WIDTHS["I"] - 10))
        row += 1
        ws.cell(row, 1, "↳ исправление").font = SMALL
        for col in range(2, 8):
            ws.cell(row, col).fill = INPUT_FILL
            ws.cell(row, col).number_format = TEXT
        style_row(ws, row, last=8)
        row += 1
    # число строк
    ws.cell(row, 1, f"Число строк в таблице совпадает с актом? В эталоне строк: {len(items)}").font = BOLD
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
    ws.cell(row, 8).fill = INPUT_FILL
    ws.cell(row, 8).alignment = CENTER
    ws.cell(row, 10, "items_count")
    hint = put_hint(ws, row, hints.get("items_count"))
    style_row(ws, row)
    set_height(ws, row, (hint, WIDTHS["I"] - 10))
    items_last = row
    row += 1
    for _ in range(2):
        ws.cell(row, 1, "+ пропущенная строка").font = SMALL
        for col in range(2, 8):
            ws.cell(row, col).fill = INPUT_FILL
            ws.cell(row, col).number_format = TEXT
        style_row(ws, row, last=8)
        row += 1

    row += 1
    field_header(ws, row)
    tail_first, row = field_rows(ws, row + 1, TAIL_FIELDS, target, hints)
    tail_last = row - 1

    back_first = back_last = None
    if back:
        row += 1
        ws.cell(row, 1, "ОБОРОТ — Акт о приеме выполненных работ (сверяйте со вторым фото справа)").font = Font(name=FONT, size=11, bold=True)
        row += 1
        field_header(ws, row)
        back_first, row = field_rows(ws, row + 1, BACK_FIELDS, back, back_hints, BACK_PREFIX)
        back_last = row - 1

    # счётчики для «Сводки» (скрытый столбец K)
    front_d = [f"D{head_first}:D{head_last}", f"D{tail_first}:D{tail_last}"]
    h_range = f"H{items_first}:H{items_last}"
    front_checks = front_d + [h_range]
    back_checks = [f"D{back_first}:D{back_last}"] if back else []
    checks = front_checks + back_checks
    last_key_row = back_last or tail_last
    ws["K1"] = f"=COUNTA(J{head_first}:J{last_key_row})"
    ws["K2"] = "=" + "+".join(f"COUNTA({r})" for r in checks)
    ws["K3"] = "=" + "+".join(f'COUNTIF({r},"нет")' for r in checks)
    ws["K4"] = "=" + "+".join(f'COUNTIF({r},"не читается")' for r in checks)
    ws["K5"] = count
    # по сторонам отдельно: лицевая (K6 всего, K7 отмечено), оборот (K8 всего, K9 отмечено)
    ws["K6"] = f"=COUNTA(J{head_first}:J{tail_last})"
    ws["K7"] = "=" + "+".join(f"COUNTA({r})" for r in front_checks)
    ws["K8"] = f"=COUNTA(J{back_first}:J{back_last})" if back else 0
    ws["K9"] = "=" + "+".join(f"COUNTA({r})" for r in back_checks) if back else 0

    validation = DataValidation(type="list", formula1='"' + ",".join(VERDICTS) + '"', allow_blank=True)
    validation.error, validation.errorTitle = "Выберите: да, нет или не читается", "Верно?"
    ws.add_data_validation(validation)
    for r in checks:
        validation.add(r)

    blocks = [(head_first, head_last), (tail_first, tail_last)] + ([(back_first, back_last)] if back else [])
    for first, last in blocks:
        area = f"A{first}:H{last}"
        ws.conditional_formatting.add(f"E{first}:G{last}", FormulaRule(formula=[f'AND($D{first}="нет",$E{first}="")'], fill=ORANGE, stopIfTrue=True))
        ws.conditional_formatting.add(area, FormulaRule(formula=[f'$D{first}="да"'], fill=GREEN))
        ws.conditional_formatting.add(area, FormulaRule(formula=[f'$D{first}="нет"'], fill=RED))
        ws.conditional_formatting.add(area, FormulaRule(formula=[f'$D{first}="не читается"'], fill=GREY))
    area = f"A{items_first}:H{items_last}"
    ws.conditional_formatting.add(area, FormulaRule(formula=[f'$H{items_first}="да"'], fill=GREEN))
    ws.conditional_formatting.add(area, FormulaRule(formula=[f'$H{items_first}="нет"'], fill=RED))
    ws.conditional_formatting.add(area, FormulaRule(formula=[f'$H{items_first}="не читается"'], fill=GREY))

    embed_photos(ws, photo, back_photo, keep)
    return count


def instructions_sheet(wb, acts: int) -> None:
    ws = wb.active
    ws.title = "Инструкция"
    for col, width in zip("ABCDE", (26, 34, 13, 34, 46)):
        ws.column_dimensions[col].width = width
    ws["A1"] = "Проверка эталонных значений актов Формы-15 (обе стороны листа)"
    ws["A1"].font = TITLE
    text = [
        f"В книге {acts} актов, по листу на акт (имя листа = номер фото). На листе слева значения: сначала лицевая сторона («Заказ-наряд»), ниже оборот («Акт о приеме»). Справа одно фото: сверху лицевая, под ней заполненная часть оборота и подпись внизу листа.",
        "Задача: сверить каждое значение каждой стороны с ЕЁ фото и отметить, верно ли оно. По этим отметкам разметка пойдёт в обучение модели.",
        "",
        "Порядок работы",
        "1. Откройте «Сводку»: акты отсортированы так, что сверху те, где больше всего сомнительных мест. Перейдите на лист акта.",
        "2. Начните со строк с пометкой ⚠ в столбце «На что обратить внимание» — там сказано, в чём сомнение или что написано на другой стороне листа. Затем пройдите остальные строки: отметка нужна в каждой.",
        "3. В столбце «Верно?» выберите из списка: «да» — значение совпадает с актом; «нет» — не совпадает; «не читается» — на фото разобрать нельзя.",
        "4. Если «нет» — впишите правильное значение в жёлтую ячейку «Правильное значение». Пока она пуста, ячейка горит оранжевым. Если поле на акте пустое, а в эталоне значение есть — впишите слово «пусто».",
        "5. В «Таблице работ» отметка ставится на строку целиком. Если в строке ошибка — в строке «↳ исправление» под ней заполните только неверные ячейки. Строки, которых нет в эталоне, впишите в «+ пропущенная строка». Лишнюю строку (её нет на акте) отметьте «нет» и в исправлении наименования напишите «удалить».",
        "6. Для мелкого почерка откройте фото в полном размере (ссылки вверху листа; папку photos и книгу держите вместе).",
        "7. Прогресс виден в верхней части листа и на листе «Сводка». Сторона листа попадёт в обучение, только когда на ней отмечены все строки (лицевая и оборот учитываются отдельно).",
        "",
        "Правила Формы-15",
        "• Пишите только то, что реально видно на проверяемой стороне. Не угадывайте и не исправляйте орфографию автора. Лучше «не читается», чем неверное значение: неверная метка вредит обучению сильнее пустой.",
        "• Каждая сторона сверяется со СВОИМ фото. Если на другой стороне написано иначе, верно то, что на проверяемой: стороны одного листа иногда расходятся, это не исправляем. Расхождение показано в подсказке.",
        "• Номер заказ-наряда и номер объекта — как на бланке, без префиксов: «83-65769», «137-8104». Разница в пробелах вокруг дефиса ошибкой не считается.",
        "• Даты — ДД.ММ.ГГГГ. Год из двух цифр («26») записывается как 2026. Прочерк или пустые поля даты — «(пусто)».",
        "• «Заказчик» — вся ячейка одной строкой, даже если написано в две строки. «В лице» — только соответствующая ячейка; пустая ячейка — «(пусто)».",
        "• Коды позиций — русскими буквами и в том регистре, как на бланке: «УСЛ-01-01», «усл-01-01», «ТМ-00005».",
        "• Числа — как в акте, без вычислений: пустая ячейка цены остаётся пустой. Копейки — через точку: 273.35.",
        "• ФИО у подписи — только написанное разборчиво; росчерк подписи ФИО не является. Подпись и печать: «есть» или «нет»; печать — хотя бы один оттиск на проверяемой стороне (на оборотах печатей обычно нет).",
        "• Оборот, паспорт: серия и номер цифрами как написано; у юридических лиц поля пусты — «(пусто)». Номер с лишней или недостающей цифрой не дописывайте.",
        "• Оборот, стоимость: «руб.» и «коп.» как написано — цифрами или прописью; прочерк — «(пусто)». Ничего не вычисляйте.",
        "• Оборот, недостатки: «есть» — подчёркнуто «выявлены», «нет» — подчёркнуто «не выявлены»; ничего не подчёркнуто — «(пусто)». Описание — текст на линиях ниже. Гарантия: «есть» — отмечен квадрат «ДА», «нет» — «НЕТ».",
        "• Оборот, «Общие условия» и подпись внизу листа: договор и дата — рукописные в п. 1 условий; ФИО и подпись — внизу, рядом со словами «ознакомлен и согласен». Печатный текст не переписывайте.",
        "• «(пусто)» означает, что в эталоне поле пустое. Если на акте оно действительно не заполнено — ставьте «да».",
        "",
        "Цвета",
    ]
    row = 3
    for line in text:
        cell = ws.cell(row, 1, line)
        cell.font = BOLD if line in ("Порядок работы", "Правила Формы-15", "Цвета") else BASE
        cell.alignment = WRAP
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        ws.row_dimensions[row].height = max(16, 14 * lines_needed(line, 150) + 3) if line else 8
        row += 1
    legend = [
        (INPUT_FILL, "Жёлтая ячейка — заполняете вы."),
        (HINT_CHECK, "⚠ Строка, на которую стоит обратить внимание: сомнительное чтение или расхождение с другой стороной листа."),
        (HINT_OK, "Подсказка: значение совпало с тем, что написано на другой стороне листа."),
        (PatternFill("solid", fgColor="C6EFCE"), "Строка с отметкой «да»."),
        (PatternFill("solid", fgColor="FFC7CE"), "Строка с отметкой «нет»."),
        (PatternFill("solid", fgColor="D9D9D9"), "Строка с отметкой «не читается»."),
        (PatternFill("solid", fgColor="FFC000"), "Отмечено «нет», но правильное значение ещё не вписано."),
    ]
    for fill, label in legend:
        ws.cell(row, 1).fill = fill
        ws.cell(row, 1).border = BORDER
        cell = ws.cell(row, 2, label)
        cell.font, cell.alignment = BASE, WRAP
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        ws.row_dimensions[row].height = max(16, 14 * lines_needed(label, 120) + 3)
        row += 1
    row += 2
    ws.cell(row, 1, "Пример заполнения").font = BOLD
    row += 1
    for col, label in enumerate(["Поле", "Значение в эталоне", "Верно?", "Правильное значение (если «нет»)"], 1):
        cell = ws.cell(row, col, label)
        cell.font, cell.fill, cell.border, cell.alignment = HEADER_FONT, HEADER_FILL, BORDER, CENTER
    ws.row_dimensions[row].height = 30
    row += 1
    examples = [
        ("Дата заказ-наряда", "05.08.2026", "да", "", "C6EFCE"),
        ("Заказ-наряд №", "83-12345", "нет", "83-12845", "FFC7CE"),
        ("Заказчик: ФИО (у подписи)", "Иванов И.И.", "не читается", "", "D9D9D9"),
        ("Контактный телефон", "89160000000", "нет", "пусто", "FFC7CE"),
    ]
    for label, value, verdict, fix, color in examples:
        for col, v in enumerate([label, value, verdict, fix], 1):
            cell = ws.cell(row, col, v or None)
            cell.font, cell.border, cell.alignment = (BOLD if col == 1 else BASE), BORDER, WRAP
            cell.fill = PatternFill("solid", fgColor=color)
            cell.number_format = TEXT
        row += 1


def summary_sheet(wb, acts: list) -> None:
    """acts: [(лист, имя фото, номер заказ-наряда, сомнительных строк)] — выводятся по убыванию сомнительных."""
    ws = wb.create_sheet("Сводка", 1)
    ws["A1"] = "Сводка проверки эталонов"
    ws["A1"].font = TITLE
    ws["A2"] = "Сверху — акты с наибольшим числом сомнительных мест (⚠)."
    ws["A2"].font = SMALL
    labels = ["Акт (лист)", "Фото", "Заказ-наряд № в эталоне", "Пунктов всего", "Проверено", "Отмечено «нет»",
              "«Не читается»", "Осталось", "Статус", "Сомнительных (⚠)", "Лицевая: отмечено", "Оборот: отмечено"]
    for col, label in enumerate(labels, 1):
        cell = ws.cell(3, col, label)
        cell.font, cell.fill, cell.border, cell.alignment = HEADER_FONT, HEADER_FILL, BORDER, CENTER
    ws.row_dimensions[3].height = 32
    row = 4
    for name, image_name, number, _ in sorted(acts, key=lambda a: (-a[3], a[0])):
        ws.cell(row, 1, f'=HYPERLINK("#\'{name}\'!A1","{name}")').font = LINK
        ws.cell(row, 2, f'=HYPERLINK("photos/{image_name}","{image_name}")').font = LINK
        number_cell = ws.cell(row, 3, number)
        number_cell.font, number_cell.number_format = BASE, TEXT
        ws.cell(row, 4, f"='{name}'!K1")
        ws.cell(row, 5, f"='{name}'!K2")
        ws.cell(row, 6, f"='{name}'!K3")
        ws.cell(row, 7, f"='{name}'!K4")
        ws.cell(row, 8, f"=D{row}-E{row}")
        ws.cell(row, 9, f'=IF(E{row}=0,"не начат",IF(E{row}<D{row},"в работе","проверен"))')
        ws.cell(row, 10, f"='{name}'!K5")
        ws.cell(row, 11, f"='{name}'!K7&\" из \"&'{name}'!K6")
        ws.cell(row, 12, f"='{name}'!K9&\" из \"&'{name}'!K8")
        for col in range(1, 13):
            ws.cell(row, col).border = BORDER
            if col >= 4:
                ws.cell(row, col).font = BASE
                ws.cell(row, col).alignment = Alignment(horizontal="center")
        row += 1
    last = row - 1
    ws.cell(row, 1, "Итого").font = BOLD
    for col in (4, 5, 6, 7, 8, 10):
        letter = "ABCDEFGHIJ"[col - 1]
        cell = ws.cell(row, col, f"=SUM({letter}4:{letter}{last})")
        cell.font, cell.alignment = BOLD, Alignment(horizontal="center")
    ws.cell(row, 9, f'=IF(D{row}=0,"",TEXT(E{row}/D{row},"0%")&" проверено")').font = BOLD
    ws.cell(row + 1, 1, f'=COUNTIF(I4:I{last},"проверен")&" из "&COUNTA(C4:C{last})&" актов проверено полностью"').font = BOLD
    for col in range(1, 13):
        ws.cell(row, col).border = BORDER
    ws.conditional_formatting.add(f"I4:I{last}", FormulaRule(formula=['$I4="проверен"'], fill=GREEN))
    ws.conditional_formatting.add(f"I4:I{last}", FormulaRule(formula=['$I4="в работе"'], fill=PatternFill("solid", bgColor="FFEB9C", fgColor="FFEB9C")))
    ws.conditional_formatting.add(f"J4:J{last}", FormulaRule(formula=["$J4>0"], fill=PatternFill("solid", bgColor="FCE4D6", fgColor="FCE4D6")))
    for col, width in zip("ABCDEFGHIJKL", (11, 11, 24, 12, 12, 13, 13, 11, 13, 16, 14, 14)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A4"


README = """Проверка эталонных значений актов Формы-15 (обе стороны листа: «Заказ-наряд» и «Акт о приеме»)

Что здесь
- {xlsx} — книга Excel: лист «Инструкция», лист «Сводка» и по листу на каждый акт ({acts} актов).
- photos/ — фото в полном размере: NNN.jpg — лицевая сторона, NNN{back}.jpg — оборот того же листа.

Как проверять
1. Держите книгу и папку photos вместе: ссылки на фото относительные.
2. На «Сводке» акты отсортированы: сверху те, где больше сомнительных мест (всего таких строк: {doubts} из {rows}).
3. На листе акта начните со строк с пометкой ⚠, затем пройдите остальные. В столбце «Верно?» выберите «да», «нет»
   или «не читается». Если «нет» — впишите правильное значение в жёлтую ячейку.
4. Каждая сторона проверяется по своему фото: лицевая — по лицевой, оборот («Акт о приеме») — по обороту.
   Расхождения между сторонами не исправляем, они показаны в подсказках.
5. Сторона попадает в обучение, когда на ней отмечены все строки (лицевая и оборот — отдельно).

Подробные правила и пояснение цветов — на листе «Инструкция».
Столбцы и строки не удаляйте и не переставляйте: по ним исправления будут перенесены в разметку
(scripts/stage1_review_apply.py --review <заполненная книга>).

Значения в книге — черновик, подготовленный автоматически; человеком он не проверялся.
В оборотах есть паспортные данные: храните папку и книгу только на рабочем месте проверяющего, не пересылайте.
"""


def load_acts(stage: Path) -> list[dict]:
    """Разметка лицевой стороны с фото; к ней подмешивается разметка оборота из labels_back, если есть."""
    acts = []
    for path in sorted((stage / "labels").glob("[0-9]*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        target = data.get("target") or {}
        image_name = Path(data.get("image") or "").name
        photo = stage / "acts_train" / image_name
        if target.get("schema_version") != form_schema.SCHEMA_VERSION or not photo.exists():
            continue
        back_photo = stage / "acts_form15_back" / image_name
        back_label = stage / "labels_back" / path.name
        back = None
        if back_label.exists():
            candidate = json.loads(back_label.read_text(encoding="utf-8")).get("target") or {}
            if candidate.get("schema_version") == form_schema.BACK_SCHEMA_VERSION:
                back = candidate
        acts.append({"name": path.stem, "image": image_name, "target": target, "photo": photo,
                     "back_photo": back_photo if back_photo.exists() else None, "back": back})
    return acts


def carry_over(ws, old: dict) -> int:
    """Переносит отметки проверяющего из прежней книги на тот же лист новой. Только там, где значение не изменилось
    (иначе отметка относилась бы к другому значению). Возвращает число перенесённых отметок лицевой стороны."""
    moved = 0
    rows = {str(ws.cell(r, 10).value): r for r in range(1, ws.max_row + 1) if ws.cell(r, 10).value}
    for key, v in old["fields"].items():
        r = rows.get(key)
        if not r or v["verdict"] is None:
            continue
        if (v["shown"] or "") != str(ws.cell(r, 2).value or ""):
            continue
        ws.cell(r, 4, v["verdict"])
        if v["fix"]:
            ws.cell(r, 5, v["fix"])
        moved += 1
    for n, v in old["items"].items():
        r = rows.get(f"items[{n}]")
        if not r or v["verdict"] is None:
            continue
        if any((v["shown"].get(k) or "") != str(ws.cell(r, 2 + j).value or "") for j, (k, _, _) in enumerate(ITEM_COLS)):
            continue
        ws.cell(r, 8, v["verdict"])
        for j, (k, _, _) in enumerate(ITEM_COLS):
            if k in v.get("fix_raw", {}):
                ws.cell(r + 1, 2 + j, v["fix_raw"][k])
        moved += 1
    r = rows.get("items_count")
    if r and old["items_count"] is not None:
        ws.cell(r, 8, old["items_count"])
        moved += 1
    return moved


def build_package(out: Path, stage: Path = ROOT) -> dict:
    photos_dir = out / "photos"
    photos_dir.mkdir(parents=True, exist_ok=True)
    from stage1_eval_review import read_review  # здесь, а не вверху: stage1_eval_review сам импортирует этот модуль

    xlsx = out / XLSX_NAME
    old_reviews: dict = {}
    if xlsx.exists():
        # прежнюю книгу не затираем: она может содержать работу проверяющего
        archive = out / f"Проверка_эталонов_{FORM}_до_оборота.xlsx"
        if not archive.exists():
            shutil.copy2(xlsx, archive)
        try:
            old_reviews = read_review(xlsx)
        except Exception:  # книга повреждена или другой формы — переносить нечего
            old_reviews = {}
    acts = load_acts(stage)
    wb = Workbook()
    instructions_sheet(wb, len(acts))
    keep, summary, rows, carried = [], [], 0, 0
    for act in acts:
        shutil.copy2(act["photo"], photos_dir / act["image"])
        back_copy = None
        if act["back_photo"]:
            back_copy = photos_dir / f"{Path(act['image']).stem}{BACK_SUFFIX}{Path(act['image']).suffix}"
            shutil.copy2(act["back_photo"], back_copy)
        count = act_sheet(wb, act["name"], act["image"], act["target"], act["photo"], keep, back_copy, act["back"])
        if act["name"] in old_reviews:
            carried += carry_over(wb[act["name"]], old_reviews[act["name"]])
        summary.append((act["name"], act["image"], act["target"].get("act_number"), count))
        rows += (len(HEAD_FIELDS) + len(TAIL_FIELDS) + len(act["target"].get("items") or []) + 1
                 + (len(BACK_FIELDS) if act["back"] else 0))
    summary_sheet(wb, summary)
    wb.save(xlsx)
    doubts = sum(a[3] for a in summary)
    (out / "ПРОЧТИ.txt").write_text(README.format(xlsx=XLSX_NAME, acts=len(acts), back=BACK_SUFFIX, doubts=doubts, rows=rows),
                                    encoding="utf-8")
    return {"acts": len(acts), "rows": rows, "doubts": doubts, "summary": summary, "carried": carried,
            "with_back": sum(1 for a in acts if a["back"])}


def main() -> int:
    parser = argparse.ArgumentParser(description="Пакет для проверки эталонов Формы-15 человеком")
    parser.add_argument("--out", default=f"Проверка_эталонов_{FORM}", help="папка пакета (будет создана)")
    parser.add_argument("--stage-dir", default=str(ROOT), type=Path, help="папка stage1_demo")
    args = parser.parse_args()
    result = build_package(Path(args.out), Path(args.stage_dir))
    print(f"Готово: {args.out} — актов {result['acts']} (с оборотом {result['with_back']}), строк {result['rows']}, "
          f"сомнительных {result['doubts']}, отметок перенесено из прежней книги {result['carried']}")
    for name, _, number, count in sorted(result["summary"], key=lambda a: (-a[3], a[0])):
        print(f"  {name}  {number or '—':<12} ⚠ {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
