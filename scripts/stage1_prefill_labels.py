# АРХИВ ФОРМЫ-13: скрипт работает с полями и шаблоном Формы-13 и на Форму-15 не переведён.
# Предразметка Формы-15 — кнопка «Предразметить» в интерфейсе (router_labeling).
import argparse
import base64
import io
import json
import re
from pathlib import Path

import requests
from _prompt_render import read_prompt_file
from PIL import Image

MAX_SIDE = 2048

TEMPLATE_PATH = Path("stage1_demo/labels/template_form13_service_dk_delta.json")
PROMPT_PATH = Path("stage1_demo/prompts/form13_service_dk_delta_prompt.txt")
IMAGES_DIR = Path("stage1_demo/acts_train")
LABELS_DIR = Path("stage1_demo/labels")

EXCLUDED_KEYS = {"schema_version", "act_type", "form_kind", "form_number", "field_issues"}

SYSTEM_DETAILS_ALLOWED = ["охранная сигнализация", "пожарная сигнализация", "кнопка тревоги", "видеонаблюдение", "СКУД", "другое"]
WORK_CATEGORY_ALLOWED = ["Неисправность", "Внеплановое ТО", "Смена кодов", "Обучение", "Уточнение данных", "Другое"]


def load_template() -> dict:
    with TEMPLATE_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def read_prompt() -> str:
    return read_prompt_file(PROMPT_PATH)


SHORT_PROMPT = (
    'Ты OCR/VLM-модуль для распознавания бумажного акта "Форма-13. Сервисный АКТ ДК - Дельта". '
    'Извлеки данные из изображения и верни ТОЛЬКО JSON по схеме: '
    '{"act_number": null, "date": null, "client": null, "object_number": null, "address": null, '
    '"customer_person_name": null, "customer_person_position": null, "system_details": [], '
    '"system_details_other": null, "work_category": [], "work_category_other": null, '
    '"items": [{"code": null, "name": null, "unit": null, "price": null, "quantity": null, "total": null}], '
    '"grand_total": null, "completed_works": null, "executor_name": null, '
    '"executor_signature_present": null, "customer_name": null, "customer_signature_present": null, '
    '"stamp_present": null, "stamp_absent_note_present": null, "field_issues": []}. '
    'Дата только ДД.ММ.ГГГГ. Подпись не является ФИО. Не выдумывай. Если не видно - null.'
)


def extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError(f"No JSON object in response: {text[:300]}")
    return json.loads(m.group())


def _chat(ollama_url: str, model: str, prompt: str, img_b64: str, timeout: float = 600) -> str:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [img_b64],
            }
        ],
        "options": {"temperature": 0, "num_predict": 6000, "num_ctx": 16384},
    }
    resp = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=timeout)
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


def recognize(ollama_url: str, model: str, prompt: str, image_path: Path, retries: int = 3) -> dict:
    img_b64 = _encode_image(image_path)
    prompts = [prompt, SHORT_PROMPT]
    last_err: Exception | None = None
    for p_idx, p in enumerate(prompts):
        for attempt in range(1, retries + 1):
            try:
                content = _chat(ollama_url, model, p, img_b64)
                if not content or content.strip() in {"", "{}"}:
                    last_err = ValueError("empty response")
                    continue
                return extract_json(content)
            except (ValueError, requests.RequestException) as e:
                last_err = e
                print(f"  prompt#{p_idx + 1} attempt {attempt}/{retries} failed: {e}")
    raise last_err if last_err else ValueError("recognition failed")


def _encode_image(image_path: Path) -> str:
    with Image.open(image_path) as im:
        im = im.convert("RGB")
        w, h = im.size
        if max(w, h) > MAX_SIDE:
            scale = MAX_SIDE / max(w, h)
            im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=95)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def build_label(template: dict, recognized: dict, image_name: str) -> dict:
    target = dict(template["target"])
    target.pop("warnings", None)  # legacy-поле v1 не тащим в v2
    for key, value in recognized.items():
        if key in EXCLUDED_KEYS:
            continue
        if key not in target:
            continue
        if value is None:
            target[key] = None
        elif isinstance(value, list):
            if key in {"system_details", "work_category"}:
                allowed = SYSTEM_DETAILS_ALLOWED if key == "system_details" else WORK_CATEGORY_ALLOWED
                target[key] = [v for v in value if v in allowed]
            else:
                target[key] = value
        elif key in {"system_details", "work_category"} and isinstance(value, str):
            allowed = SYSTEM_DETAILS_ALLOWED if key == "system_details" else WORK_CATEGORY_ALLOWED
            target[key] = [value] if value in allowed else None
        else:
            target[key] = value

    target["schema_version"] = "form13_service_dk_delta_v2"
    target["field_issues"] = recognized.get("field_issues") or []

    meta = {
        "quality": "good",
        "handwritten": True,
        "verified_by_human": False,
        "used_for_training": False,
        "notes": "prefilled by qwen3-vl:8b",
        "status": "ai",
    }
    return {
        "image": f"../acts_train/{image_name}",
        "target": target,
        "meta": meta,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Prefill labels for training acts via Ollama")
    parser.add_argument("--images", default=str(IMAGES_DIR))
    parser.add_argument("--labels", default=str(LABELS_DIR))
    parser.add_argument("--model", default="qwen3-vl:8b")
    parser.add_argument("--ollama-url", default="http://localhost:11434")
    parser.add_argument("--dry-run", action="store_true", help="Print recognized JSON without writing files")
    parser.add_argument("--only-missing", action="store_true", help="Skip images that already have a label file")
    args = parser.parse_args()

    images_dir = Path(args.images)
    labels_dir = Path(args.labels)
    labels_dir.mkdir(parents=True, exist_ok=True)

    template = load_template()
    prompt = read_prompt()
    images = sorted(
        p for p in images_dir.iterdir()
        if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
    )
    if not images:
        raise SystemExit(f"No images found in {images_dir}")

    ok, failed = 0, []
    for image in images:
        name = f"{image.stem}.json"
        out = labels_dir / name
        if args.only_missing and out.exists():
            print(f"[{image.name}] skip (label exists)")
            continue
        print(f"[{image.name}] recognizing ...")
        try:
            recognized = recognize(args.ollama_url, args.model, prompt, image)
            label = build_label(template, recognized, image.name)
            if args.dry_run:
                print(json.dumps(label, ensure_ascii=False, indent=2))
            else:
                with out.open("w", encoding="utf-8") as f:
                    json.dump(label, f, ensure_ascii=False, indent=2)
                print(f"  saved {out}")
            ok += 1
        except Exception as e:
            failed.append((image.name, str(e)))
            print(f"  FAILED: {e}")

    print(f"\ndone: {ok} ok, {len(failed)} failed")
    for name, err in failed:
        print(f"  {name}: {err}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
