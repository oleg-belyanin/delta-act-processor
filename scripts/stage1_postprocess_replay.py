"""Эффект постобработки без нового прогона модели: сохранённые ответы прогона пропускаются через
services/postprocess.py и сравниваются с эталоном до и после.

    python3 scripts/stage1_postprocess_replay.py --run stage1_demo/results/finetuned_mlx8.jsonl

Наборы — stage1_demo/eval/eval_full.jsonl (35 актов) и eval_clean.jsonl (чистый). Кроме полей
считается сверка номера со Стройбатом: номер из эталона подставляется как присланный Стройбатом, и
считаются ложные «номер не совпадает» прежним правилом (буквы и цифры) и новым (цифры).
Модель и БД не нужны.
"""
import argparse
import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docker" / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from services.postprocess import number_core, postprocess  # noqa: E402
from services.validation_service import same_act_number, table_checks  # noqa: E402
from stage1_compare import ACT_LEVEL, NAMES, ORDER, evaluate, load_run  # noqa: E402

SETS = {"35 актов": ROOT / "stage1_demo" / "eval" / "eval_full.jsonl", "чистый": ROOT / "stage1_demo" / "eval" / "eval_clean.jsonl"}


def _old_norm(value) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", str(value).lower().replace("ё", "е"))


def _labels(path: Path) -> dict:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["image"]: {"target": r["target"], "final": True, "skip": set(r.get("skip") or [])} for r in rows}


def _replay(preds: dict) -> dict:
    out = {}
    for image, data in preds.items():
        out[image] = None if data is None else postprocess(copy.deepcopy(data), data.get("act_type") or "service_delta")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Постобработка поверх сохранённого прогона")
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args()

    before = load_run(str(args.run))
    after = _replay(before)
    print(f"# Постобработка поверх {args.run.name}\n")
    for set_name, path in SETS.items():
        labels = _labels(path)
        images = set(labels) & set(before)
        res = evaluate({"до": before, "после": after}, labels=labels, slices={"s": images})["slices"]["s"]["runs"]
        tot = {k: (sum(a["ok"] for a in res[k]["per_act"].values()), sum(a["total"] for a in res[k]["per_act"].values())) for k in res}
        print(f"## {set_name}: {len(images)} актов\n")
        print(f"Всего полей верно: до {tot['до'][0]}/{tot['до'][1]}, после {tot['после'][0]}/{tot['после'][1]}\n")
        print("| Поле | до | после |\n|---|---|---|")
        for f in ORDER:
            b, a = res["до"]["fields"].get(f), res["после"]["fields"].get(f)
            if b and a and b != a:
                print(f"| {NAMES[f]} | {b[0]}/{b[1]} | {a[0]}/{a[1]} |")
        worse = [i for i in sorted(images) if res["после"]["per_act"][i]["ok"] < res["до"]["per_act"][i]["ok"]]
        better = [i for i in sorted(images) if res["после"]["per_act"][i]["ok"] > res["до"]["per_act"][i]["ok"]]
        print(f"\nАкты лучше: {better or '—'}; хуже: {worse or '—'}\n")

        # чтение цифр номера — показатель модели, на него постобработка влиять не должна
        for field in ("act_number", "object_number"):
            ok = sum(number_core(labels[i]["target"].get(field)) == number_core((before[i] or {}).get(field)) for i in images)
            print(f"{NAMES[field]}: цифры прочитаны верно в {ok}/{len(images)}")
        # сверка со Стройбатом: эталонный номер в роли присланного
        false_old = sum(bool((before[i] or {}).get("act_number")) and _old_norm(labels[i]["target"]["act_number"]) != _old_norm(before[i]["act_number"])
                        and number_core(labels[i]["target"]["act_number"]) == number_core(before[i]["act_number"]) for i in images)
        false_new = sum(bool((after[i] or {}).get("act_number")) and not same_act_number(labels[i]["target"]["act_number"], after[i]["act_number"])
                        and number_core(labels[i]["target"]["act_number"]) == number_core(after[i]["act_number"]) for i in images)
        print(f"Ложный отказ «номер не совпадает со Стройбатом» при верных цифрах: было {false_old}, стало {false_new}")
        flagged = [i for i in sorted(images) if after[i] and table_checks(after[i])["total_check"] == "mismatch"]
        print(f"Новое замечание «сумма строк ≠ Итого»: {flagged or '—'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
