"""EVAL-наборы по проверенной человеком разметке и метрики точности «до / после».

    python3 scripts/stage1_eval_review.py \
        --review ~/Downloads/Готово_Проверка_эталонов_Форма-13.xlsx \
        --before reports/accuracy_report_mac.xlsx \
        --out reports/eval_metrics_before_after.xlsx \
        --share-out reports/eval_share_summary.xlsx \
        --extra-run "Дообученная 8B, 8-бит (повторный прогон)=stage1_demo/results/finetuned_mlx8_clean.jsonl"

--extra-run — новый прогон (например, только по чистому набору, stage1_run_ocr.py --set clean): считается на тех
наборах, которые он покрывает, и сравнивается с прежними ответами той же модели (первый прогон из RUNS).

Вход: заполненная книга проверки эталонов (её делает stage1_review_package.py: по каждому полю «да» / «нет» /
«не читается», для «нет» — правильное значение) и прежний отчёт accuracy_report_mac.xlsx (метрики «до»).
Ответы моделей берутся из stage1_demo/results/*.jsonl — модели заново не запускаются.

Проверенная разметка: эталон stage1_demo/labels + исправления человека. Поле с «не читается» (и «нет» без
исправления) верного значения не имеет — в подсчёт не идёт. Наборы:
  полный — все 35 проверенных актов; чистый — только акты, где человек всё подтвердил («да» везде).
Пишет stage1_demo/eval/{review_verdicts.json, eval_full.jsonl, eval_clean.jsonl} и xlsx-отчёт.
"""
import argparse
import collections
import copy
import datetime
import json
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage1_compare import NAMES, ORDER, ROOT, evaluate, load_labels, load_run, load_val_names  # noqa: E402
from stage1_report_xlsx import BASE, BOLD, BORDER, FONT, INPUT, WRAP, header  # noqa: E402
from stage1_review_package import EMPTY, HEAD_FIELDS, ITEM_COLS, TAIL_FIELDS, num  # noqa: E402

RESULTS = ROOT / "results"
# имя прогона (как в accuracy_report) -> файл ответов; bf16 есть только на 7 валидационных актах
RUNS = [
    ("Дообученная 8B, 8-бит", "finetuned_mlx8.jsonl"),
    ("Дообученная 8B, bf16", "finetuned_bf16_val.jsonl"),
]
FIELD_KINDS = {key: kind for key, _, kind in HEAD_FIELDS + TAIL_FIELDS}
FIELD_LABELS = {key: label for key, label, _ in HEAD_FIELDS + TAIL_FIELDS}
ITEM_KINDS = {key: kind for key, _, kind in ITEM_COLS}
ITEM_LABELS = {key: label for key, label, _ in ITEM_COLS}
# «исправления», которые на деле комментарий проверяющего, а не значение поля
NOT_A_VALUE = {"стоит подпись"}

TITLE = Font(name=FONT, size=14, bold=True)
SUBTITLE = Font(name=FONT, size=12, bold=True)
NOTE = Font(name=FONT, size=9, italic=True)
GREEN = PatternFill("solid", bgColor="C6EFCE", fgColor="C6EFCE")
RED = PatternFill("solid", bgColor="FFC7CE", fgColor="FFC7CE")
GREY = PatternFill("solid", bgColor="D9D9D9", fgColor="D9D9D9")
CENTER = Alignment(horizontal="center", vertical="top")


# ── чтение книги проверки ──────────────────────────────────────────────────────

def _text(value):
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        # Excel превращает «01-05» в дату; код строки восстанавливаем как ДД-ММ
        return value.strftime("%d-%m")
    if isinstance(value, float) and value == int(value):
        return str(int(value))
    return str(value).strip()


