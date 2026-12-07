"""Проверка верности переноса V2-guard в сервис: сохранённые ответы исследования (чтение со справочником по
промпту v2 и чтение без справочника) прогоняются через docker/api/services/verification_service.verify.
Метрики считаются теми же единицами оценки, что в stage1_verify_score.py, и должны повторить строку V2-guard
из docs/hint_verification.md: ложные тревоги ~5%, ошибки заявки отмечены ~95%, акты с верной заявкой
без замечаний ~46%, чужая заявка отмечена во всех актах.

    python3 scripts/verify_replay.py
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "docker" / "api"))

from stage1_verify_score import load_jsonl, mentions, pct, units_for  # noqa: E402
from services.verification_service import FULL_CONFIG, normalize_reference, verify  # noqa: E402

SCENARIOS = ("clean", "perturbed_1", "wrong_act")  # на них гонялись все варианты в исследовании


def flagged(unit: dict, issues: list[dict]) -> bool:
    """Отметила ли сверка единицу оценки."""
    kind = unit["kind"]
    if kind == "header":
        return any(i["field"] == unit["field"] for i in issues)
    if kind == "cell":
        row = f"items[{unit['row']}]"
        return any(i["field"] in (row, f"{row}.{unit['field']}") for i in issues)
    if kind == "row_absent":
        row = f"items[{unit['row']}]"
        return any(i["field"] == row or i["field"].startswith(row + ".") for i in issues)
    return any(i["reason"] == "extra_row" and mentions(i["recognized_value"], unit["truth"]) for i in issues)  # row_extra


def main() -> int:
    parser = argparse.ArgumentParser(description="Прогон сохранённых ответов исследования через verify()")
    parser.add_argument("--scenarios", type=Path, default=ROOT / "stage1_demo/eval/verify_scenarios_full.jsonl")
    parser.add_argument("--a", type=Path, default=ROOT / "stage1_demo/results/finetuned_mlx8_full_pp.jsonl")
    parser.add_argument("--v2", type=Path, default=ROOT / "stage1_demo/results/verify_full_v2.jsonl")
    parser.add_argument("--no-blind", action="store_true", help="без предохранителя (строка V2-strict)")
    args = parser.parse_args()

    scenarios = load_jsonl(args.scenarios)
    truth_by_image = {s["image"]: s["expected"] for s in scenarios if s["scenario"] == "clean"}
    blind_runs = {r["image"]: r["data"] for r in load_jsonl(args.a) if "data" in r}
    hinted_runs = {(r["image"], r["scenario"]): r["data"] for r in load_jsonl(args.v2) if "data" in r}

    good = bad = good_flagged = bad_flagged = 0
    clean_acts = clean_quiet = wrong_acts = wrong_flagged = 0
    by_type: dict[str, list[int]] = {}
    by_field: dict[str, list[int]] = {}  # поле: [верных ячеек, ложных тревог, внесённых ошибок, найдено]
    reasons: Counter = Counter()
    for sc in scenarios:
        key = (sc["image"], sc["scenario"])
        if sc["scenario"] not in SCENARIOS or key not in hinted_runs:
            continue
        reference = normalize_reference(sc["expected"])
        assert len(reference["items"]) == len(sc["expected"]["items"]), key  # индексы строк сохранились
        blind = None if args.no_blind else blind_runs.get(sc["image"])
        issues = verify(reference, hinted_runs[key], blind, config=FULL_CONFIG)
        reasons.update(i["reason"] for i in issues)
        any_flag = False
        for unit in units_for(sc, truth_by_image[sc["image"]]):
            hit = flagged(unit, issues)
            any_flag |= hit
            if sc["scenario"] == "wrong_act":  # отдельная строка: отмечена ли чужая заявка
                continue
            row = by_field.setdefault(unit["field"], [0, 0, 0, 0])
            row[0 if unit["type"] is None else 2] += 1
            row[1 if unit["type"] is None else 3] += hit
            if unit["type"] is None:
                good += 1
                good_flagged += hit
            else:
                bad += 1
                bad_flagged += hit
                total, found = by_type.setdefault(unit["type"], [0, 0])
                by_type[unit["type"]] = [total + 1, found + hit]
        if sc["scenario"] == "clean":
            clean_acts += 1
            clean_quiet += not issues
        if sc["scenario"] == "wrong_act":
            wrong_acts += 1
            wrong_flagged += any_flag

    print(f"Ложные тревоги (верные ячейки):          {pct(good_flagged, good, ci=True)}   ожидается ~5% (22% у варианта A)")
    print(f"Ошибки заявки отмечены:                  {pct(bad_flagged, bad, ci=True)}   ожидается ~95%")
    print(f"Акты с верной заявкой без замечаний:     {pct(clean_quiet, clean_acts)}   ожидается ~46% (16 из 35)")
    print(f"Чужая заявка отмечена:                   {pct(wrong_flagged, wrong_acts)}   ожидается все")
    print("\nПо типам ошибок (отмечено / внесено):")
    for name, (total, found) in sorted(by_type.items()):
        print(f"  {name:14s} {found}/{total}")
    print("\nПо полям (ложные тревоги на верных ячейках / ошибки найдены):")
    for name, (n_good, n_false, n_bad, n_found) in sorted(by_field.items()):
        print(f"  {name:14s} ложных {n_false}/{n_good}   найдено {n_found}/{n_bad}")
    print("\nЗамечаний по кодам:", dict(reasons))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
