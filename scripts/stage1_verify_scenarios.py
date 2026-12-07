"""Сценарии для проверки гипотезы «сверка с заранее известными значениями» (что прислал бы Стройбат).

    python3 scripts/stage1_verify_scenarios.py                   # 35 актов -> eval/verify_scenarios_full.jsonl
    python3 scripts/stage1_verify_scenarios.py --set clean       # 14 чистых -> eval/verify_scenarios_clean.jsonl

Сценарии на акт:
  clean         — ожидаемые значения равны эталону (правильный ответ по каждому полю — «совпадает»);
  perturbed_<k> — эталон с --per-act внесёнными ошибками (правдоподобные ошибки заявки), --seeds наборов;
  wrong_act     — подсказка целиком от другого акта выборки (Стройбат прислал не ту заявку).
Ячейки из skip эталона (верное значение неизвестно) в подсказку не попадают; строка таблицы из skip
записывается в excluded_rows — скорер не считает её «лишней», если модель её найдёт.
Типы ошибок выбираются детерминированно (seed = номер акта и набора) с выравниванием частот по выборке.

Файл прогона 08.10 (stage1_demo/eval/verify_scenarios.jsonl, 14 актов, 3 ошибки) построен прежней версией
этого скрипта и не перезаписывается.
"""
import argparse
import collections
import datetime
import json
import random
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "stage1_demo"
HEADER = ["act_number", "date", "client", "object_number", "address", "executor_name", "grand_total"]
TYPES = ["digit_act", "digit_object", "swap_number", "date", "client", "executor", "letter_name",
         "address", "grand_total", "item_qty", "item_price", "item_drop", "item_add"]
VOWELS = "аеиоуыэюя"
CONSONANTS = "бвгджзклмнпрстфхцчшщ"


def norm(value) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", str(value or "").lower().replace("ё", "е"))


def to_num(value):
    if value is None or value == "":
        return None
    try:
        return float(re.sub(r",+", ".", str(value).replace(" ", "")))
    except ValueError:
        return None


def clean_num(value):
    n = to_num(value)
    return None if n is None else (int(n) if n == int(n) else n)


def stroybat_number(value):
    """«СЗ 81 - 70001» -> «СЗ81-70001», «СЗ-10-50999» -> «СЗ10-50999»."""
    if not value:
        return None
    s = re.sub(r"\s+", "", value)
    return re.sub(r"^([^\d-]+)-", r"\1", s)


def text(value):
    return re.sub(r"\s+", " ", value).strip() if value else None


def expected_from_target(t: dict, skip: set) -> tuple[dict, list]:
    expected = {
        "act_number": stroybat_number(t.get("act_number")),
        "date": t.get("date"),
        "client": text(t.get("client")),
        "object_number": stroybat_number(t.get("object_number")),
        "address": text(t.get("address")),
        "executor_name": text(t.get("executor_name")),
        "grand_total": clean_num(t.get("grand_total")),
        "items": [],
    }
    for field in HEADER:
        if field in skip:
            expected[field] = None
    excluded = []
    for i, row in enumerate(t.get("items") or [], 1):
        item = {
            "code": re.sub(r"\s+", "", row["code"]) if row.get("code") else None,
            "name": text(row.get("name")),
            "quantity": clean_num(row.get("quantity")),
            "price": clean_num(row.get("price")),
            "total": clean_num(row.get("total")),
        }
        if any(s.startswith(f"items[{i}].") for s in skip):
            excluded.append(item)
        else:
            expected["items"].append(item)
    return expected, excluded


def last_group_digits(value: str) -> list[int]:
    positions = [m.start() for m in re.finditer(r"\d", value)]
    tail = value.rfind("-")
    return [p for p in positions if p > tail] or positions


def change_digit(value: str, rng: random.Random) -> str:
    pos = rng.choice(last_group_digits(value))
    return value[:pos] + str((int(value[pos]) + rng.randint(1, 9)) % 10) + value[pos + 1:]