def read_review(path: Path) -> dict:
    """{акт: {"fields": {key: {verdict, shown, fix}}, "items": {n: {verdict, shown, fix}}, "items_count", "extra_rows"}}"""
    wb = load_workbook(path, read_only=True)
    acts = {}
    for name in wb.sheetnames:
        if not name.isdigit():
            continue
        rows = list(wb[name].iter_rows(values_only=True))
        act = {"fields": {}, "items": {}, "items_count": None, "extra_rows": []}
        for i, r in enumerate(rows):
            r = list(r) + [None] * (11 - len(r))
            key = r[9]
            if r[0] == "+ пропущенная строка" and any(c is not None for c in r[1:7]):
                act["extra_rows"].append({k: _text(r[1 + j]) for j, (k, _, _) in enumerate(ITEM_COLS)})
            if not key:
                continue
            key = str(key)
            if key.startswith("items["):
                n = int(key[6:-1])
                fix_row = list(rows[i + 1]) + [None] * 8 if i + 1 < len(rows) else [None] * 8
                act["items"][n] = {
                    "verdict": _text(r[7]),
                    "shown": {k: _text(r[1 + j]) for j, (k, _, _) in enumerate(ITEM_COLS)},
                    "fix": {k: _text(fix_row[1 + j]) for j, (k, _, _) in enumerate(ITEM_COLS) if fix_row[1 + j] is not None},
                    "fix_raw": {k: str(fix_row[1 + j]) for j, (k, _, _) in enumerate(ITEM_COLS) if fix_row[1 + j] is not None},
                }
            elif key == "items_count":
                act["items_count"] = _text(r[7])
            else:
                act["fields"][key] = {"verdict": _text(r[3]), "shown": _text(r[1]), "fix": _text(r[4])}
        acts[name] = act
    return acts


# ── проверенная разметка ───────────────────────────────────────────────────────

def _convert(value: str, kind: str):
    if kind == "bool":
        return {"есть": True, "да": True, "нет": False}.get(value.lower(), None)
    if kind == "num":
        return num(value)
    if kind == "list":
        return [x.strip() for x in value.split(",") if x.strip()]
    return value


def apply_review(target: dict, review: dict) -> tuple[dict, list, list]:
    """Возвращает (проверенный target, skip, замечания). skip — поля без известного верного значения."""
    target = copy.deepcopy(target)
    skip, remarks = [], []

    def remark(field, label, verdict, shown, fix, how):
        remarks.append({"field": field, "label": label, "verdict": verdict, "was": shown, "fix": fix, "how": how})

    for key, v in review["fields"].items():
        verdict = v["verdict"]
        if verdict in (None, "да"):
            continue
        label = FIELD_LABELS.get(key, key)
        if verdict == "нет" and v["fix"] and v["fix"].lower() not in NOT_A_VALUE:
            target[key] = _convert(v["fix"], FIELD_KINDS.get(key, "text"))
            remark(key, label, verdict, v["shown"], v["fix"], "исправлено")
        else:
            skip.append(key)
            how = "исключено: не читается" if verdict == "не читается" else (
                "исключено: комментарий вместо значения" if v["fix"] else "исключено: нет правильного значения")
            remark(key, label, verdict, v["shown"], v["fix"], how)

    items = [it for it in (target.get("items") or []) if isinstance(it, dict)]
    for n, v in sorted(review["items"].items()):
        verdict = v["verdict"]
        if verdict in (None, "да"):
            continue
        shown = "; ".join(f"{ITEM_LABELS[k]}: {x}" for k, x in v["shown"].items() if x not in (None, EMPTY))
        if verdict == "нет" and v["fix"]:
            for k, x in v["fix"].items():
                items[n - 1][k] = _convert(x, ITEM_KINDS[k])
            fix = "; ".join(f"{ITEM_LABELS[k]}: {x}" for k, x in v["fix"].items())
            converted = [k for k in v["fix"] if v["fix"][k] != v["fix_raw"][k]]
            how = "исправлено" + (" (Excel превратил значение в дату — восстановлено как ДД-ММ)" if converted else "")
            remark(f"items[{n}]", f"Таблица, строка {n}", verdict, shown, fix, how)
        else:
            skip += [f"items[{n}].{k}" for k, _, _ in ITEM_COLS]
            remark(f"items[{n}]", f"Таблица, строка {n}", verdict, shown, None,
                   "исключена вся строка: " + ("не читается" if verdict == "не читается" else "нет правильного значения"))
    if review["extra_rows"]:
        items += [{k: _convert(x, ITEM_KINDS[k]) if x else None for k, x in row.items()} for row in review["extra_rows"]]
        remark("items", "Таблица: пропущенные строки", "нет", None, str(review["extra_rows"]), "добавлено")
    if review["items_count"] not in (None, "да"):
        skip += ["items_count", "items_rows"]
        remark("items_count", "Число строк в таблице", review["items_count"], len(items), None, "исключено")
    target["items"] = items
    return target, skip, remarks


