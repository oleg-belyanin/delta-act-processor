"""Сводка по полям: прежний и новый прогон одной модели на одном наборе актов (проверенная разметка).

    python3 scripts/stage1_rerun_compare.py \
        --before stage1_demo/results/finetuned_mlx8.jsonl \
        --after stage1_demo/results/finetuned_mlx8_clean.jsonl \
        --name "Дообученная 8B, 8-бит" --out reports/eval_8b_rerun_compare.xlsx

Эталон и набор актов — stage1_demo/eval/eval_clean.jsonl (его делает stage1_eval_review.py). Лист «До и сейчас»: сводка
дельты и поле × (до, сейчас, разница в полях и п.п., сколько ответов стало верными / неверными, сколько актов изменили
ответ). Лист «По актам»: дельта каждого акта и какие поля в нём стали верными или неверными. «Изменился ответ» считается
по правилу сравнения поля, а не побуквенно.
"""
import argparse
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font, PatternFill

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage1_compare import ACT_LEVEL, NAMES, ORDER, ROOT, compare_field, evaluate, load_run, score_act  # noqa: E402
from stage1_eval_review import CENTER, GREEN, NOTE, RED, SUBTITLE, TITLE  # noqa: E402
from stage1_report_xlsx import BASE, BOLD, BORDER, INPUT, WRAP, header  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Сравнение прежнего и нового прогона одной модели")
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--after", required=True, type=Path)
    parser.add_argument("--name", default="модель")
    parser.add_argument("--before-label", default="24.09", help="подпись прогона «до» в шапке листа")
    parser.add_argument("--after-label", default="", help="подпись прогона «сейчас» в шапке листа")
    parser.add_argument("--set", default=ROOT / "eval" / "eval_clean.jsonl", type=Path, help="набор актов с проверенным эталоном")
    parser.add_argument("--out", default=Path("reports/eval_8b_rerun_compare.xlsx"), type=Path)
    args = parser.parse_args()

    rows = [json.loads(l) for l in args.set.read_text(encoding="utf-8").splitlines() if l.strip()]
    labels = {r["image"]: {"target": r["target"], "final": True, "skip": set(r["skip"])} for r in rows}
    images = set(labels)
    old, new = load_run(str(args.before)), load_run(str(args.after))
    missing = sorted(images - (set(old) & set(new)))
    if missing:
        raise SystemExit(f"Прогоны не покрывают акты: {missing}")
    runs = {"до": old, "сейчас": new}
    res = evaluate(runs, labels=labels, slices={"set": images})["slices"]["set"]["runs"]
    stats = {}
    for k in runs:
        s = {f: list(v) for f, v in res[k]["fields"].items()}
        acts = res[k]["per_act"].values()
        s["__total__"] = [sum(a["ok"] for a in acts), sum(a["total"] for a in acts)]
        stats[k] = s

    # дельта по ячейкам: для каждого поля — сколько ответов стало верными и сколько неверными; по актам — какие поля
    gained, lost = {}, {}
    per_act = []
    for image in sorted(images):
        target, skip = labels[image]["target"], labels[image]["skip"]
        (f_old, sub_old), (f_new, sub_new) = score_act(target, old[image], 0.0, skip), score_act(target, new[image], 0.0, skip)
        pairs = [(f, f_old[f], f_new.get(f)) for f in f_old]
        pairs += [(f, a, b) for f in sub_old for a, b in zip(sub_old[f], sub_new.get(f, []))]
        for f, a, b in pairs:
            if b and not a:
                gained[f] = gained.get(f, 0) + 1
            elif a and not b:
                lost[f] = lost.get(f, 0) + 1
        acts = (res["до"]["per_act"][image], res["сейчас"]["per_act"][image])
        per_act.append((image, acts[0]["ok"], acts[1]["ok"], acts[0]["total"],
                        [NAMES[f] for f in ACT_LEVEL if f in f_old and f_new.get(f) and not f_old[f]],
                        [NAMES[f] for f in ACT_LEVEL if f in f_old and f_old[f] and not f_new.get(f)]))
    gained["__total__"] = sum(v for f, v in gained.items() if f in ACT_LEVEL)
    lost["__total__"] = sum(v for f, v in lost.items() if f in ACT_LEVEL)

    def changed(field):
        """В скольких актах ответ модели изменился (по правилу сравнения поля); None — для полей строк таблицы."""
        if field not in ACT_LEVEL or field in ("items_count", "items_rows"):
            return None
        return sum(not compare_field(field, (old[i] or {}).get(field), (new[i] or {}).get(field)) for i in sorted(images))

    wb = Workbook()
    ws = wb.active
    ws.title = "До и сейчас"
    ws["A1"] = f"{args.name}: выделение полей — до и сейчас"
    ws["A1"].font = TITLE
    ws["A2"] = (f"Один набор — {len(images)} актов без замечаний проверяющего, одна проверенная разметка. «До» — {args.before.name} ({args.before_label}), "
                f"«сейчас» — {args.after.name}{f' ({args.after_label})' if args.after_label else ''}. Точное совпадение (регистр, ё/е, пробелы и знаки не учитываются).")
    ws["A2"].font = NOTE
    (b_ok, b_n), (a_ok, a_n) = stats["до"]["__total__"], stats["сейчас"]["__total__"]
    better = sum(a > b for _, b, a, *_ in per_act)
    worse = sum(a < b for _, b, a, *_ in per_act)
    ws["A3"] = (f"Дельта: {a_ok - b_ok:+d} полей ({b_ok}/{b_n} = {b_ok / b_n:.1%} → {a_ok}/{a_n} = {a_ok / a_n:.1%}, "
                f"{(a_ok / a_n - b_ok / b_n) * 100:+.1f} п.п.). Стало верно {gained['__total__']}, стало неверно {lost['__total__']}. "
                f"Актов лучше {better}, хуже {worse}, без изменений {len(per_act) - better - worse}.")
    ws["A3"].font = SUBTITLE
    header(ws, 5, ["Поле", "До: верно", "До: всего", "До", "Сейчас: верно", "Сейчас: всего", "Сейчас", "Разница, полей",
                   "Разница, п.п.", "Стало верно", "Стало неверно", "Актов с изменённым ответом"])
    row = 6
    first = row
    for field in [f for f in ORDER if f in stats["до"] or f in stats["сейчас"]] + ["__total__"]:
        total = field == "__total__"
        ws.cell(row, 1, "Всего полей верно (по актам)" if total else NAMES[field]).font = BOLD if total else BASE
        for c, k in ((2, "до"), (5, "сейчас")):
            ok, n = stats[k].get(field, (0, 0))
            ws.cell(row, c, ok).font = INPUT
            ws.cell(row, c + 1, n).font = INPUT
            cell = ws.cell(row, c + 2, f'=IF({chr(ord("A") + c)}{row}=0,"",{chr(ord("A") + c - 1)}{row}/{chr(ord("A") + c)}{row})')
            cell.number_format, cell.font, cell.alignment = "0%", BOLD if total else BASE, CENTER
        delta = ws.cell(row, 8, f"=E{row}-B{row}")
        delta.number_format, delta.font, delta.alignment = "+0;-0;0", BOLD if total else BASE, CENTER
        diff = ws.cell(row, 9, f'=IF(AND(ISNUMBER(D{row}),ISNUMBER(G{row})),(G{row}-D{row})*100,"")')
        diff.number_format, diff.font, diff.alignment = "+0.0;-0.0;0", BOLD if total else BASE, CENTER
        for c, src in ((10, gained), (11, lost)):
            cell = ws.cell(row, c, src.get(field, 0))
            cell.font, cell.alignment = BOLD if total else BASE, CENTER
        n_changed = changed(field)
        if n_changed is not None:
            ws.cell(row, 12, n_changed).alignment = CENTER
        for c in range(1, 13):
            ws.cell(row, c).border = BORDER
        row += 1
    for rng in (f"H{first}:I{row - 1}",):
        ws.conditional_formatting.add(rng, CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
        ws.conditional_formatting.add(rng, CellIsRule(operator="lessThan", formula=["0"], fill=RED))
    ws.conditional_formatting.add(f"J{first}:J{row - 1}", CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
    ws.conditional_formatting.add(f"K{first}:K{row - 1}", CellIsRule(operator="greaterThan", formula=["0"], fill=RED))
    ws.column_dimensions["A"].width = 34
    for col in "BCDEFGHIJK":
        ws.column_dimensions[col].width = 13
    ws.column_dimensions["L"].width = 17
    ws.freeze_panes = "B6"

    wa = wb.create_sheet("По актам")
    wa["A1"] = f"{args.name}: дельта по актам"
    wa["A1"].font = TITLE
    wa["A2"] = "Поля уровня акта (без ячеек строк таблицы). Зелёным — акт стал лучше, красным — хуже."
    wa["A2"].font = NOTE
    header(wa, 4, ["Акт", "До: верно", "Сейчас: верно", "Всего полей", "Разница, полей", "Стало верно", "Стало неверно"])
    r = 5
    for image, b, a, n, plus, minus in per_act:
        values = [image, b, a, n, f"=C{r}-B{r}", ", ".join(plus) or "—", ", ".join(minus) or "—"]
        for c, v in enumerate(values, 1):
            cell = wa.cell(r, c, v)
            cell.font, cell.border = BASE, BORDER
            cell.alignment = CENTER if c <= 5 else WRAP
        wa.cell(r, 5).number_format = "+0;-0;0"
        r += 1
    for c, f in ((1, "Итого"), (2, f"=SUM(B5:B{r - 1})"), (3, f"=SUM(C5:C{r - 1})"), (4, f"=SUM(D5:D{r - 1})"), (5, f"=C{r}-B{r}")):
        cell = wa.cell(r, c, f)
        cell.font, cell.border, cell.alignment = BOLD, BORDER, CENTER
    wa.cell(r, 5).number_format = "+0;-0;0"
    wa.conditional_formatting.add(f"E5:E{r}", CellIsRule(operator="greaterThan", formula=["0"], fill=GREEN))
    wa.conditional_formatting.add(f"E5:E{r}", CellIsRule(operator="lessThan", formula=["0"], fill=RED))
    wa.column_dimensions["A"].width = 12
    for col in "BCDE":
        wa.column_dimensions[col].width = 13
    wa.column_dimensions["F"].width = 55
    wa.column_dimensions["G"].width = 55
    wa.freeze_panes = "B5"
    wb.save(args.out)

    print(f"{'Поле':32} {'до':>9} {'сейчас':>9} {'Δ п.п.':>7} {'изм.':>5}")
    for field in [f for f in ORDER if f in stats["до"]] + ["__total__"]:
        a, b = stats["до"].get(field), stats["сейчас"].get(field)
        c = changed(field)
        print(f"{NAMES.get(field, 'Всего полей верно'):32} {a[0]:>3}/{a[1]:<5} {b[0]:>3}/{b[1]:<5} {(b[0] / b[1] - a[0] / a[1]) * 100:+7.1f} {'' if c is None else c:>5}")
    print(ws["A3"].value)
    print(f"\n-> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
