"""Оценка гипотезы «сверка с заранее известными значениями»: база A (читаем без подсказки, сравнивает код)
против режимов с подсказкой.

    python3 scripts/stage1_verify_score.py \
        --scenarios stage1_demo/eval/verify_scenarios_full.jsonl \
        --a stage1_demo/results/finetuned_mlx8_full_pp.jsonl \
        --v1 stage1_demo/results/verify_full_v1.jsonl --v2 stage1_demo/results/verify_full_v2.jsonl \
        --out stage1_demo/results/verify_full_compare

Прогон 08.10 (14 актов): --scenarios stage1_demo/eval/verify_scenarios.jsonl
    --a stage1_demo/results/finetuned_mlx8_clean_pp1600.jsonl --v1 stage1_demo/results/verify_8b.jsonl

Единицы оценки:
  ячейка шапки или ячейка строки таблицы (код, наименование, количество, цена, сумма);
  row_absent — строка из заявки, которой нет на бланке (система должна её отметить);
  row_extra  — строка бланка, которой нет в заявке (система должна сообщить о лишней строке).
Правильный вердикт выводится из разницы «подсказка — эталон» (сценарий clean того же акта), поэтому одинаково
работает для внесённых ошибок и для сценария wrong_act. Ячейки без эталона (skip) не оцениваются.

Варианты:
  A        — текущий пайплайн без подсказки, сравнение кодом (нечёткое для текстов);
  B        — промпт v1, вердикт самой модели (match/mismatch/unreadable);
  B-read   — промпт v1, но вердикт по observed модели строит код;
  H        — B-read, но номера, дата и итог берутся из A (чтение без подсказки);
  V2       — промпт v2: модель только читает со справочником и выписывает все строки бланка, всё сравнивает код;
  V2+A     — V2 с номерами, датой и итогом из A;
  V2-strict — V2, но тексты сравниваются строго (после нормализации), без допуска на расхождение прочтения:
             с подсказкой модель читает текст почти без ошибок, а допуск прячет замену одной буквы;
  V2-guard — V2-strict + предохранитель от поддакивания: ячейка отмечается, если чтение без подсказки (A)
             противоречит заявке там, где A читает надёжно: числа в строках таблицы, цифры адреса,
             имя клиента/исполнителя с низким сходством (< 0.6). Номера и дату предохранитель не трогает —
             без подсказки они читаются хуже, чем с ней;
  B-guard  — то же для промпта v1.
«Отмечено» = вердикт не «совпадает» (расхождение или «не прочитано» — оба уходят на проверку).
"""
import argparse
import collections
import difflib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage1_compare import norm, num  # noqa: E402

HEADER = ["act_number", "date", "client", "object_number", "address", "executor_name", "grand_total"]
CELLS = ["code", "name", "quantity", "price", "total"]
NUMERIC = {"grand_total", "quantity", "price", "total"}
BY_DIGITS = {"act_number", "object_number"}
BLIND = ["act_number", "object_number", "date", "grand_total"]  # поля, которые гибриды берут из чтения без подсказки
SUBTLE = {"swap_number", "letter_name"}
FIELD_RU = {"act_number": "Номер акта", "date": "Дата", "client": "Клиент", "object_number": "Номер объекта",
            "address": "Адрес", "executor_name": "Исполнитель", "grand_total": "Итог", "code": "Строка: код",
            "name": "Строка: наименование", "quantity": "Строка: количество", "price": "Строка: цена",
            "total": "Строка: сумма", "row_absent": "Строка заявки, которой нет на бланке",
            "row_extra": "Строка бланка, которой нет в заявке"}
TYPE_RU = {"digit_act": "цифра в номере акта", "digit_object": "цифра в номере объекта",
           "swap_number": "переставлены цифры номера", "date": "дата ±1–3 дня", "client": "чужой клиент",
           "executor": "чужой исполнитель", "letter_name": "одна буква в фамилии/названии", "address": "другой номер дома",
           "grand_total": "другой итог", "item_qty": "количество в строке", "item_price": "цена в строке",
           "item_drop": "лишняя строка на бланке", "item_add": "в заявке строка, которой нет на бланке",
           "wrong_act": "чужой акт целиком"}