# Исправления эталона, найденные после проверки человеком. Применяются поверх stage1_demo/labels + вердиктов проверки,
# сам labels/ не меняется: по нему сверяется прежний отчёт «до» (read_before).
# Файл с реальными номерами актов хранится вне репозитория (stage1_demo/eval/ в .gitignore); нет файла — поправок нет.
LABEL_FIXES_FILE = ROOT / "eval" / "label_fixes.json"
LABEL_FIXES: dict[str, dict] = json.loads(LABEL_FIXES_FILE.read_text(encoding="utf-8")) if LABEL_FIXES_FILE.exists() else {}


def build_sets(review: dict) -> list[dict]:
    labels = load_labels()
    val = load_val_names()
    acts = []
    for name, rv in sorted(review.items()):
        image = f"{name}.jpg"
        if image not in labels:
            raise SystemExit(f"Нет эталона для {image} в {ROOT / 'labels'}")
        target, skip, remarks = apply_review(labels[image]["target"], rv)
        target.update(LABEL_FIXES.get(image, {}))
        verdicts = collections.Counter(v["verdict"] for v in rv["fields"].values())
        verdicts.update(v["verdict"] for v in rv["items"].values())
        verdicts.update([rv["items_count"]])
        acts.append({
            "image": image, "split": "валидация" if image in val else "обучение",
            "clean": not remarks, "verdicts": {k: verdicts.get(k, 0) for k in ("да", "нет", "не читается")},
            "unchecked": verdicts.get(None, 0), "skip": skip, "remarks": remarks, "target": target,
        })
    return acts


# ── метрики «до» из прежнего отчёта ────────────────────────────────────────────

def read_before(path: Path) -> dict:
    """Блок «Все финальные акты» листа «Сводная таблица»: {прогон: {поле: [верно, всего]}, "__total__": ...}"""
    ws = load_workbook(path)["Сводная таблица"]
    rows = list(ws.iter_rows(values_only=True))
    start = next(i for i, r in enumerate(rows) if r[0] and str(r[0]).startswith("Все финальные акты"))
    head = rows[start + 1]
    runs = [h for h in head[1:] if h and not str(h).endswith((": верно", ": всего"))]
    k = len(runs)
    by_name = {v: f for f, v in NAMES.items()}
    out = {r: {} for r in runs}
    for r in rows[start + 2:]:
        if not r[0] or str(r[0]).startswith("Не удалось"):
            break
        field = "__total__" if str(r[0]).startswith("Всего полей") else by_name[r[0]]
        for i, run in enumerate(runs):
            ok, n = r[k + 2 + 2 * i], r[k + 3 + 2 * i]
            out[run][field] = [int(ok), int(n)]
    return out


def _stats(block: dict, run: str) -> dict:
    data = block["runs"][run]
    stats = {f: list(v) for f, v in data["fields"].items()}
    acts = data["per_act"].values()
    stats["__total__"] = [sum(a["ok"] for a in acts), sum(a["total"] for a in acts)]
    return stats


# ── xlsx ───────────────────────────────────────────────────────────────────────

def _share(stat):
    return stat[0] / stat[1] if stat and stat[1] else None


