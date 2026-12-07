import json
import logging
import os
import random
import re
from pathlib import Path

from services import form_schema
from services.prompt_template import render_prompt
from utils.parsing import as_bool

logger = logging.getLogger("act_processor.dataset")

LABELS_DIR = Path(os.getenv("LABELS_DIR", "/app/labels"))
ACTS_TRAIN_DIR = Path(os.getenv("ACTS_TRAIN_DIR", "/app/acts_train"))
# оборот листа («Акт о приеме»): своя разметка, свои фото, свой промпт; датасет и модель общие
LABELS_BACK_DIR = Path(os.getenv("LABELS_BACK_DIR", "/app/labels_back"))
ACTS_BACK_DIR = Path(os.getenv("ACTS_BACK_DIR", "/app/acts_form15_back"))
DATASET_DIR = Path(os.getenv("DATASET_DIR", "/app/dataset"))
STATIC_ACTS_DIR = Path(os.getenv("STATIC_ACTS_DIR", "/app/static/acts"))
PROMPT_FILE = Path(os.getenv("OCR_PROMPT_FILE", f"/app/prompts/{form_schema.PROMPT_NAME}"))
MIN_EXAMPLES = int(os.getenv("FINETUNE_MIN_EXAMPLES", "10"))
TRAIN_RATIO = float(os.getenv("FINETUNE_TRAIN_RATIO", "0.8"))
DATASET_SEED = int(os.getenv("FINETUNE_DATASET_SEED", "42"))

FALLBACK_PROMPT = (
    f'Ты OCR/VLM-модуль для распознавания бумажного бланка "{form_schema.FORM_LABEL}".\n\n'
    "Извлеки данные из изображения и верни только JSON по согласованной схеме. "
    "Не выдумывай значения. Если поле не видно или не читается, верни null."
)

DATASET_TAGS = {
    "role_tag": "role",
    "content_tag": "content",
    "user_tag": "user",
    "assistant_tag": "assistant",
    "system_tag": "system",
}


BACK_PROMPT_FILE = Path(os.getenv("OCR_BACK_PROMPT_FILE", f"/app/prompts/{form_schema.BACK_PROMPT_NAME}"))


def side_of(data: dict) -> str:
    """Сторона листа по схеме разметки: «front» — заказ-наряд, «back» — акт о приеме."""
    return "back" if (data.get("target") or {}).get("schema_version") == form_schema.BACK_SCHEMA_VERSION else "front"


def prompt(side: str = "front") -> str:
    path = BACK_PROMPT_FILE if side == "back" else PROMPT_FILE
    if path.exists():
        return render_prompt(path.read_text(encoding="utf-8").strip(), path.parent)
    return FALLBACK_PROMPT


def finalized_labels() -> list[tuple[Path, dict]]:
    """Готовая разметка обеих сторон листа: лицевая из LABELS_DIR, оборот из LABELS_BACK_DIR."""
    result = []
    for directory, schema in ((LABELS_DIR, form_schema.SCHEMA_VERSION), (LABELS_BACK_DIR, form_schema.BACK_SCHEMA_VERSION)):
        if not directory.exists():
            continue
        for path in sorted(directory.glob("*.json")):
            if path.name.startswith("template_"):
                continue
            try:
                with path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            if (data.get("meta") or {}).get("status") != "final":
                continue
            if (data.get("target") or {}).get("schema_version") != schema:
                continue  # разметка другой формы (архив Формы-13) или другой стороны в датасет не попадает
            result.append((path, data))
    return result


TARGET_FIELDS = form_schema.TARGET_FIELDS
_BOOL_FIELDS = set(form_schema.BOOL_FIELDS)


def _blank_to_none(value):
    return None if value in ("", [], None) else value