VARIANTS = ["A", "B", "B-read", "H", "V2", "V2+A", "V2-strict", "V2-guard", "B-guard"]
GUARD_NAME_SIMILARITY = 0.6


# --- сравнение ---------------------------------------------------------------------------------------------

def digits(value) -> str:
    return re.sub(r"\D", "", str(value)) if value is not None else ""


def same(field: str, a, b, fuzzy: bool = False) -> bool:
    """Равны ли значения поля. fuzzy — допуск на расхождение прочтения в текстах (сходство >= 0.85 при тех же цифрах)."""
    if field in NUMERIC:
        return num(a) is not None and num(a) == num(b)
    if field in BY_DIGITS:
        return digits(a) != "" and digits(a) == digits(b)
    if field == "code":
        return digits(a) == digits(b) and (fuzzy or norm(a) == norm(b))
    x, y = norm(a), norm(b)
    if x == y:
        return True
    if not fuzzy or not x or not y or field == "date":
        return False
    return difflib.SequenceMatcher(None, x, y).ratio() >= 0.85 and digits(a) == digits(b)


def verdict(field: str, expected, observed) -> str:
    if observed in (None, "", []):
        return "unreadable"
    return "match" if same(field, expected, observed, fuzzy=True) else "mismatch"


def row_key(row: dict) -> str:
    return norm(row.get("code"))