def write_table(ws, row: int, title: str, note: str, runs: list, stats: dict, acts: int) -> tuple[int, dict]:
    """Таблица «поле × прогон» (доля) + справа исходные «верно / всего». Возвращает (след. строка, {поле: строка})."""
    ws.cell(row, 1, title).font = SUBTITLE
    ws.cell(row + 1, 1, note).font = NOTE
    row += 2
    k = len(runs)
    header(ws, row, ["Поле"] + runs + [""] + [f"{r}: {w}" for r in runs for w in ("верно", "всего")])
    ws.cell(row, k + 2).fill = PatternFill(fill_type=None)
    row += 1
    ws.cell(row, 1, "Актов в наборе").font = NOTE
    for i in range(k):
        ws.cell(row, 2 + i, acts).alignment = CENTER
    row += 1
    first, rows = row, {}
    for field in [f for f in ORDER if any(f in stats[r] for r in runs)] + ["__total__"]:
        total = field == "__total__"
        ws.cell(row, 1, "Всего полей верно (по актам)" if total else NAMES[field]).font = BOLD if total else BASE
        for i, r in enumerate(runs):
            stat = stats[r].get(field)
            if stat and stat[1]:
                cell = ws.cell(row, 2 + i, _share(stat))
                cell.number_format, cell.font, cell.alignment = "0%", BOLD if total else BASE, CENTER
                ws.cell(row, k + 3 + 2 * i, stat[0]).font = INPUT
                ws.cell(row, k + 4 + 2 * i, stat[1]).font = INPUT
        for c in range(1, k + 2):
            ws.cell(row, c).border = BORDER
        rows[field] = row
        row += 1
    last_col = get_column_letter(k + 1)
    ws.conditional_formatting.add(
        f"B{first}:{last_col}{row - 1}",
        FormulaRule(formula=[f"AND(ISNUMBER(B{first}),B{first}=MAX($B{first}:${last_col}{first}))"], fill=GREEN),
    )
    return row + 2, rows


def write_delta(ws, row: int, title: str, runs: list, after: dict, before: dict) -> int:
    ws.cell(row, 1, title).font = SUBTITLE
    ws.cell(row + 1, 1, "Разница долей в процентных пунктах: «после» − «до». Зелёный — точность выросла, красный — упала.").font = NOTE
    row += 2
    k = len(runs)
    header(ws, row, ["Поле"] + runs)
    row += 1
    first = row
    for field in [f for f in ORDER if any(f in after[r] for r in runs)] + ["__total__"]:
        total = field == "__total__"
        ws.cell(row, 1, "Всего полей верно (по актам)" if total else NAMES[field]).font = BOLD if total else BASE
        for i, r in enumerate(runs):
            a, b = _share(after[r].get(field)), _share(before[r].get(field))
            if a is not None and b is not None:
                cell = ws.cell(row, 2 + i, round((a - b) * 100, 1))
                cell.number_format, cell.font, cell.alignment = "+0;-0;0", BOLD if total else BASE, CENTER
        for c in range(1, k + 2):
            ws.cell(row, c).border = BORDER
        row += 1
    rng = f"B{first}:{get_column_letter(k + 1)}{row - 1}"
    ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
    ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=RED))
    return row + 2


