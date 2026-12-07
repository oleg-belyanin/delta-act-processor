"""Добавляет в xlsx-отчёт листы «Сравнение с внешней моделью» и (с --summary) «Сводная таблица» из данных stage1_compare.py (--json).

    python3 scripts/stage1_report_xlsx.py --json stage1_demo/results/compare.json \
        --xlsx reports/accuracy_report_mac.xlsx --baseline "Дообученная 8B, 8-бит" \
        --note "Другая модель: <имя>, дата прогона <дата>"

Доли и разницы записываются формулами; после записи выполните пересчёт (LibreOffice recalc), если нужны кэшированные значения.
"""
import argparse
import json
import sys
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.formatting.rule import FormulaRule
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage1_compare import NAMES, ORDER  # noqa: E402

SHEET = "Сравнение с внешней моделью"
SUMMARY_SHEET = "Сводная таблица"
FONT = "Arial"
BASE = Font(name=FONT, size=10)
BOLD = Font(name=FONT, size=10, bold=True)
INPUT = Font(name=FONT, size=10, color="0000FF")  # значения из прогона
HEADER_FONT = Font(name=FONT, size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="305496")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
SLICE_TITLES = {
    "val": "Валидация: 7 актов, не участвовали в обучении дообученной модели (честное сравнение)",
    "all": "Все финальные акты: 35 (28 из них дообученная модель видела в обучении — в её пользу)",
}


def header(ws, row, values):
    for i, value in enumerate(values, 1):
        cell = ws.cell(row, i, value)
        cell.font, cell.fill, cell.border = HEADER_FONT, HEADER_FILL, BORDER
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    ws.row_dimensions[row].height = 44


def write_slice(ws, row: int, slice_name: str, data: dict, runs: list[str], baseline: str) -> int:
    ws.cell(row, 1, SLICE_TITLES[slice_name]).font = Font(name=FONT, size=12, bold=True)
    row += 1
    challengers = [r for r in runs if r != baseline]
    cols = ["Поле"]
    for r in runs:
        cols += [f"{r}: верно", f"{r}: всего", f"{r}: точно"]
    cols += [f"Разница: {r} − {baseline}, п.п." for r in challengers]
    header(ws, row, cols)
    row += 1
    first = row
    share_col = {r: 4 + 3 * i for i, r in enumerate(runs)}  # столбец с долей у каждого прогона
    for field in ORDER:
        if not any(field in data[r]["fields"] for r in runs):
            continue
        ws.cell(row, 1, NAMES[field]).font = BASE
        for i, r in enumerate(runs):
            stat = data[r]["fields"].get(field)
            c = 2 + 3 * i
            if stat and stat[1]:
                ws.cell(row, c, stat[0]).font = INPUT
                ws.cell(row, c + 1, stat[1]).font = INPUT
                share = ws.cell(row, c + 2, f"={get_column_letter(c)}{row}/{get_column_letter(c + 1)}{row}")
                share.number_format, share.font = "0%", BASE
        for j, r in enumerate(challengers):
            b, ch = get_column_letter(share_col[baseline]), get_column_letter(share_col[r])
            diff = ws.cell(row, 2 + 3 * len(runs) + j, f'=IF(AND(ISNUMBER({b}{row}),ISNUMBER({ch}{row})),({ch}{row}-{b}{row})*100,"")')
            diff.number_format, diff.font = "+0;-0;0", BASE
        for c in range(1, len(cols) + 1):
            ws.cell(row, c).border = BORDER
        row += 1
    # итог по актам: сумма полей верно / всего
    ws.cell(row, 1, "Всего полей верно (по актам)").font = BOLD
    for i, r in enumerate(runs):
        acts = data[r]["per_act"].values()
        c = 2 + 3 * i
        if acts:
            ws.cell(row, c, sum(a["ok"] for a in acts)).font = INPUT
            ws.cell(row, c + 1, sum(a["total"] for a in acts)).font = INPUT
            share = ws.cell(row, c + 2, f"={get_column_letter(c)}{row}/{get_column_letter(c + 1)}{row}")
            share.number_format, share.font = "0%", BOLD
    for j, r in enumerate(challengers):
        b, ch = get_column_letter(share_col[baseline]), get_column_letter(share_col[r])
        diff = ws.cell(row, 2 + 3 * len(runs) + j, f'=IF(AND(ISNUMBER({b}{row}),ISNUMBER({ch}{row})),({ch}{row}-{b}{row})*100,"")')
        diff.number_format, diff.font = "+0;-0;0", BOLD
    for c in range(1, len(cols) + 1):
        ws.cell(row, c).border = BORDER
    return row + 2