def target_from_correction(recognized: dict, corrections: dict) -> dict:
    """Эталон для обучения = распознанное + правки оператора (в UI оператор правит поверх распознанного)."""
    merged = {**(recognized or {}), **(corrections or {})}
    target = {"schema_version": form_schema.SCHEMA_VERSION, **form_schema.FORM_DEFAULTS}
    for field in TARGET_FIELDS:
        value = _blank_to_none(merged.get(field))
        if field in _BOOL_FIELDS:
            value = as_bool(value)
        target[field] = value
    # оператор подтвердил акт целиком — замечания модели больше не актуальны
    target["field_issues"] = []
    return target


def operator_labels(samples: list[dict]) -> list[tuple[Path, dict]]:
    """Образцы из БД в формате разметки. Акты без фото на диске и с невалидной датой пропускаются."""
    result = []
    for sample in samples:
        filename = Path(sample.get("image_path") or "").name
        if not filename or not (STATIC_ACTS_DIR / filename).exists():
            logger.warning("Правка оператора act_id=%s пропущена: нет фото %s", sample.get("act_id"), filename)
            continue
        target = target_from_correction(sample.get("recognized") or {}, sample.get("corrections") or {})
        if target.get("date") and not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", str(target["date"])):
            logger.warning("Правка оператора act_id=%s пропущена: дата %r не ДД.ММ.ГГГГ", sample.get("act_id"), target["date"])
            continue
        data = {
            # LLaMA-Factory разрешает пути относительно DATASET_DIR (/app/dataset) → /app/static/acts
            "image": f"../static/acts/{filename}",
            "target": target,
            "meta": {"status": "final", "source": "operator", "sample_id": sample.get("id")},
        }
        result.append((Path(f"operator_{sample.get('id')}.json"), data))
    return result


async def load_operator_labels() -> list[tuple[Path, dict]]:
    """Правки оператора из БД. Недоступная БД не должна ломать сборку датасета из файловой разметки."""
    try:
        from database import get_finetuning_samples
        return operator_labels(await get_finetuning_samples())
    except Exception as exc:
        logger.warning("Не удалось прочитать правки оператора из БД: %s", exc)
        return []


def validate_final_label(data: dict) -> list[str]:
    errors = []
    target = data.get("target") or {}
    if target.get("date") and not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", str(target["date"])):
        errors.append("дата должна быть ДД.ММ.ГГГГ")
    filename = Path(data.get("image") or "").name
    if (data.get("meta") or {}).get("source") == "operator":
        photo_dir = STATIC_ACTS_DIR
    else:
        photo_dir = ACTS_BACK_DIR if side_of(data) == "back" else ACTS_TRAIN_DIR
    if not filename or not (photo_dir / filename).exists():
        errors.append("фото не найдено")
    return errors


def _make_record(label: dict, prompt_text: str, back_prompt_text: str | None = None) -> dict:
    image_path = (label.get("image") or "").replace("\\", "/")
    if not image_path:
        raise ValueError("missing image path")
    filename = image_path.split("/")[-1]
    # LLaMA-Factory resolves image paths relative to DATASET_DIR.
    back = side_of(label) == "back"
    if (label.get("meta") or {}).get("source") == "operator":
        image = image_path
    else:
        image = f"../{'acts_form15_back' if back else 'acts_train'}/{filename}"
    if back and back_prompt_text:
        prompt_text = back_prompt_text
    target = label.get("target", {})
    answer = json.dumps(target, ensure_ascii=False, separators=(",", ":"))
    return {
        "image": image,
        "messages": [
            {"role": "user", "content": f"<image>\n{prompt_text}"},
            {"role": "assistant", "content": answer},
        ],
    }


def _dataset_entry(file_name: str) -> dict:
    return {
        "file_name": file_name,
        "formatting": "sharegpt",
        "columns": {"messages": "messages", "images": "image"},
        "tags": DATASET_TAGS,
    }


