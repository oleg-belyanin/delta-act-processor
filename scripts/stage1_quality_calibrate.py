"""Калибровка проверки качества фото на наших актах: метрики services/image_quality.py по выровненному
листу и замечания старой (assess_image_quality до замены) и новой проверки.

    python3 scripts/stage1_quality_calibrate.py [--images stage1_demo/acts_train] [--degrade]

--degrade добавляет к каждому фото испорченные копии (размытие σ=2 и σ=4, затемнение, блик), чтобы
увидеть, разделяют ли пороги чистые и испорченные кадры. Модель не нужна.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docker" / "api"))

from services.image_quality import DEFAULT_THRESHOLDS, assess  # noqa: E402
from services.sheet_service import rectify_sheet  # noqa: E402


def old_issues(image: Image.Image) -> list[str]:
    """Прежние правила ocr_service.assess_image_quality (по исходному кадру) — для сравнения."""
    from PIL import ImageStat
    rgb = image.convert("RGB")
    w, h = rgb.size
    gray = ImageOps.grayscale(rgb)
    brightness = ImageStat.Stat(gray).mean[0]
    sharpness = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).var[0]
    pixels = list(gray.resize((128, 128)).getdata())
    bright = sum(v >= 250 for v in pixels) / len(pixels)
    dark = sum(v <= 8 for v in pixels) / len(pixels)
    out = []
    if min(w, h) < 900:
        out.append("res")
    if sharpness < 250:
        out.append("blur")
    if brightness < 45:
        out.append("dark")
    if brightness > 225 or bright > 0.35:
        out.append("glare")
    if dark > 0.45:
        out.append("black")
    if max(w, h) / max(1, min(w, h)) < 1.15:
        out.append("cropped")
    return out


def degraded(image: Image.Image) -> dict[str, Image.Image]:
    arr = np.asarray(image, dtype=np.float32)
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    blob = np.exp(-(((xx - w * 0.6) / (w * 0.12)) ** 2 + ((yy - h * 0.4) / (h * 0.08)) ** 2))[..., None]
    glare = np.clip(arr + blob * 255, 0, 255).astype(np.uint8)
    return {
        "blur2": image.filter(ImageFilter.GaussianBlur(2 * max(image.size) / 1600)),
        "blur4": image.filter(ImageFilter.GaussianBlur(4 * max(image.size) / 1600)),
        "dark": ImageEnhance.Brightness(image).enhance(0.25),
        "glare": Image.fromarray(glare),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", default=str(ROOT / "stage1_demo" / "acts_train"))
    parser.add_argument("--degrade", action="store_true")
    args = parser.parse_args()

    t = DEFAULT_THRESHOLDS
    print(f"пороги: blur_score<{t.blur_score_min} contrast<{t.contrast_min} brightness<{t.brightness_min} "
          f"clipped_dark>{t.clipped_dark_max} glare_frac>{t.glare_frac_max} short_side<{t.short_side_min}")
    print(f"{'фото':<16}{'лист':<16}{'blur':>6}{'contr':>7}{'bright':>7}{'dark':>6}{'glare':>7}{'side':>6}  новые / старые замечания")
    flagged_new = flagged_old = total = 0
    for path in sorted(Path(args.images).glob("*.jp*g")):
        source = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        sheet, report = rectify_sheet(source)
        variants = {"": sheet}
        if args.degrade:
            variants.update({f"+{k}": v for k, v in degraded(sheet).items()})
        for suffix, image in variants.items():
            metrics, issues = assess(image)
            old = old_issues(source) if not suffix else []
            if not suffix:
                total += 1
                flagged_new += bool(issues)
                flagged_old += bool(old)
            reasons = ",".join(i["observed_fragment"].split("=")[0] for i in issues) or "—"
            print(f"{path.name + suffix:<16}{report.get('reason', ''):<16}{metrics.blur_score:6.2f}{metrics.contrast:7.0f}"
                  f"{metrics.brightness:7.0f}{metrics.clipped_dark:6.2f}{metrics.glare_frac:7.3f}{metrics.short_side:6d}  "
                  f"{reasons} / {','.join(old) or '—' if not suffix else ''}")
    print(f"\nчистых фото: {total}; с замечаниями — новые правила {flagged_new}, старые {flagged_old}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
