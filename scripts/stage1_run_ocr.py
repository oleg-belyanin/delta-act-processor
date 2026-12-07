"""Прогон распознавания по актам с эталонами тем же recognize(), что и /process-act.

Запускается внутри контейнера api (там есть зависимости и настроенная нейросеть):

    docker compose exec -T api python /app/scripts/stage1_run_ocr.py --run finetuned_pipeline --set final

Один проход без региональных (для сравнения условий):

    ... exec -T -e OCR_REGION_PASSES=false api python /app/scripts/stage1_run_ocr.py --run finetuned_single

Чистый EVAL-набор (акты без замечаний проверяющего, см. stage1_eval_review.py):

    ... exec -T api python /app/scripts/stage1_run_ocr.py --run finetuned_mlx8_clean --set clean

Результат — JSONL в /app/results (на хосте stage1_demo/results). Повторный запуск с тем же --run
пропускает акты, распознанные без ошибок. В БД ничего не пишется.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docker" / "api"))

from services import ocr_service  # noqa: E402
from services.ocr_service import _endpoint_config, _region_passes_enabled, recognize  # noqa: E402


def _first_existing(*paths: str) -> Path:
    for p in paths:
        if Path(p).exists():
            return Path(p)
    raise SystemExit(f"Не найден ни один из путей: {paths}")


def _labeled_images(labels_dir: Path, images_dir: Path, val_file: Path | None, subset: str,
                    clean_file: Path | None = None) -> list[str]:
    """Финальные проверенные человеком разметки, для которых есть фото."""
    if subset == "clean":
        if not clean_file:
            raise SystemExit("Нет eval_clean.jsonl — сначала scripts/stage1_eval_review.py")
        names = [json.loads(l)["image"] for l in clean_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        missing = [n for n in names if not (images_dir / n).exists()]
        if missing:
            raise SystemExit(f"Нет фото: {missing}")
        return names
    val = set()
    if val_file and val_file.exists():
        for line in val_file.read_text(encoding="utf-8").splitlines():
            if line.strip():
                image = json.loads(line)["image"]
                val.add(Path(image[0] if isinstance(image, list) else image).name)
    names = []
    for path in sorted(labels_dir.glob("[0-9]*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        meta = data.get("meta", {})
        if meta.get("status") != "final" or not meta.get("verified_by_human"):
            continue
        name = Path(data["image"]).name
        if not (images_dir / name).exists():
            continue
        if subset == "val" and name not in val:
            continue
        names.append(name)
    return names


def _done(out_path: Path) -> set[str]:
    if not out_path.exists():
        return set()
    done = set()
    for line in out_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if "error" not in row:
                done.add(row["image"])
    return done


async def main() -> int:
    parser = argparse.ArgumentParser(description="Прогон OCR по размеченным актам")
    parser.add_argument("--run", required=True, help="имя прогона (файл results/<run>.jsonl)")
    parser.add_argument("--set", choices=["final", "val", "clean"], default="final",
                        help="final — 35 финальных, val — 7 валидационных, clean — чистый EVAL-набор (stage1_demo/eval/eval_clean.jsonl)")
    parser.add_argument("--limit", type=int, default=0, help="только первые N актов (проверка на 1 акте: --limit 1)")
    args = parser.parse_args()

    labels_dir = _first_existing("/app/labels", "stage1_demo/labels")
    images_dir = _first_existing("/app/acts_train", "stage1_demo/acts_train")
    results_dir = _first_existing("/app/results", "stage1_demo/results")
    val_file = next((Path(p) for p in ("/app/dataset/val.jsonl", "stage1_demo/dataset/val.jsonl") if Path(p).exists()), None)

    clean_file = next((Path(p) for p in ("/app/eval/eval_clean.jsonl", "stage1_demo/eval/eval_clean.jsonl") if Path(p).exists()), None)
    names = _labeled_images(labels_dir, images_dir, val_file, args.set, clean_file)
    if args.limit:
        names = names[: args.limit]
    out_path = results_dir / f"{args.run}.jsonl"
    done = _done(out_path)
    todo = [n for n in names if n not in done]
    url, model = _endpoint_config()
    region = _region_passes_enabled()
    print(f"run={args.run} model={model} url={url} region_passes={region} актов: {len(names)}, осталось: {len(todo)}", file=sys.stderr)

    # успешные строки сохраняем, ошибочные будут перезаписаны повтором
    kept = [l for l in out_path.read_text(encoding="utf-8").splitlines() if l.strip() and json.loads(l)["image"] in done] if out_path.exists() else []
    with out_path.open("w", encoding="utf-8") as f:
        for line in kept:
            f.write(line + "\n")
        for i, name in enumerate(todo, 1):
            started = time.time()
            before = json.loads(json.dumps(ocr_service.CALL_STATS))
            try:
                data, confidence = await recognize(str(images_dir / name))
                row = {"image": name, "data": data, "confidence": confidence}
            except Exception as exc:  # ошибка одного акта не должна ронять весь прогон
                row = {"image": name, "error": repr(exc)}
            after = ocr_service.CALL_STATS
            row.update({"model": model, "region_passes": region, "sec": round(time.time() - started, 1),
                        "usage": {"calls": after["calls"] - before["calls"],
                                  "prompt_tokens": after["prompt_tokens"] - before["prompt_tokens"],
                                  "completion_tokens": after["completion_tokens"] - before["completion_tokens"]}})
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            status = "ERR " + row["error"][:100] if "error" in row else "ok"
            print(f"[{i}/{len(todo)}] {name} {row['sec']}s {status}", file=sys.stderr, flush=True)
    total = ocr_service.CALL_STATS
    print(f"итого за запуск: вызовов {total['calls']}, токенов {total['prompt_tokens']}+{total['completion_tokens']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