def _atomic_write_jsonl(path: Path, rows: list[dict]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def group_key(path: Path, data: dict) -> str:
    """Что нельзя разносить по train и val: акты с одним номером заказ-наряда (один человек часто заполняет
    один и тот же заказ несколько раз), иначе модель «узнаёт» номер, а не читает его."""
    target = data.get("target") or {}
    explicit = (data.get("meta") or {}).get("group")
    core = re.sub(r"\D", "", str(target.get("act_number") or target.get("order_number") or ""))
    return str(explicit or core or path.stem)


def split_by_group(labels: list[tuple[Path, dict]], prompt_text: str,
                   back_prompt_text: str | None = None) -> tuple[list[dict], list[dict]]:
    """train/val по группам (см. group_key): группа целиком уходит в одну часть; порядок детерминирован (DATASET_SEED)."""
    groups: dict[str, list[dict]] = {}
    for path, data in labels:
        groups.setdefault(group_key(path, data), []).append(_make_record(data, prompt_text, back_prompt_text))
    keys = sorted(groups)
    random.Random(DATASET_SEED).shuffle(keys)
    total = sum(len(g) for g in groups.values())
    if total <= 2 or len(keys) < 2:
        return [r for k in keys for r in groups[k]], []
    target_val = max(1, total - max(1, int(total * TRAIN_RATIO)))
    val: list[dict] = []
    train: list[dict] = []
    for key in keys:  # группы по очереди идут в val, пока не набралась доля; остальные — в train
        (val if len(val) < target_val else train).extend(groups[key])
    if not train:  # одна огромная группа не должна оставить обучение без примеров
        train, val = val, []
    return train, val


def build_dataset(extra_labels: list[tuple[Path, dict]] | None = None) -> dict:
    """Собрать train/val из финализированных разметок (+ правки оператора из БД). Возвращает summary или ошибку."""
    labels = finalized_labels() + list(extra_labels or [])
    DATASET_DIR.mkdir(parents=True, exist_ok=True)

    audit = []
    for path, data in labels:
        errors = validate_final_label(data)
        if errors:
            audit.append({"file": path.name, "errors": errors})
    (DATASET_DIR / "label_audit.json").write_text(
        json.dumps({"total": len(labels), "problems": audit}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if len(labels) < MIN_EXAMPLES:
        return {
            "status": "ERROR",
            "message": f"Недостаточно финализированных разметок. Готово: {len(labels)}, требуется минимум {MIN_EXAMPLES}.",
            "ready_count": len(labels),
        }
    if audit:
        return {
            "status": "ERROR",
            "message": f"В {len(audit)} финализированных разметках есть ошибки. Откройте stage1_demo/dataset/label_audit.json.",
            "ready_count": len(labels),
        }

    if any(side_of(data) == "back" for _, data in labels) and not BACK_PROMPT_FILE.exists():
        return {
            "status": "ERROR",
            "message": f"Есть готовая разметка оборота, но нет промпта оборота: {BACK_PROMPT_FILE}.",
            "ready_count": len(labels),
        }
    prompt_text, back_prompt_text = prompt("front"), prompt("back")
    train_records, val_records = split_by_group(labels, prompt_text, back_prompt_text)
    records = train_records + val_records

    # пишем атомарно (temp + replace), чтобы обучение не прочитало оборванный файл
    for name, rows in [("train.jsonl", train_records), ("val.jsonl", val_records)]:
        _atomic_write_jsonl(DATASET_DIR / name, rows)

    info = {form_schema.DATASET_NAME: _dataset_entry("train.jsonl")}
    # пустой val не регистрируем — LLaMA-Factory падает на пустом eval-файле
    if val_records:
        info[form_schema.DATASET_VAL_NAME] = _dataset_entry("val.jsonl")
    _atomic_write_text(DATASET_DIR / "dataset_info.json", json.dumps(info, ensure_ascii=False, indent=2))

    summary = {
        "total": len(records),
        "train": len(train_records),
        "val": len(val_records),
        "front": sum(1 for _, data in labels if side_of(data) == "front"),
        "back": sum(1 for _, data in labels if side_of(data) == "back"),
        "seed": DATASET_SEED,
    }
    logger.info("Dataset rebuilt: %s", summary)
    return {
        "status": "OK",
        "message": f"Датасет собран: {summary['total']} примеров (train {summary['train']}, val {summary['val']}).",
        "ready_count": summary["total"],
        "summary": summary,
    }