def swap_digits(value: str, rng: random.Random) -> str | None:
    """Переставляет две соседние разные цифры в рукописной части номера."""
    pos = last_group_digits(value)
    pairs = [(a, b) for a, b in zip(pos, pos[1:]) if b == a + 1 and value[a] != value[b]]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    return value[:a] + value[b] + value[a] + value[b + 1:]


def change_letter(value: str, rng: random.Random) -> str | None:
    """Меняет одну букву (не первую) в самом длинном слове — фамилии или названии — на букву того же класса."""
    words = list(re.finditer(r"[А-Яа-яЁё]{4,}", value))
    if not words:
        return None
    word = max(words, key=lambda m: len(m.group()))
    positions = [i for i in range(word.start() + 1, word.end()) if value[i].lower() in VOWELS + CONSONANTS]
    if not positions:
        return None
    pos = rng.choice(positions)
    pool = VOWELS if value[pos].lower() in VOWELS else CONSONANTS
    new = rng.choice([c for c in pool if c != value[pos].lower()])
    return value[:pos] + (new.upper() if value[pos].isupper() else new) + value[pos + 1:]


def change_house(address: str, rng: random.Random) -> str | None:
    match = re.search(r"(?:д\.?|дом)\s*(\d+)", address)
    if match:
        start, end = match.span(1)
    else:
        numbers = list(re.finditer(r"\d+", address))
        if not numbers:
            return None
        start, end = numbers[-1].span()
    return address[:start] + str(int(address[start:end]) + rng.randint(1, 9)) + address[end:]


def other_value(field: str, current: str, pool: list[dict], rng: random.Random) -> str | None:
    options = sorted({p[field] for p in pool if p.get(field) and norm(p[field]) != norm(current)})
    return rng.choice(options) if options else None


def perturb(expected: dict, kind: str, pool: list[dict], rng: random.Random, touched: set) -> dict | None:
    """Портит ожидаемые значения на месте; возвращает описание ошибки или None, если тип не применим.
    touched — коды строк, уже изменённых в этом сценарии (одну строку портим не больше одного раза)."""
    items = expected["items"]

    def header(field, sent):
        if sent is None or norm(sent) == norm(expected[field]):
            return None
        record = {"type": kind, "field": field, "truth": expected[field], "sent": sent}
        expected[field] = sent
        return record

    if kind in ("digit_act", "digit_object"):
        field = "act_number" if kind == "digit_act" else "object_number"
        return header(field, change_digit(expected[field], rng)) if expected[field] else None
    if kind == "swap_number":
        fields = [f for f in ("act_number", "object_number") if expected[f] and swap_digits(expected[f], random.Random(0))]
        if not fields:
            return None
        field = rng.choice(fields)
        return header(field, swap_digits(expected[field], rng))
    if kind == "date":
        try:  # на бланке бывает невозможная дата (33.43.2026) — сдвигать нечего
            day = datetime.datetime.strptime(expected["date"] or "", "%d.%m.%Y")
        except ValueError:
            return None
        return header("date", (day + datetime.timedelta(days=rng.choice([-3, -2, -1, 1, 2, 3]))).strftime("%d.%m.%Y"))
    if kind in ("client", "executor"):
        field = "client" if kind == "client" else "executor_name"
        return header(field, other_value(field, expected[field], pool, rng)) if expected[field] else None
    if kind == "letter_name":
        fields = [f for f in ("executor_name", "client") if expected[f] and change_letter(expected[f], random.Random(0))]
        if not fields:
            return None
        field = rng.choice(fields)
        return header(field, change_letter(expected[field], rng))
    if kind == "address":
        return header("address", change_house(expected["address"], rng)) if expected["address"] else None
    if kind == "grand_total":
        if expected["grand_total"] is None:
            return None
        return header("grand_total", expected["grand_total"] + rng.choice([100, 200, 300, 500]))

    free = [i for i, r in enumerate(items) if norm(r["code"]) not in touched]
    if kind == "item_drop":
        if len(items) < 2 or not free:
            return None
        dropped = items.pop(rng.choice(free))
        touched.add(norm(dropped["code"]))
        return {"type": kind, "field": "items", "code": dropped["code"], "truth": dropped, "sent": None}
    if kind == "item_add":
        present = {norm(r["code"]) for r in items} | touched
        candidates = [r for p in pool for r in p["items"] if norm(r["code"]) not in present and r.get("name")]
        if not candidates:
            return None
        added = dict(rng.choice(sorted(candidates, key=lambda r: (r["code"] or "", r["name"] or ""))))
        items.insert(rng.randint(0, len(items)), added)
        touched.add(norm(added["code"]))
        return {"type": kind, "field": "items", "code": added["code"], "truth": None, "sent": added}
    if kind == "item_qty":
        rows = [i for i in free if items[i]["quantity"] is not None]
        if not rows:
            return None
        row = items[rng.choice(rows)]
        truth = dict(row)
        row["quantity"] = row["quantity"] + rng.choice([1, 2])
        if row["price"]:
            row["total"] = row["price"] * row["quantity"]
        touched.add(norm(row["code"]))
        return {"type": kind, "field": "items", "code": row["code"], "truth": truth, "sent": dict(row)}
    if kind == "item_price":
        rows = [i for i in free if items[i]["price"]]
        if not rows:
            return None
        row = items[rng.choice(rows)]
        truth = dict(row)
        row["price"] = row["price"] + rng.choice([100, 200, 300])
        row["total"] = row["price"] * (row["quantity"] or 1)
        touched.add(norm(row["code"]))
        return {"type": kind, "field": "items", "code": row["code"], "truth": truth, "sent": dict(row)}
    raise KeyError(kind)


