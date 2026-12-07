"""Сравнение результатов распознавания с эталонами (только точное совпадение после нормализации).

    python3 scripts/stage1_compare.py \
        --run "Дообученная 8B, 8-бит=stage1_demo/results/finetuned_mlx8.jsonl" \
        --run "Другая модель=stage1_demo/results/other_model.jsonl" \
        --md stage1_demo/results/compare.md --json stage1_demo/results/compare.json

Срезы: «валидация» (7 актов из dataset/val.jsonl, не участвовали в обучении) и «все финальные» (35 актов;
28 из них дообученная модель видела в обучении). Прогон, не покрывающий акт, в этом акте не учитывается.
Акт, который не удалось распознать (ошибка в строке прогона, например нечитаемый ответ), считается нераспознанным:
все его поля — неверные (приложение по такому акту результата не выдаст).
Нормализация: регистр, ё/е, пробелы и знаки препинания не учитываются; частичное сходство не засчитывается.
"""
import argparse
import collections
import difflib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "stage1_demo"

STRICT_TEXT = ["act_number", "date", "object_number", "contract_date"]
TEXT = ["client", "address", "city", "contract_number", "contact_phone", "customer_person_name", "executor_org",
        "executor_person_name", "executor_name", "customer_name"]
NUMBERS = ["grand_total"]
BOOLS = ["executor_signature_present", "customer_signature_present", "stamp_present"]
LISTS: list = []  # флажков на Форме-15 нет
ITEM_TEXT = ["code", "name", "unit"]
ITEM_NUM = ["price", "quantity", "total"]

NAMES = {
    "act_number": "Номер заказ-наряда", "contract_number": "Номер договора", "contract_date": "Дата договора",
    "city": "Город", "contact_phone": "Телефон", "executor_org": "Исполнитель", "executor_person_name": "Исполнитель в лице", "date": "Дата", "object_number": "Номер объекта", "client": "Клиент", "address": "Адрес",
    "customer_person_name": "Заказчик в лице ФИО", "customer_person_position": "Должность заказчика",
    "executor_name": "ФИО исполнителя", "customer_name": "ФИО заказчика (подпись)", "completed_works": "Выполненные работы (текст)",
    "grand_total": "Итоговая сумма", "system_details": "Чекбоксы «система»", "work_category": "Чекбоксы «категория работ»",
    "executor_signature_present": "Подпись исполнителя", "customer_signature_present": "Подпись заказчика", "stamp_present": "Печать",
    "items_count": "Таблица: число строк", "items_rows": "Таблица: строка целиком верна", "item_code": "Строка: код",
    "item_name": "Строка: наименование", "item_unit": "Строка: ед. изм.", "item_price": "Строка: цена",
    "item_quantity": "Строка: количество", "item_total": "Строка: сумма",
}
ORDER = STRICT_TEXT + TEXT + NUMBERS + LISTS + BOOLS + ["items_count", "items_rows"] + ["item_" + k for k in ITEM_TEXT + ITEM_NUM]
# поля первого уровня, каждое из которых считается один раз на акт (для «полей верно / всего» по акту)
ACT_LEVEL = STRICT_TEXT + TEXT + NUMBERS + LISTS + BOOLS + ["items_count", "items_rows"]


def norm(value):
    if value is None:
        return None
    return re.sub(r"[^0-9a-zа-я]", "", str(value).lower().replace("ё", "е"))


