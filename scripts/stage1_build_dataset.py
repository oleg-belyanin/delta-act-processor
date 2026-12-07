"""Сборка train/val из финализированной разметки — тем же кодом, что и кнопка «Подготовить датасет» в интерфейсе
(docker/api/services/dataset_service.py): метки обеих сторон листа (лицевая из labels, оборот из labels_back),
разбиение по листу: обе стороны одного заказ-наряда уходят в одну часть train/val.

    python scripts/stage1_build_dataset.py [--stage-dir stage1_demo] [--output-dir stage1_demo/dataset]

Правки операторов из БД сюда не попадают — они добавляются только при сборке через интерфейс.
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stage-dir", default=str(ROOT / "stage1_demo"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--train-ratio", type=float, default=0.8)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    stage = Path(args.stage_dir).resolve()
    os.environ.setdefault("LABELS_DIR", str(stage / "labels"))
    os.environ.setdefault("LABELS_BACK_DIR", str(stage / "labels_back"))
    os.environ.setdefault("ACTS_TRAIN_DIR", str(stage / "acts_train"))
    os.environ.setdefault("ACTS_BACK_DIR", str(stage / "acts_form15_back"))
    os.environ.setdefault("DATASET_DIR", str(Path(args.output_dir).resolve() if args.output_dir else stage / "dataset"))
    os.environ.setdefault("FINETUNE_TRAIN_RATIO", str(args.train_ratio))
    os.environ.setdefault("FINETUNE_DATASET_SEED", str(args.seed))
    sys.path.insert(0, str(ROOT / "docker" / "api"))
    from services import dataset_service, form_schema

    os.environ.setdefault("OCR_PROMPT_FILE", str(stage / "prompts" / form_schema.PROMPT_NAME))
    dataset_service.PROMPT_FILE = Path(os.environ["OCR_PROMPT_FILE"])
    os.environ.setdefault("OCR_BACK_PROMPT_FILE", str(stage / "prompts" / form_schema.BACK_PROMPT_NAME))
    dataset_service.BACK_PROMPT_FILE = Path(os.environ["OCR_BACK_PROMPT_FILE"])
    result = dataset_service.build_dataset()
    print(result["message"])
    if result.get("summary"):
        summary = result["summary"]
        print(f"Лицевых сторон: {summary['front']}, оборотов: {summary['back']}")
    return 0 if result["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