def match_rows(expected_rows: list[dict], actual_rows: list[dict]) -> tuple[dict, list]:
    """Каждой ожидаемой строке — прочитанная строка (по коду, затем по цифрам кода, затем по наименованию);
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
                    ok = bool(row_key(exp)) and row_key(exp) == row_key(act)
                elif step == 1:
                    ok = bool(digits(exp.get("code"))) and digits(exp.get("code")) == digits(act.get("code"))
                else:
                    a, b = norm(exp.get("name")), norm(act.get("name"))
                    ok = bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7
                if ok:
                    used.add(j)
                    found[i] = act
                    break
    rest = [a for j, a in enumerate(actual_rows)
            if j not in used and isinstance(a, dict) and (a.get("code") or a.get("name"))]
    return found, rest


def mentions(entry, row: dict) -> bool:
    """Упоминает ли запись о лишней строке (строка или объект) данную строку бланка."""
    if isinstance(entry, dict):
        if row_key(row) and row_key(row) == norm(entry.get("code")):
            return True
        if digits(row.get("code")) and digits(row.get("code")) == digits(entry.get("code")):
            return True
        a, b = norm(row.get("name")), norm(entry.get("name"))
        return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7
    text = norm(entry)
    return any(k and k in text for k in (row_key(row), norm(row.get("name"))))


# --- чтения вариантов в общем виде: header{field: (status|None, observed)}, rows{i: {cell: (status|None, observed)} | None}, extras[] ---

def reading_a(data: dict, expected: dict) -> dict:
    found, rest = match_rows(expected["items"], data.get("items") or [])
    return {"header": {f: (None, data.get(f)) for f in HEADER},
            "rows": {i: ({c: (None, r.get(c)) for c in CELLS} if r else None)
                     for i, r in ((i, found.get(i)) for i in range(len(expected["items"])))},
            "extras": rest}


def reading_v1(data: dict, expected: dict) -> dict:
    def cell(entry):
        if isinstance(entry, dict):
            status = str(entry.get("status", "")).strip().lower()
            return (status if status in ("match", "mismatch", "unreadable") else "unreadable"), entry.get("observed")
        return "unreadable", None
    fields = data.get("fields") or {}
    by_row = {}
    for idx, entry in enumerate(data.get("items") or []):
        if isinstance(entry, dict):
            by_row.setdefault(entry.get("row", idx + 1), entry)
    rows = {}
    for i in range(len(expected["items"])):
        entry = by_row.get(i + 1)
        rows[i] = {c: cell(entry.get(c)) for c in CELLS} if entry else None
    extras = data.get("extra_rows") or []
    return {"header": {f: cell(fields.get(f)) for f in HEADER}, "rows": rows,
            "extras": extras if isinstance(extras, list) else []}


def reading_v2(data: dict, expected: dict) -> dict:
    found, rest = match_rows(expected["items"], data.get("sheet_rows") or [])
    return {"header": {f: (None, data.get(f)) for f in HEADER},
            "rows": {i: ({c: (None, r.get(c)) for c in CELLS} if r else None)
                     for i, r in ((i, found.get(i)) for i in range(len(expected["items"])))},
            "extras": rest}


# --- единицы оценки ------------------------------------------------------------------------------------------

def units_for(sc: dict, truth: dict) -> list[dict]:
    """truth — ожидаемые значения сценария clean того же акта (эталон в виде заявки)."""
    exp = sc["expected"]
    types_by_field = {p["field"]: p["type"] for p in sc["perturbations"] if p.get("field") in HEADER}
    types_by_code = {norm(p.get("code") or (p.get("truth") or {}).get("code")): p["type"]
                     for p in sc["perturbations"] if p.get("field") in ("items", "extra_rows")}
    wrong = sc["scenario"] == "wrong_act"

    def bad_type(is_bad, key):
        if not is_bad:
            return None
        return "wrong_act" if wrong else types_by_field.get(key) or types_by_code.get(key) or "other"

    units = []
    for f in HEADER:
        if exp.get(f) in (None, "") or truth.get(f) in (None, ""):
            continue
        is_bad = not same(f, exp[f], truth[f])
        units.append({"kind": "header", "field": f, "expected": exp[f], "truth": truth[f], "type": bad_type(is_bad, f)})
    truth_rows, _ = match_rows(exp["items"], truth["items"])
    matched_truth = set()
    for i, row in enumerate(exp["items"]):
        t = truth_rows.get(i)
        if t is None or (row_key(row) and row_key(row) != row_key(t) and digits(row.get("code")) != digits(t.get("code"))):
            # строки нет на бланке (сопоставление по наименованию с другой строкой бланка не считаем)
            units.append({"kind": "row_absent", "field": "row_absent", "row": i, "expected": row, "truth": None,
                          "type": bad_type(True, row_key(row))})
            continue
        matched_truth.add(id(t))
        for c in CELLS:
            if row.get(c) in (None, "") or t.get(c) in (None, ""):
                continue
            is_bad = not same(c, row[c], t[c])
            units.append({"kind": "cell", "field": c, "row": i, "expected": row[c], "truth": t[c],
                          "type": bad_type(is_bad, row_key(row))})
    for t in truth["items"]:
        if id(t) not in matched_truth:
            units.append({"kind": "row_extra", "field": "row_extra", "expected": None, "truth": t,
                          "type": bad_type(True, row_key(t))})
    return units


def judge(unit: dict, reading: dict, use_status: bool) -> tuple[str, object]:
    """Вердикт варианта по единице и то, что он прочитал."""
    kind = unit["kind"]
    if kind == "header":
        status, observed = reading["header"].get(unit["field"], (None, None))
        return (status if use_status else verdict(unit["field"], unit["expected"], observed)), observed
    if kind in ("cell", "row_absent"):
        row = reading["rows"].get(unit["row"])
        if kind == "cell":
            if row is None:
                return "unreadable", None
            status, observed = row[unit["field"]]
            return (status if use_status else verdict(unit["field"], unit["expected"], observed)), observed
        if row is None:
            return "mismatch", None
        verdicts = [(s if use_status else verdict(c, unit["expected"].get(c), o))
                    for c, (s, o) in row.items() if unit["expected"].get(c) not in (None, "")]
        observed = {c: o for c, (s, o) in row.items()}
        return ("match" if verdicts and all(v == "match" for v in verdicts) else "mismatch"), observed
    found = any(mentions(e, unit["truth"]) for e in reading["extras"])  # row_extra
    return ("mismatch" if found else "match"), None


def strict_verdict(unit: dict, observed) -> str:
    if observed in (None, "", []):
        return "unreadable"
    return "match" if same(unit["field"], unit["expected"], observed) else "mismatch"


def blind_contradicts(unit: dict, blind) -> bool:
    """Предохранитель: чтение без подсказки противоречит заявке в поле, где оно надёжно."""
    if unit["kind"] not in ("header", "cell") or blind in (None, ""):
        return False
    field, expected = unit["field"], unit["expected"]
    if field in ("quantity", "price", "total"):
        return num(blind) is not None and num(blind) != num(expected)
    if field == "address":
        return digits(blind) != digits(expected)
    if field in ("client", "executor_name"):
        return difflib.SequenceMatcher(None, norm(blind), norm(expected)).ratio() < GUARD_NAME_SIMILARITY
    return False


def phantom_extras(reading: dict, sc: dict, truth: dict) -> int:
    """Лишние строки, о которых сообщила система, но которых нет ни на бланке сверх заявки, ни среди строк skip."""
    exp_found, _ = match_rows(sc["expected"]["items"], truth["items"])
    really_extra = [t for t in truth["items"] if all(t is not r for r in exp_found.values())] + sc.get("excluded_rows", [])
    return sum(1 for e in reading["extras"] if not any(mentions(e, t) for t in really_extra))


# --- метрики -------------------------------------------------------------------------------------------------

def wilson(k: int, n: int) -> tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    z, p = 1.96, k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def pct(k: int, n: int, ci: bool = False) -> str:
    if not n:
        return "—"
    s = f"{k}/{n} ({100 * k / n:.0f}%)"
    if ci:
        lo, hi = wilson(k, n)
        s += f" [{100 * lo:.0f}–{100 * hi:.0f}]"
    return s


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path and path.exists() else []


def main() -> int:
    parser = argparse.ArgumentParser(description="Оценка сверки с подсказками")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "stage1_demo/eval/verify_scenarios_full.jsonl")
    parser.add_argument("--a", type=Path, default=ROOT / "stage1_demo/results/finetuned_mlx8_full_pp.jsonl")
    parser.add_argument("--v1", type=Path, default=ROOT / "stage1_demo/results/verify_full_v1.jsonl")
    parser.add_argument("--v2", type=Path, default=ROOT / "stage1_demo/results/verify_full_v2.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "stage1_demo/results/verify_full_compare",
                        help="префикс файлов отчёта (.md и .json)")
    args = parser.parse_args()

    scenarios = load_jsonl(args.scenarios)
    truth_by_image = {s["image"]: s["expected"] for s in scenarios if s["scenario"] == "clean"}
    a_runs = {r["image"]: r for r in load_jsonl(args.a) if "data" in r}
    v1_runs = {(r["image"], r["scenario"]): r for r in load_jsonl(args.v1) if "data" in r}
    v2_runs = {(r["image"], r["scenario"]): r for r in load_jsonl(args.v2) if "data" in r}
    errors = {"v1": sum("error" in r for r in load_jsonl(args.v1)), "v2": sum("error" in r for r in load_jsonl(args.v2))}

    records = []   # по единице: вердикт каждого варианта
    act_rows = []  # по сценарию: лишние строки-фантомы
    for sc in scenarios:
        image, name = sc["image"], sc["scenario"]
        truth = truth_by_image[image]
        exp = sc["expected"]
        readings = {}
        if image in a_runs:
            readings["A"] = (reading_a(a_runs[image]["data"], exp), False)
        if (image, name) in v1_runs:
            r1 = reading_v1(v1_runs[(image, name)]["data"], exp)
            readings["B"] = (r1, True)
            readings["B-read"] = (r1, False)
        if (image, name) in v2_runs:
            readings["V2"] = (reading_v2(v2_runs[(image, name)]["data"], exp), False)
        phantoms = {v: phantom_extras(rd, sc, truth) for v, (rd, _) in readings.items() if v in ("A", "B", "V2")}
        act_rows.append({"image": image, "scenario": name, "phantoms": phantoms})
        for unit in units_for(sc, truth):
            rec = {"image": image, "scenario": name, "split": sc.get("split"), "clean_set": sc.get("clean_set"),
                   "kind": unit["kind"], "field": unit["field"], "type": unit["type"], "bad": unit["type"] is not None,
                   "expected": unit["expected"], "truth": unit["truth"]}
            for v, (rd, use_status) in readings.items():
                rec[v], rec[v + ":obs"] = judge(unit, rd, use_status)
            blind = unit["kind"] == "header" and unit["field"] in BLIND
            if "B-read" in rec and "A" in rec:
                rec["H"] = rec["A"] if blind else rec["B-read"]
            if "V2" in rec and "A" in rec:
                rec["V2+A"] = rec["A"] if blind else rec["V2"]
            if "V2" in rec:
                rec["V2-strict"] = strict_verdict(unit, rec["V2:obs"]) if unit["kind"] in ("header", "cell") else rec["V2"]
                rec["V2-strict:obs"] = rec["V2:obs"]
            for guarded, src in (("V2-guard", "V2-strict"), ("B-guard", "B-read")):
                if src in rec and "A" in rec:
                    base = rec[src]
                    if src == "B-read" and unit["kind"] in ("header", "cell"):
                        base = strict_verdict(unit, rec["B-read:obs"])
                    rec[guarded] = "mismatch" if base == "match" and blind_contradicts(unit, rec["A:obs"]) else base
                    rec[guarded + ":obs"] = rec[src + ":obs"]
            records.append(rec)

    common = {(s["image"], s["scenario"]) for s in scenarios if s["scenario"] in ("clean", "perturbed_1", "wrong_act", "perturbed")}
    present = [v for v in VARIANTS if any(v in r for r in records)]
    # варианты сравниваем на общих сценариях: V2 гонялся только на clean, perturbed_1 и wrong_act
    if any("V2" in r for r in records):
        common = {(r["image"], r["scenario"]) for r in records if "V2" in r}

    def stats(rows, v):
        have = [r for r in rows if v in r]
        good = [r for r in have if not r["bad"]]
        bad = [r for r in have if r["bad"]]
        return {
            "good": len(good), "fa_mismatch": sum(r[v] == "mismatch" for r in good),
            "fa_unreadable": sum(r[v] == "unreadable" for r in good),
            "bad": len(bad), "flagged": sum(r[v] != "match" for r in bad),
            "flag_mismatch": sum(r[v] == "mismatch" for r in bad), "missed": sum(r[v] == "match" for r in bad),
        }

    def acts(rows, v):
        by = collections.defaultdict(list)
        for r in rows:
            if v in r:
                by[(r["image"], r["scenario"])].append(r)
        clean = [u for (img, s), u in by.items() if s == "clean"]
        pert = [u for (img, s), u in by.items() if s.startswith("perturbed")]
        wrong = [u for (img, s), u in by.items() if s == "wrong_act"]
        return {
            "clean": len(clean), "clean_pass": sum(all(r[v] == "match" for r in u) for u in clean),
            "pert": len(pert), "pert_all": sum(all(r[v] != "match" for r in u if r["bad"]) for u in pert),
            "wrong": len(wrong), "wrong_flagged": sum(any(r[v] != "match" for r in u) for u in wrong),
            "wrong_units": sum(sum(r["bad"] for r in u) for u in wrong),
            "wrong_units_flagged": sum(sum(r["bad"] and r[v] != "match" for r in u) for u in wrong),
        }

    in_common = [r for r in records if (r["image"], r["scenario"]) in common]
    clean_rows = [r for r in in_common if r["scenario"] == "clean"]
    pert_rows = [r for r in in_common if r["scenario"].startswith("perturbed")]
    report = {"variants": present, "errors": errors, "summary": {}, "acts": {}}
    L = ["# Сверка с подсказками: полная проверка", "",
         f"Сценарии: `{args.scenarios.name}` — {len({s['image'] for s in scenarios})} актов, "
         f"{sum(len(s['perturbations']) for s in scenarios if s['scenario'].startswith('perturbed'))} внесённых ошибок. "
         f"Ошибок прогона: v1 — {errors['v1']}, v2 — {errors['v2']}.", "",
         "«Отмечено» — вердикт не «совпадает» (расхождение или «не прочитано»: оба уходят на проверку). "
         "В квадратных скобках — 95% доверительный интервал (Уилсон).", ""]

    L += ["## Главное: верные данные заявки и внесённые ошибки (общие сценарии всех вариантов)", "",
          "| Вариант | Ложные тревоги на чистых актах | Внесённые ошибки отмечены | Пропущены молча | Чистые акты без замечаний | Испорченные акты: отмечены все ошибки | Чужой акт отмечен |",
          "|---|---|---|---|---|---|---|"]
    for v in present:
        s_clean, s_pert, a = stats(clean_rows, v), stats(pert_rows, v), acts(in_common, v)
        fa = s_clean["fa_mismatch"] + s_clean["fa_unreadable"]
        report["summary"][v] = {"clean": s_clean, "perturbed": s_pert}
        report["acts"][v] = a
        L.append(f"| {v} | {pct(fa, s_clean['good'], True)} | {pct(s_pert['flagged'], s_pert['bad'], True)} | "
                 f"{pct(s_pert['missed'], s_pert['bad'], True)} | {pct(a['clean_pass'], a['clean'], True)} | "
                 f"{pct(a['pert_all'], a['pert'])} | {pct(a['wrong_flagged'], a['wrong'])} |")

    # все внесённые ошибки (оба набора) — для вариантов, где они есть
    all_pert = [r for r in records if r["scenario"].startswith("perturbed")]
    L += ["", "## Обнаружение по типам ошибок, все испорченные сценарии (отмечено / внесено)", "",
          "| Тип | " + " | ".join(v for v in present) + " |", "|---|" + "---|" * len(present)]
    report["by_type"] = {}
    for t, label in TYPE_RU.items():
        if t == "wrong_act":
            continue
        cells = []
        for v in present:
            rows = [r for r in all_pert if r["type"] == t and v in r]
            k = sum(r[v] != "match" for r in rows)
            cells.append(pct(k, len(rows)))
            report["by_type"].setdefault(t, {})[v] = [k, len(rows)]
        if any(c != "—" for c in cells):
            L.append(f"| {label}{' (тонкая)' if t in SUBTLE else ''} | " + " | ".join(cells) + " |")
    for group, label in (("gross", "Итого грубые"), ("subtle", "Итого тонкие")):
        cells = []
        for v in present:
            rows = [r for r in all_pert if r["bad"] and v in r and ((r["type"] in SUBTLE) == (group == "subtle"))]
            cells.append(pct(sum(r[v] != "match" for r in rows), len(rows), True))
        L.append(f"| **{label}** | " + " | ".join(cells) + " |")

    L += ["", "## Ложные тревоги по полям, чистые акты (отмечено / верных ячеек)", "",
          "| Поле | " + " | ".join(present) + " |", "|---|" + "---|" * len(present)]
    for f, label in FIELD_RU.items():
        rows = [r for r in clean_rows if r["field"] == f]
        if rows:
            L.append(f"| {label} | " + " | ".join(pct(sum(r[v] != "match" for r in rows if v in r), sum(v in r for r in rows)) for v in present) + " |")

    # копирование подсказки: в испорченной ячейке прочитано ровно присланное неверное значение
    L += ["", "## Поддакивание: прочитано присланное неверное значение (испорченные ячейки шапки и таблицы)", "",
          "| Вариант | Скопировано | Из них молча принято |", "|---|---|---|"]
    report["copied"] = {}
    for v in ("B-read", "V2"):
        rows = [r for r in all_pert + [r for r in records if r["scenario"] == "wrong_act"]
                if v in r and r["bad"] and r["kind"] in ("header", "cell")]
        copied = [r for r in rows if r[v + ":obs"] not in (None, "") and same(r["field"], r["expected"], r[v + ":obs"])]
        report["copied"][v] = [len(copied), len(rows)]
        L.append(f"| {v} | {pct(len(copied), len(rows), True)} | {sum(r[v] == 'match' for r in copied)} |")

    L += ["", "## Срезы (общие сценарии): ложные тревоги на чистых / внесённые ошибки отмечены", "",
          "| Срез | " + " | ".join(present) + " |", "|---|" + "---|" * len(present)]
    for label, cond in (("Валидация (не видела в обучении)", lambda r: r["split"] == "валидация"),
                        ("Обучение", lambda r: r["split"] == "обучение"),
                        ("Чистые эталоны (14)", lambda r: r["clean_set"]),
                        ("Эталоны с замечаниями (21)", lambda r: not r["clean_set"])):
        cells = []
        for v in present:
            c, p = stats([r for r in clean_rows if cond(r)], v), stats([r for r in pert_rows if cond(r)], v)
            cells.append(f"{pct(c['fa_mismatch'] + c['fa_unreadable'], c['good'])} / {pct(p['flagged'], p['bad'])}")
        L.append(f"| {label} | " + " | ".join(cells) + " |")

    L += ["", "## Лишние строки, которых на бланке нет (фантомы)", "",
          "| Вариант | Сценариев с фантомами | Всего фантомов |", "|---|---|---|"]
    for v in ("A", "B", "V2"):
        rows = [a for a in act_rows if v in a["phantoms"] and (a["image"], a["scenario"]) in common]
        L.append(f"| {v} | {pct(sum(a['phantoms'][v] > 0 for a in rows), len(rows))} | {sum(a['phantoms'][v] for a in rows)} |")

    secs = {}
    for label, path in (("A", args.a), ("v1", args.v1), ("v2", args.v2)):
        vals = [r["sec"] for r in load_jsonl(path) if "sec" in r]
        secs[label] = round(sum(vals) / len(vals), 1) if vals else None
    report["sec"] = secs
    L += ["", f"Время: A — {secs['A']} с на акт (4 вызова модели), v1 — {secs['v1']} с, v2 — {secs['v2']} с на сценарий (1 вызов).", ""]

    # примеры для разбора
    def example(r, v):
        exp = r["expected"] if not isinstance(r["expected"], dict) else f"{r['expected'].get('code')} {r['expected'].get('name')}"
        tr = r["truth"] if not isinstance(r["truth"], dict) else f"{r['truth'].get('code')} {r['truth'].get('name')}"
        obs = r.get(v + ":obs")
        return f"| {r['image']} | {r['scenario']} | {FIELD_RU[r['field']]} | {TYPE_RU.get(r['type'], '')} | {exp} | {tr} | {obs} |"

    for v in [x for x in ("V2-strict", "V2-guard") if x in present]:
        missed = [r for r in all_pert if r["bad"] and r.get(v) == "match"]
        fas = [r for r in clean_rows if r.get(v) not in (None, "match")]
        L += ["", f"## Примеры, {v}: внесённая ошибка пропущена ({len(missed)})", "",
              "| Акт | Сценарий | Поле | Тип ошибки | В заявке | На бланке (эталон) | Прочитано |", "|---|---|---|---|---|---|---|"]
        L += [example(r, v) for r in missed]
        L += ["", f"## Примеры, {v}: ложная тревога на чистом акте ({len(fas)})", "",
              "| Акт | Сценарий | Поле | Тип ошибки | В заявке | На бланке (эталон) | Прочитано |", "|---|---|---|---|---|---|---|"]
        L += [example(r, v) for r in fas]

    md = Path(str(args.out) + ".md")
    md.write_text("\n".join(L) + "\n", encoding="utf-8")
    report["records"] = records
    Path(str(args.out) + ".json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    first_example = next((i for i, line in enumerate(L) if line.startswith("## Примеры")), len(L))
    print("\n".join(L[:first_example]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