def num(value):
    if value is None:
        return None
    try:
        return float(str(value).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [x for x in re.split(r"[,;\n]", value) if x.strip()]
    return list(value)


def compare_field(field, expected, actual) -> bool:
    if field in STRICT_TEXT or field in TEXT:
        return norm(expected) == norm(actual)
    if field in NUMBERS:
        return num(expected) == num(actual)
    if field in BOOLS:
        return bool(expected) == bool(actual) if expected is not None else actual in (None, False)
    if field in LISTS:
        return {norm(x) for x in as_list(expected)} == {norm(x) for x in as_list(actual)}
    raise KeyError(field)


def item_name_equal(expected, actual, similarity: float) -> bool:
    if similarity <= 0:
        return norm(expected) == norm(actual)
    a, b = norm(expected), norm(actual)
    if a is None or b is None:
        return a == b
    return (not a and not b) or difflib.SequenceMatcher(None, a, b).ratio() >= similarity


def compare_items(expected, actual, name_similarity: float, skip=frozenset()):
    """skip — ячейки без известного верного значения вида «items[1].code» (нумерация строк с 1, как в листе проверки);
    в подсчёт не идут, и строка с такой ячейкой не участвует в «строка целиком верна»."""
    expected, actual = expected or [], actual or []
    fields = {"items_count": len(expected) == len(actual)}
    sub = collections.defaultdict(list)
    rows_ok = 0
    rows_skipped = False
    for i, exp in enumerate(expected):
        act = actual[i] if i < len(actual) else {}
        row_ok = True
        for key in ITEM_TEXT + ITEM_NUM:
            if f"items[{i + 1}].{key}" in skip:
                rows_skipped = True
                continue
            if key in ITEM_TEXT:
                ok = item_name_equal(exp.get(key), act.get(key), name_similarity) if key == "name" else norm(exp.get(key)) == norm(act.get(key))
            else:
                ok = num(exp.get(key)) == num(act.get(key))
            sub["item_" + key].append(ok)
            row_ok &= ok
        rows_ok += row_ok
    if not rows_skipped:
        fields["items_rows"] = rows_ok == len(expected) and len(expected) == len(actual)
    return fields, sub


def load_labels() -> dict:
    """image -> {target, final}"""
    labels = {}
    for path in sorted((ROOT / "labels").glob("[0-9]*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        meta = data.get("meta", {})
        labels[Path(data["image"]).name] = {
            "target": data["target"],
            "final": meta.get("status") == "final" and bool(meta.get("verified_by_human")),
        }
    return labels


def load_val_names() -> set:
    names = set()
    path = ROOT / "dataset" / "val.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            image = json.loads(line)["image"]
            names.add(Path(image[0] if isinstance(image, list) else image).name)
    return names


def load_run(path: str) -> dict:
    """image -> данные распознавания; None — акт не удалось распознать (ошибка в строке прогона)."""
    preds = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            preds[row["image"]] = row["data"] if row.get("data") and "error" not in row else None
    return preds


def score_act(target: dict, data: dict | None, name_similarity: float, skip=frozenset()):
    """data=None — акт не распознан: все поля неверные (пустой ответ не получает баллов даже за поля с эталоном null).
    skip — поля без известного верного значения (человек отметил «не читается»): в подсчёт не идут."""
    failed = data is None
    data = data or {}
    fields = {f: compare_field(f, target.get(f), data.get(f)) for f in STRICT_TEXT + TEXT + NUMBERS + BOOLS + LISTS
              if f in target and f not in skip}
    item_fields, sub = compare_items(target.get("items"), data.get("items"), name_similarity, skip)
    item_fields = {f: ok for f, ok in item_fields.items() if f not in skip}
    fields.update(item_fields)
    if failed:
        fields = {f: False for f in fields}
        sub = {k: [False] * len(v) for k, v in sub.items()}
    return fields, sub


def evaluate(runs: dict, name_similarity: float = 0.0, labels: dict | None = None, slices: dict | None = None) -> dict:
    """labels — свои эталоны {image: {target, final, skip?}} (по умолчанию stage1_demo/labels);
    slices — свои срезы {имя: set(image)} (по умолчанию «val» и «all»)."""
    labels = labels if labels is not None else load_labels()
    if slices is None:
        final = {img for img, v in labels.items() if v["final"]}
        slices = {"val": load_val_names() & final, "all": final}
    result = {"slices": {}, "run_names": list(runs)}
    for slice_name, images in slices.items():
        per_run = {}
        for run, preds in runs.items():
            stats = collections.defaultdict(lambda: [0, 0])
            per_act = {}
            for img in sorted(images & set(preds)):
                fields, sub = score_act(labels[img]["target"], preds[img], name_similarity, labels[img].get("skip", ()))
                for f, ok in fields.items():
                    stats[f][0] += ok
                    stats[f][1] += 1
                for f, oks in sub.items():
                    stats[f][0] += sum(oks)
                    stats[f][1] += len(oks)
                act_fields = {f: ok for f, ok in fields.items() if f in ACT_LEVEL}
                per_act[img] = {"ok": sum(act_fields.values()), "total": len(act_fields), "failed": preds[img] is None,
                                "wrong": [NAMES[f] for f, ok in act_fields.items() if not ok]}
            per_run[run] = {"acts": len(per_act), "failed_acts": sum(a["failed"] for a in per_act.values()),
                            "fields": dict(stats), "per_act": per_act}
        result["slices"][slice_name] = {"images": sorted(images), "runs": per_run}
    return result


def _cell(stat) -> str:
    if not stat or not stat[1]:
        return "—"
    return f"{stat[0] / stat[1] * 100:.0f}% ({stat[0]}/{stat[1]})"


def render_markdown(result: dict) -> str:
    titles = {"val": "Валидация (7 актов, не участвовали в обучении)", "all": "Все финальные акты (35; 28 из них дообученная модель видела в обучении)"}
    runs = result["run_names"]
    lines = []
    for slice_name in ("val", "all"):
        data = result["slices"][slice_name]["runs"]
        lines += [f"### {titles[slice_name]}", "", "| Поле | " + " | ".join(runs) + " |", "|---|" + "---|" * len(runs)]
        lines.append("| Актов в срезе | " + " | ".join(str(data[r]["acts"]) for r in runs) + " |")
        lines.append("| Не удалось распознать (все поля неверные) | " + " | ".join(str(data[r]["failed_acts"]) for r in runs) + " |")
        for f in ORDER:
            if any(f in data[r]["fields"] for r in runs):
                lines.append(f"| {NAMES[f]} | " + " | ".join(_cell(data[r]["fields"].get(f)) for r in runs) + " |")
        totals = []
        for r in runs:
            ok = sum(a["ok"] for a in data[r]["per_act"].values())
            total = sum(a["total"] for a in data[r]["per_act"].values())
            totals.append(f"{ok / total * 100:.0f}% ({ok}/{total})" if total else "—")
        lines += ["| **Всего полей верно (по актам)** | " + " | ".join(totals) + " |", ""]
    lines += ["### По актам (полей верно из всего)", "", "| Акт | Выборка | " + " | ".join(runs) + " |", "|---|---|" + "---|" * len(runs)]
    val_images = set(result["slices"]["val"]["images"])
    for img in result["slices"]["all"]["images"]:
        cells = []
        for r in runs:
            a = result["slices"]["all"]["runs"][r]["per_act"].get(img)
            cells.append(("не распознан" if a["failed"] else f"{a['ok']}/{a['total']}") if a else "—")
        lines.append(f"| {img} | {'валидация' if img in val_images else 'обучение'} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Сравнение прогонов OCR с эталонами")
    parser.add_argument("--run", action="append", required=True, metavar="ИМЯ=ФАЙЛ", help="повторяется для каждого прогона")
    parser.add_argument("--md", help="куда записать markdown-отчёт")
    parser.add_argument("--json", help="куда записать данные для таблиц (json)")
    parser.add_argument("--item-name-similarity", type=float, default=0.0,
                        help="0 = наименование строки таблицы сравнивается точно (по умолчанию); 0.85 = как в первом отчёте")
    args = parser.parse_args()

    runs = {}
    for spec in args.run:
        name, _, path = spec.rpartition("=")
        runs[name] = load_run(path)
    result = evaluate(runs, args.item_name_similarity)
    text = render_markdown(result)
    print(text)
    if args.md:
        Path(args.md).write_text(text, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