def write_rerun(ws, row: int, base: str, extra: dict, clean: dict, n_clean: int) -> int:
    """Повторные прогоны на чистом наборе против прежних ответов той же модели: поле × (прежний, новый, Δ)."""
    for name, stats in extra.items():
        ws.cell(row, 1, f"Повторный прогон на чистом наборе ({n_clean} актов): {name}").font = SUBTITLE
        ws.cell(row + 1, 1, f"Сравнение с прежними ответами «{base}» на тех же актах и той же проверенной разметке.").font = NOTE
        row += 2
        header(ws, row, ["Поле", f"{base}: прежние ответы", name, "Разница, п.п.", "", "прежние: верно", "прежние: всего", "новый: верно", "новый: всего"])
        ws.cell(row, 5).fill = PatternFill(fill_type=None)
        row += 1
        first = row
        for field in [f for f in ORDER if f in stats or f in clean[base]] + ["__total__"]:
            total = field == "__total__"
            ws.cell(row, 1, "Всего полей верно (по актам)" if total else NAMES[field]).font = BOLD if total else BASE
            old, new = clean[base].get(field), stats.get(field)
            for c, stat in ((2, old), (3, new)):
                if stat and stat[1]:
                    cell = ws.cell(row, c, _share(stat))
                    cell.number_format, cell.font, cell.alignment = "0%", BOLD if total else BASE, CENTER
                    ws.cell(row, 6 if c == 2 else 8, stat[0]).font = INPUT
                    ws.cell(row, 7 if c == 2 else 9, stat[1]).font = INPUT
            if _share(old) is not None and _share(new) is not None:
                cell = ws.cell(row, 4, round((_share(new) - _share(old)) * 100, 1))
                cell.number_format, cell.font, cell.alignment = "+0;-0;0", BOLD if total else BASE, CENTER
            for c in range(1, 5):
                ws.cell(row, c).border = BORDER
            row += 1
        ws.conditional_formatting.add(f"D{first}:D{row - 1}", CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
        ws.conditional_formatting.add(f"D{first}:D{row - 1}", CellIsRule(operator="lessThan", formula=["0"], fill=RED))
        row += 2
    return row


def write_share(path: Path, runs: list, before: dict, clean: dict, full: dict, extra: dict, n_full: int, n_clean: int) -> None:
    """Один лист: общая доля верных полей по моделям — до, после (чистый, полный) и разница."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Доля верных полей"
    ws["A1"] = "Доля верных полей — до и после проверки эталонов"
    ws["A1"].font = TITLE
    ws["A2"] = (f"«Всего полей верно» по актам. До — {n_full} актов, прежняя разметка; после — проверенная разметка: "
                f"чистый набор {n_clean} актов без замечаний, полный {n_full} актов без нечитаемых полей.")
    ws["A2"].font = NOTE
    header(ws, 4, ["Модель", f"До ({n_full})", f"После: чистый ({n_clean})", f"После: полный ({n_full})",
                   "Чистый − до, п.п.", "Полный − до, п.п."])
    rows = [(r, before[r]["__total__"], clean[r]["__total__"], full[r]["__total__"]) for r in runs]
    rows += [(r, None, stats.get("clean", {}).get("__total__"), stats.get("full", {}).get("__total__")) for r, stats in extra.items()]
    for i, (name, b, c, u) in enumerate(rows, 5):
        ws.cell(i, 1, name).font = BASE
        for col, stat in ((2, b), (3, c), (4, u)):
            cell = ws.cell(i, col, _share(stat) if stat else "—")
            cell.number_format, cell.font, cell.alignment = "0%", BASE, CENTER
        for col, stat in ((5, c), (6, u)):
            if b and stat:
                cell = ws.cell(i, col, round((_share(stat) - _share(b)) * 100, 1))
                cell.number_format, cell.font, cell.alignment = "+0;-0;0", BASE, CENTER
        for col in range(1, 7):
            ws.cell(i, col).border = BORDER
    last = 4 + len(rows)
    for col in "BCD":
        ws.conditional_formatting.add(
            f"{col}5:{col}{last}", FormulaRule(formula=[f"AND(ISNUMBER({col}5),{col}5=MAX({col}$5:{col}${last}))"], fill=GREEN))
    ws.column_dimensions["A"].width = 52
    for col in "BCDEF":
        ws.column_dimensions[col].width = 16
    wb.save(path)


def write_report(path: Path, acts: list, runs: list, before: dict, clean: dict, full: dict, review_path: Path, before_path: Path,
                 extra: dict | None = None) -> None:
    n_full, n_clean = len(acts), sum(a["clean"] for a in acts)
    n_val_clean = sum(a["clean"] and a["split"] == "валидация" for a in acts)
    wb = Workbook()
    ws = wb.active
    ws.title = "Сводка"
    ws["A1"] = "Точность распознавания по полям: до и после проверки эталонов человеком"
    ws["A1"].font = TITLE
    notes = [
        f"«До» — {n_full} актов, прежние эталоны stage1_demo/labels (лист «Сводная таблица» в {before_path.name}).",
        f"«После» — те же ответы моделей, сверенные с проверенной разметкой ({review_path.name}).",
        f"Чистый набор — {n_clean} актов, где человек подтвердил все поля (валидационных среди них {n_val_clean}). "
        f"Полный набор — все {n_full} актов: ошибки эталона исправлены, нечитаемые поля в подсчёт не идут.",
        f"Дообученная 8B видела в обучении {n_clean - n_val_clean} из {n_clean} актов чистого набора — её оценка завышена.",
        "Сравнение — точное совпадение (регистр, ё/е, пробелы и знаки не учитываются). Зелёный фон — лучшее в строке.",
    ]
    for i, text in enumerate(notes, 3):
        cell = ws.cell(i, 1, text)
        cell.font, cell.alignment = BASE, WRAP
        ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=10)
    row = 3 + len(notes) + 1
    row, _ = write_table(ws, row, f"До: все {n_full} актов, прежняя разметка", "Значения из прежнего отчёта.", runs, before, n_full)
    row, _ = write_table(ws, row, f"После: чистый набор, {n_clean} актов без замечаний", "Проверенная разметка, акты без единого «нет» / «не читается».", runs, clean, n_clean)
    row, _ = write_table(ws, row, f"После: полный набор, {n_full} актов", "Ошибки эталона исправлены; поля «не читается» исключены (поэтому «всего» меньше).", runs, full, n_full)
    row = write_delta(ws, row, "Разница: чистый набор − до, п.п.", runs, clean, before)
    row = write_delta(ws, row, "Разница: полный набор − до, п.п.", runs, full, before)
    if extra:
        write_rerun(ws, row, runs[0], {r: s["clean"] for r, s in extra.items() if s.get("clean")}, clean, n_clean)
    ws.column_dimensions["A"].width = 34
    for c in range(2, 3 + 3 * len(runs)):
        ws.column_dimensions[get_column_letter(c)].width = 16
    ws.freeze_panes = "B3"

    # состав наборов
    ws = wb.create_sheet("Состав наборов")
    ws["A1"] = "Состав EVAL-наборов"
    ws["A1"].font = TITLE
    header(ws, 3, ["Акт", "Выборка", "Проверено «да»", "«нет»", "«не читается»", "Чистый набор", "Полный набор", "Полей исключено"])
    for i, a in enumerate(acts, 4):
        values = [a["image"], a["split"], a["verdicts"]["да"], a["verdicts"]["нет"], a["verdicts"]["не читается"],
                  "да" if a["clean"] else "нет", "да", len(a["skip"])]
        for c, v in enumerate(values, 1):
            cell = ws.cell(i, c, v)
            cell.font, cell.border = BASE, BORDER
        if a["clean"]:
            ws.cell(i, 6).fill = GREEN
    last = 3 + len(acts)
    ws.cell(last + 1, 1, "Итого").font = BOLD
    ws.cell(last + 1, 4, f"=SUM(D4:D{last})").font = BOLD
    ws.cell(last + 1, 5, f"=SUM(E4:E{last})").font = BOLD
    ws.cell(last + 1, 6, f'=COUNTIF(F4:F{last},"да")').font = BOLD
    ws.cell(last + 1, 7, f'=COUNTIF(G4:G{last},"да")').font = BOLD
    for c, w in zip("ABCDEFGH", (10, 12, 14, 8, 13, 13, 13, 15)):
        ws.column_dimensions[c].width = w

    # замечания
    ws = wb.create_sheet("Замечания")
    ws["A1"] = "Замечания проверяющего и как они учтены"
    ws["A1"].font = TITLE
    header(ws, 3, ["Акт", "Выборка", "Поле", "Вердикт", "Было в эталоне", "Исправление человека", "Как учтено"])
    row = 4
    for a in acts:
        for r in a["remarks"]:
            values = [a["image"], a["split"], r["label"], r["verdict"], r["was"], r["fix"], r["how"]]
            for c, v in enumerate(values, 1):
                cell = ws.cell(row, c, v)
                cell.font, cell.border, cell.alignment = BASE, BORDER, WRAP
            ws.cell(row, 4).fill = RED if r["verdict"] == "нет" else GREY
            row += 1
    for c, w in zip("ABCDEFG", (10, 12, 26, 13, 34, 34, 44)):
        ws.column_dimensions[c].width = w

    # по актам
    ws = wb.create_sheet("По актам")
    ws["A1"] = "Полей верно по каждому акту, проверенная разметка (полный набор)"
    ws["A1"].font = TITLE
    header(ws, 3, ["Акт", "Выборка", "Чистый"] + runs)
    for i, a in enumerate(acts, 4):
        ws.cell(i, 1, a["image"]).font = BASE
        ws.cell(i, 2, a["split"]).font = BASE
        ws.cell(i, 3, "да" if a["clean"] else "нет").font = BASE
        for j, r in enumerate(runs):
            pa = full["__per_act__"][r].get(a["image"])
            if pa:
                cell = ws.cell(i, 4 + j, "не распознан" if pa["failed"] else f"{pa['ok']}/{pa['total']}")
                cell.font, cell.alignment = BASE, CENTER
        for c in range(1, 4 + len(runs)):
            ws.cell(i, c).border = BORDER
    ws.column_dimensions["A"].width = 10
    for c in range(4, 4 + len(runs)):
        ws.column_dimensions[get_column_letter(c)].width = 16
    ws.freeze_panes = "D4"

    # условия
    ws = wb.create_sheet("Условия")
    rows = [
        ("Сформирован", datetime.date.today().isoformat()),
        ("Проверка эталонов", str(review_path.name)),
        ("Метрики «до»", f"{before_path.name}, лист «Сводная таблица», блок «Все финальные акты»"),
        ("Ответы моделей", "stage1_demo/results/*.jsonl (те же прогоны, что в прежнем отчёте; модели заново не запускались)"),
        ("Чистый набор", "акты, где все поля и строки таблицы отмечены «да»; stage1_demo/eval/eval_clean.jsonl"),
        ("Полный набор", "все проверенные акты: «нет» с исправлением → эталон исправлен; «не читается» и «нет» без значения → поле "
                         "исключено (у строки таблицы — вся строка); stage1_demo/eval/eval_full.jsonl"),
        ("Правило сравнения", "как в scripts/stage1_compare.py: точное совпадение после нормализации, суммы и числа — как числа"),
        ("Дообученная 8B, bf16", "есть только на 7 валидационных актах, поэтому в сводке не участвует"),
    ]
    for i, (k, v) in enumerate(rows, 1):
        ws.cell(i, 1, k).font = BOLD
        cell = ws.cell(i, 2, v)
        cell.font, cell.alignment = BASE, WRAP
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 110
    wb.save(path)


# ── main ───────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(description="EVAL-наборы по проверке эталонов и метрики «до / после»")
    parser.add_argument("--review", required=True, type=Path, help="заполненная книга Проверка_эталонов_Форма-13.xlsx")
    parser.add_argument("--before", default=Path("reports/accuracy_report_mac.xlsx"), type=Path, help="прежний отчёт (метрики «до»)")
    parser.add_argument("--out", default=Path("reports/eval_metrics_before_after.xlsx"), type=Path)
    parser.add_argument("--eval-dir", default=ROOT / "eval", type=Path)
    parser.add_argument("--share-out", type=Path, help="отдельный xlsx в один лист: общая доля верных полей по моделям")
    parser.add_argument("--extra-run", action="append", default=[], metavar="ИМЯ=ФАЙЛ", help="новый прогон (повторяется)")
    args = parser.parse_args()

    review = read_review(args.review.expanduser())
    acts = build_sets(review)
    unchecked = [a["image"] for a in acts if a["unchecked"]]
    if unchecked:
        raise SystemExit(f"Проверка не закончена — есть поля без вердикта: {unchecked}")

    args.eval_dir.mkdir(parents=True, exist_ok=True)
    (args.eval_dir / "review_verdicts.json").write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, subset in (("eval_full.jsonl", acts), ("eval_clean.jsonl", [a for a in acts if a["clean"]])):
        with (args.eval_dir / name).open("w", encoding="utf-8") as f:
            for a in subset:
                f.write(json.dumps({k: a[k] for k in ("image", "split", "clean", "skip", "target")}, ensure_ascii=False) + "\n")

    preds = {name: load_run(RESULTS / file) for name, file in RUNS}
    images = {a["image"] for a in acts}
    runs = [name for name, _ in RUNS if images <= set(preds[name])]  # только прогоны, покрывающие все акты

    # «до»: прежний отчёт, сверенный с пересчётом по старым эталонам
    before = read_before(args.before)
    recomputed = evaluate({r: preds[r] for r in runs}, slices={"all": images})["slices"]["all"]
    for r in runs:
        stats = _stats(recomputed, r)
        diff = {f: (before[r].get(f), v) for f, v in stats.items() if before[r].get(f) != v}
        if diff:
            raise SystemExit(f"«До» в {args.before} не совпадает с пересчётом для {r!r}: {diff}")

    labels = {a["image"]: {"target": a["target"], "final": True, "skip": set(a["skip"])} for a in acts}
    clean_images = {a["image"] for a in acts if a["clean"]}
    result = evaluate({r: preds[r] for r in runs}, labels=labels, slices={"clean": clean_images, "full": images})
    clean = {r: _stats(result["slices"]["clean"], r) for r in runs}
    full = {r: _stats(result["slices"]["full"], r) for r in runs}
    full["__per_act__"] = {r: result["slices"]["full"]["runs"][r]["per_act"] for r in runs}

    extra = {}
    for spec in args.extra_run:
        name, _, file = spec.rpartition("=")
        pred = load_run(Path(file))
        covered = {s: imgs for s, imgs in (("clean", clean_images), ("full", images)) if imgs <= set(pred)}
        if not covered:
            raise SystemExit(f"Прогон {name!r} не покрывает ни чистый, ни полный набор")
        res = evaluate({name: pred}, labels=labels, slices=covered)
        extra[name] = {s: _stats(res["slices"][s], name) for s in covered}
        extra[name]["__sec__"] = [json.loads(l).get("sec") for l in Path(file).read_text(encoding="utf-8").splitlines() if l.strip()]

    write_report(args.out, acts, runs, before, clean, full, args.review.expanduser(), args.before, extra)
    if args.share_out:
        write_share(args.share_out, runs, before, clean, full, extra, len(acts), len(clean_images))
        print(f"Доля верных полей: {args.share_out}")
    remarks = [r for a in acts for r in a["remarks"]]
    print(f"Актов: {len(acts)}, чистых: {len(clean_images)}, замечаний: {len(remarks)} "
          f"(«нет»: {sum(r['verdict'] == 'нет' for r in remarks)}, «не читается»: {sum(r['verdict'] == 'не читается' for r in remarks)})")
    print(f"«До» совпадает с пересчётом по {len(runs)} прогонам. Отчёт: {args.out}; наборы: {args.eval_dir}")
    base = runs[0]
    print(f"\n{'Поле':32} {'до':>6} {'чистый':>7} {'полный':>7}   ({base})")
    for f in [f for f in ORDER if f in clean[base]] + ["__total__"]:
        b, c, u = (_share(s[base].get(f)) for s in (before, clean, full))
        fmt = lambda x: f"{x * 100:5.0f}%" if x is not None else "    —"  # noqa: E731
        print(f"{NAMES.get(f, 'Всего полей верно'):32} {fmt(b)} {fmt(c):>7} {fmt(u):>7}")
    for name, stats in extra.items():
        sec = [x for x in stats["__sec__"] if x]
        print(f"\nПовторный прогон «{name}» на чистом наборе (среднее {sum(sec) / len(sec):.0f} с на акт):" if sec else f"\n{name}:")
        print(f"{'Поле':32} {'прежний':>8} {'новый':>7} {'Δ п.п.':>7}")
        for f in [f for f in ORDER if f in stats.get("clean", {})] + ["__total__"]:
            o, n = _share(clean[base].get(f)), _share(stats["clean"].get(f))
            d = f"{(n - o) * 100:+7.0f}" if o is not None and n is not None else "      —"
            print(f"{NAMES.get(f, 'Всего полей верно'):32} {fmt(o):>8} {fmt(n):>7} {d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