def main() -> int:
    parser = argparse.ArgumentParser(description="Сценарии сверки с подсказками")
    parser.add_argument("--set", choices=["clean", "full"], default="full")
    parser.add_argument("--seeds", type=int, default=2, help="сколько испорченных сценариев на акт")
    parser.add_argument("--per-act", type=int, default=4, help="ошибок в одном испорченном сценарии")
    parser.add_argument("--no-wrong-act", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    source = ROOT / "eval" / ("eval_full.jsonl" if args.set == "full" else "eval_clean.jsonl")
    out_path = args.out or ROOT / "eval" / f"verify_scenarios_{args.set}.jsonl"
    if out_path.resolve() == (ROOT / "eval" / "verify_scenarios.jsonl").resolve():
        raise SystemExit("verify_scenarios.jsonl — сценарии прогона 08.10, не перезаписываю")

    acts = [json.loads(l) for l in source.read_text(encoding="utf-8").splitlines() if l.strip()]
    built = [expected_from_target(a["target"], set(a.get("skip") or [])) for a in acts]
    pool = [e for e, _ in built]
    used = collections.Counter()
    out = []
    for n, act in enumerate(acts):
        expected, excluded = built[n]
        meta = {"image": act["image"], "split": act.get("split"), "clean_set": act.get("clean"), "excluded_rows": excluded}
        out.append({**meta, "scenario": "clean", "expected": expected, "perturbations": []})
        for k in range(1, args.seeds + 1):
            rng = random.Random(int(re.sub(r"\D", "", Path(act["image"]).stem) or 0) * 100 + k)
            broken = json.loads(json.dumps(expected))
            records, touched, tried = [], set(), set()
            while len(records) < args.per_act:
                # самый редкий пока тип, ничьи — случайно: частоты типов выравниваются по всей выборке
                options = [t for t in TYPES if t not in tried]
                if not options:
                    break
                kind = min(options, key=lambda t: (used[t], rng.random()))
                tried.add(kind)
                record = perturb(broken, kind, pool, rng, touched)
                if record:
                    records.append(record)
                    used[kind] += 1
            out.append({**meta, "scenario": f"perturbed_{k}", "expected": broken, "perturbations": records})
        if not args.no_wrong_act:
            donor = (n + len(acts) // 2) % len(acts)
            out.append({**meta, "scenario": "wrong_act", "expected": json.loads(json.dumps(pool[donor])),
                        "perturbations": [{"type": "wrong_act", "field": "*", "donor": acts[donor]["image"]}]})

    out_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8")
    print(f"{out_path}: {len(out)} сценариев ({len(acts)} актов), внесено ошибок {sum(used.values())}: {dict(used)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