def write_summary(wb, result: dict, notes: list[str]) -> None:
    """Сводная таблица «поле × прогон»: доли — формулами от значений «верно / всего» справа. Лучшее в строке подсвечено.

    В срез попадают только прогоны, покрывающие все акты среза (например, bf16 — только в «валидации»).
    """
    if SUMMARY_SHEET in wb.sheetnames:
        del wb[SUMMARY_SHEET]
    ws = wb.create_sheet(SUMMARY_SHEET, 1)
    ws["A1"] = "Сводная таблица точности по полям — все тесты (только точное совпадение с эталоном)"
    ws["A1"].font = Font(name=FONT, size=14, bold=True)
    for i, text in enumerate(notes, 3):
        cell = ws.cell(i, 1, text)
        cell.font, cell.alignment = BASE, WRAP
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=8)
        ws.row_dimensions[i].height = 30
    row = 3 + len(notes) + 1
    green = PatternFill("solid", bgColor="C6EFCE", fgColor="C6EFCE")
    for slice_name in ("val", "all"):
        block = result["slices"][slice_name]
        need = len(block["images"])
        runs = [r for r in result["run_names"] if block["runs"][r]["acts"] == need]
        data = block["runs"]
        ws.cell(row, 1, SLICE_TITLES[slice_name]).font = Font(name=FONT, size=12, bold=True)
        row += 1
        k = len(runs)
        header(ws, row, ["Поле"] + runs + [""] + [f"{r}: {w}" for r in runs for w in ("верно", "всего")])
        ws.cell(row, k + 2).fill = PatternFill(fill_type=None)
        ws.cell(row - 1, k + 3, "Исходные значения (верно / всего)").font = Font(name=FONT, size=9, italic=True)
        row += 1
        first = row
        fields = [f for f in ORDER if any(f in data[r]["fields"] for r in runs)]
        for field in fields + ["__total__"]:
            total_row = field == "__total__"
            ws.cell(row, 1, "Всего полей верно (по актам)" if total_row else NAMES[field]).font = BOLD if total_row else BASE
            for i, r in enumerate(runs):
                if total_row:
                    acts = data[r]["per_act"].values()
                    ok, n = sum(a["ok"] for a in acts), sum(a["total"] for a in acts)
                else:
                    ok, n = data[r]["fields"].get(field, [0, 0])
                oc, nc = k + 3 + 2 * i, k + 4 + 2 * i
                ws.cell(row, oc, ok).font = INPUT
                ws.cell(row, nc, n).font = INPUT
                share = ws.cell(row, 2 + i, f'=IF({get_column_letter(nc)}{row}=0,"",{get_column_letter(oc)}{row}/{get_column_letter(nc)}{row})')
                share.number_format, share.font = "0%", BOLD if total_row else BASE
                share.alignment = Alignment(horizontal="center")
            for c in range(1, k + 2):
                ws.cell(row, c).border = BORDER
            row += 1
        last = row - 1
        ws.cell(row, 1, "Не удалось распознать, актов (все поля неверные)").font = Font(name=FONT, size=9, italic=True)
        for i, r in enumerate(runs):
            c = ws.cell(row, 2 + i, data[r]["failed_acts"])
            c.font, c.alignment = INPUT, Alignment(horizontal="center")
        row += 1
        last_col = get_column_letter(k + 1)
        ws.conditional_formatting.add(
            f"B{first}:{last_col}{last}",
            FormulaRule(formula=[f"AND(ISNUMBER(B{first}),B{first}=MAX($B{first}:${last_col}{first}))"], fill=green),
        )
        row += 2
    ws.column_dimensions["A"].width = 34
    for c in range(2, 40):
        ws.column_dimensions[get_column_letter(c)].width = 17
    ws.freeze_panes = "B3"


def main() -> int:
    parser = argparse.ArgumentParser(description="Лист сравнения с внешней моделью в xlsx")
    parser.add_argument("--json", required=True, help="файл из stage1_compare.py --json")
    parser.add_argument("--xlsx", required=True, help="существующий xlsx-отчёт (лист будет создан или пересоздан)")
    parser.add_argument("--baseline", help="имя прогона, с которым сравниваются остальные (по умолчанию первый)")
    parser.add_argument("--note", action="append", default=[], help="строка условий теста (можно несколько)")
    parser.add_argument("--summary", action="store_true", help="дополнительно создать лист «Сводная таблица» (все прогоны, поле × прогон)")
    args = parser.parse_args()

    result = json.loads(Path(args.json).read_text(encoding="utf-8"))
    all_runs = result["run_names"]
    baseline = args.baseline or all_runs[0]
    if baseline not in all_runs:
        raise SystemExit(f"Нет прогона {baseline!r}; есть: {all_runs}")
    # в листе сравнения только прогоны, покрывающие все акты (частичные, напр. bf16 на валидации, — в сводной таблице)
    n_all = len(result["slices"]["all"]["images"])
    runs = [r for r in all_runs if result["slices"]["all"]["runs"][r]["acts"] == n_all]

    wb = load_workbook(args.xlsx)
    if SHEET in wb.sheetnames:
        del wb[SHEET]
    ws = wb.create_sheet(SHEET)
    ws["A1"] = "Гипотеза: большая внешняя модель распознаёт Форму-13 точнее дообученной малой (Qwen3-VL-8B)"
    ws["A1"].font = Font(name=FONT, size=14, bold=True)
    notes = args.note + [
        "Сравнение только по точному совпадению с эталонами stage1_demo/labels (регистр, ё/е, пробелы и знаки не учитываются).",
        "Прогон, не покрывающий акт, в этом акте не учитывается: при разном числе актов сравнивайте доли, а не абсолютные числа.",
        "Синий шрифт — значения из прогона, чёрный — формулы.",
    ]
    for i, text in enumerate(notes, 3):
        cell = ws.cell(i, 1, text)
        cell.font, cell.alignment = BASE, WRAP
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=8)
        ws.row_dimensions[i].height = 30
    row = 3 + len(notes) + 1
    for slice_name in ("val", "all"):
        row = write_slice(ws, row, slice_name, result["slices"][slice_name]["runs"], runs, baseline)
    ws.column_dimensions["A"].width = 34
    for c in range(2, 3 + 3 * len(runs) + len(runs)):
        ws.column_dimensions[get_column_letter(c)].width = 15
    if args.summary:
        write_summary(wb, result, notes)
    wb.save(args.xlsx)
    print(f"Лист «{SHEET}» записан в {args.xlsx}" + (f", лист «{SUMMARY_SHEET}» — тоже" if args.summary else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
