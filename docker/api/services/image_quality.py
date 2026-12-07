"""Качество снимка акта: метрики кадра и подсказки инженеру, что переснять.

Метрики перенесены из пакета docpages (../DOCPAGES/docpages/quality.py, общего для OCR_INSPECTOR и
DOC_SCOUT), числа не менялись. Почему не прежние пороги по яркости и дисперсии края: яркость белой
бумаги и плотность текста дают разброс на порядок, и порог по ним не ставится. Здесь метрики выбраны
устойчивые к содержимому страницы:

- резкость `blur_score` — доля градиентной энергии, которая теряется при контрольном размытии
  (чёткий текст теряет много, размытый — мало);
- блик `glare_frac` — доля блоков 8×8, которые засвечены и заметно ярче медианы страницы
  (белая бумага сама по себе бликом не считается);
- контраст — размах p95−p5 серого; темнота — средняя яркость и доля чёрного.

Меряется выровненный лист (после sheet_service.rectify_sheet), а не кадр со столом: фон кадра
искажает и яркость, и резкость. Пороги откалиброваны на наших фото: scripts/stage1_quality_calibrate.py.
Качество — только подсказка: статус акта не меняет.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from PIL import Image, ImageFilter

MEASURE_LONG_SIDE = 800   # стоимость измерения не зависит от размера снимка
GLARE_GRID = 8
CLIP_DARK_LEVEL = 8


@dataclass(frozen=True)
class QualityThresholds:
    # Наши 39 фото актов (выровненный лист): чистые blur_score 0.78–0.85, то же с размытием σ=2 — 0.57–0.66,
    # σ=4 — 0.35–0.37. Порог docpages 0.55 (сканы) ловит только сильное размытие, 0.70 — и заметное.
    blur_score_min: float = 0.70
    contrast_min: float = 40.0
    brightness_min: float = 60.0
    clipped_dark_max: float = 0.25
    glare_frac_max: float = 0.02
    short_side_min: int = 900
    glare_saturation: float = 248.0
    glare_margin: float = 25.0


DEFAULT_THRESHOLDS = QualityThresholds()


@dataclass(frozen=True)
class QualityMetrics:
    width: int
    height: int
    short_side: int
    blur_score: float
    contrast: float
    brightness: float
    clipped_dark: float
    glare_frac: float

    def to_dict(self) -> dict:
        return asdict(self)


def _gray(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L"), dtype=np.float32)


def _downscale(image: Image.Image, long_side: int) -> Image.Image:
    w, h = image.size
    if max(w, h) <= long_side:
        return image
    scale = long_side / float(max(w, h))
    return image.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.BILINEAR)


def _blur_score(gray: np.ndarray) -> float:
    blurred = _gray(Image.fromarray(gray.astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(2.0)))

    def energy(a: np.ndarray) -> np.ndarray:
        return np.abs(np.diff(a, axis=1))[:-1, :] + np.abs(np.diff(a, axis=0))[:, :-1]

    original, reblurred = energy(gray), energy(blurred)
    total = float(original.sum())
    if total <= 0.0:  # однотонный кадр: резкости нет
        return 0.0
    return float(np.maximum(original - reblurred, 0.0).sum() / total)


def _glare_blocks(gray: np.ndarray, saturation: float, margin: float, grid: int = GLARE_GRID) -> float:
    h, w = gray.shape
    levels = np.array([
        [np.percentile(gray[i * h // grid:(i + 1) * h // grid, j * w // grid:(j + 1) * w // grid], 90) for j in range(grid)]
        for i in range(grid)
    ])
    return float(np.mean((levels >= saturation) & (levels - np.median(levels) >= margin)))


def measure(image: Image.Image, thresholds: QualityThresholds = DEFAULT_THRESHOLDS) -> QualityMetrics:
    width, height = image.size
    gray = _gray(_downscale(image, MEASURE_LONG_SIDE))
    p5, p95 = np.percentile(gray, [5, 95])
    return QualityMetrics(
        width=width,
        height=height,
        short_side=min(width, height),
        blur_score=_blur_score(gray),
        contrast=float(p95 - p5),
        brightness=float(gray.mean()),
        clipped_dark=float(np.mean(gray <= CLIP_DARK_LEVEL)),
        glare_frac=_glare_blocks(gray, thresholds.glare_saturation, thresholds.glare_margin),
    )


def _issue(reason: str, message: str, metric: str, value: float) -> dict:
    return {"field": "image", "reason": reason, "observed_fragment": f"{metric}={value:.3g}", "message": message}


def issues_for(metrics: QualityMetrics, thresholds: QualityThresholds = DEFAULT_THRESHOLDS) -> list[dict]:
    """Замечания в формате field_issues (field="image"). Текст — что сделать, а не диагноз."""
    t = thresholds
    out = []
    if metrics.blur_score < t.blur_score_min:
        out.append(_issue("blur", "Фото размыто. Держите телефон неподвижно и переснимите акт.", "blur_score", metrics.blur_score))
    if metrics.clipped_dark > t.clipped_dark_max:
        out.append(_issue("unreadable", "Большая часть листа ушла в черноту. Добавьте равномерный свет и переснимите акт.",
                          "clipped_dark", metrics.clipped_dark))
    elif metrics.brightness < t.brightness_min:
        out.append(_issue("unreadable", "Фото слишком тёмное. Добавьте освещение и переснимите акт.", "brightness", metrics.brightness))
    if metrics.glare_frac > t.glare_frac_max:
        out.append(_issue("glare", "На листе блик. Измените угол съёмки или уберите прямой свет.", "glare_frac", metrics.glare_frac))
    if metrics.contrast < t.contrast_min and not any(i["reason"] == "unreadable" for i in out):  # тёмный кадр и так назван
        out.append(_issue("unreadable", "Текст слабо отличается от фона. Проверьте освещение.", "contrast", metrics.contrast))
    if metrics.short_side < t.short_side_min:
        out.append(_issue("blur", "Мелкий кадр. Снимите акт ближе и в полном разрешении.", "short_side", metrics.short_side))
    return out


def assess(image: Image.Image, thresholds: QualityThresholds = DEFAULT_THRESHOLDS) -> tuple[QualityMetrics, list[dict]]:
    metrics = measure(image, thresholds)
    return metrics, issues_for(metrics, thresholds)
