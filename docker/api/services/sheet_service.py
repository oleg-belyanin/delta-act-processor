"""Детекция листа на фото и выравнивание (перспектива + поворот).

Зонные проходы OCR режут кадр по фиксированным долям высоты (см. ocr_service.REGIONS),
поэтому лист должен занимать весь кадр и стоять ровно. Здесь лист находится как самая
большая светлая малонасыщенная область, четыре угла переводятся в прямоугольник.
Любое сомнение — возвращаем исходное фото: выравнивание не должно ухудшать то, что работало.
"""
import logging
from typing import Optional

import cv2
import numpy as np
from PIL import Image

logger = logging.getLogger("act_processor.sheet")

DETECT_SIDE = 900            # на этой стороне ищем лист (быстро и устойчиво к шуму)
MIN_AREA_RATIO = 0.30        # лист меньше 30% кадра — детекции не доверяем
FILLED_AREA_RATIO = 0.97     # лист и так во весь кадр — перспективу не трогаем
MAX_OUTPUT_SIDE = 3000
A4_RATIO = 297 / 210         # высота / ширина
RATIO_RANGE = (1.15, 1.80)   # допустимое отношение сторон найденного листа
MIN_TILT_DEG = 0.7           # меньший наклон не исправляем
ALT_QUAD_FIT_MIN = 0.96      # лист по насыщенности: совпадение контура с четырёхугольником (см. _quad_fit)
ALT_QUAD_FIT_GAIN = 0.03     # ...и выигрыш у основного признака; на 44 фото Формы-15 первое не ниже 0.97


def rectify_sheet(image: Image.Image) -> tuple[Image.Image, dict]:
    """Возвращает (изображение, отчёт). Отчёт: {"applied": bool, "reason": str, ...}."""
    try:
        return _rectify(image)
    except Exception as exc:  # детекция — вспомогательный шаг, сбой не должен ронять распознавание
        logger.warning("Выравнивание листа не удалось: %s", exc)
        return image, {"applied": False, "reason": f"error: {exc}"}


def _rectify(image: Image.Image) -> tuple[Image.Image, dict]:
    rgb = np.asarray(image.convert("RGB"))
    height, width = rgb.shape[:2]
    scale = DETECT_SIDE / max(width, height)
    small = cv2.resize(rgb, (max(1, int(width * scale)), max(1, int(height * scale))), interpolation=cv2.INTER_AREA)

    quad = _find_sheet_quad(small)
    if quad is None:
        return image, {"applied": False, "reason": "sheet_not_found"}

    small_area = small.shape[0] * small.shape[1]
    area_ratio = cv2.contourArea(quad.astype(np.float32)) / small_area
    if area_ratio < MIN_AREA_RATIO:
        return image, {"applied": False, "reason": "sheet_too_small", "area_ratio": round(area_ratio, 2)}

    corners = _order_corners(quad / scale)
    top, right, bottom, left = (np.linalg.norm(corners[(i + 1) % 4] - corners[i]) for i in range(4))
    out_w = int(round(max(top, bottom)))
    out_h = int(round(max(left, right)))
    if out_w < 1 or out_h < 1:
        return image, {"applied": False, "reason": "degenerate_quad"}

    ratio = max(out_w, out_h) / min(out_w, out_h)
    if not RATIO_RANGE[0] <= ratio <= RATIO_RANGE[1]:
        return image, {"applied": False, "reason": "bad_aspect", "ratio": round(ratio, 2)}

    if area_ratio >= FILLED_AREA_RATIO and _tilt_deg(corners) < MIN_TILT_DEG:
        if out_h > out_w and is_upside_down(rgb):
            return Image.fromarray(cv2.rotate(rgb, cv2.ROTATE_180)), {"applied": True, "reason": "flipped_180"}
        return image, {"applied": False, "reason": "already_aligned", "area_ratio": round(area_ratio, 2)}

    shrink = min(1.0, MAX_OUTPUT_SIDE / max(out_w, out_h))
    out_w, out_h = max(1, int(out_w * shrink)), max(1, int(out_h * shrink))
    target = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(corners.astype(np.float32), target)
    warped = cv2.warpPerspective(rgb, matrix, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    rotated = out_w > out_h
    # форма — книжная; лист снят «лёжа» → поворот на 90°; затем исправляем «вверх ногами»
    warped = _portrait_orientation(warped) if rotated else _fix_upside_down(warped)
    return Image.fromarray(warped), {
        "applied": True,
        "reason": "ok",
        "area_ratio": round(area_ratio, 2),
        "ratio": round(ratio, 2),
        "rotated_90": rotated,
        "tilt_deg": round(_tilt_deg(corners), 1),
    }


def _find_sheet_quad(small: np.ndarray) -> Optional[np.ndarray]:
    """Четыре угла листа на уменьшенном изображении или None.

    Основной признак бумаги — «яркость минус насыщенность» (светлый лист на тёмном столе).
    На светлом столе освещённая часть стола по нему сливается с листом и четырёхугольник выходит
    перекошенным. Тогда лист берётся по одной насыщенности: бумага бесцветная, дерево — нет.
    Замена делается, только когда второй контур почти идеально совпал с четырёхугольником и заметно
    лучше первого: в тени и при цветном свете насыщенность обманывает, там остаётся основной признак.
    """
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    quad, fit = _quad_from_score(cv2.subtract(hsv[:, :, 2], hsv[:, :, 1]))
    alt, alt_fit = _quad_from_score(cv2.bitwise_not(hsv[:, :, 1]))
    if alt is not None and alt_fit >= ALT_QUAD_FIT_MIN and alt_fit - fit >= ALT_QUAD_FIT_GAIN:
        frame_area = small.shape[0] * small.shape[1]
        if cv2.contourArea(alt) / frame_area < FILLED_AREA_RATIO:  # «лист во весь кадр» по насыщенности — не находка
            return alt
    return quad


def _quad_from_score(score: np.ndarray) -> tuple[Optional[np.ndarray], float]:
    """(четырёхугольник, совпадение 0..1) для карты «похоже на бумагу»."""
    score = cv2.GaussianBlur(score, (7, 7), 0)
    _, mask = cv2.threshold(score, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    quad, contour = _quad_from_mask(mask)
    if quad is None:
        return None, 0.0
    return quad, _quad_fit(quad, contour, mask.shape)


def _quad_fit(quad: np.ndarray, contour: np.ndarray, shape: tuple) -> float:
    """Пересечение/объединение контура и четырёхугольника: лист, слипшийся с фоном, даёт низкое значение."""
    a = np.zeros(shape[:2], dtype=np.uint8)
    b = np.zeros(shape[:2], dtype=np.uint8)
    cv2.drawContours(a, [contour], -1, 1, -1)
    cv2.fillPoly(b, [np.round(quad).astype(np.int32)], 1)
    union = int(np.count_nonzero(a | b))
    return float(np.count_nonzero(a & b)) / union if union else 0.0


def _quad_from_mask(mask: np.ndarray) -> tuple[Optional[np.ndarray], Optional[np.ndarray]]:
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)   # печатный текст и линии не рвут лист
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    # заливаем дыры внутри листа (печать, подписи)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None, None
    contour = max(contours, key=cv2.contourArea)
    hull = cv2.convexHull(contour)

    perimeter = cv2.arcLength(hull, True)
    for eps in (0.01, 0.02, 0.03, 0.05, 0.08):
        approx = cv2.approxPolyDP(hull, eps * perimeter, True)
        if len(approx) == 4:
            return approx.reshape(4, 2).astype(np.float32), contour
    # многоугольник не схлопнулся в четырёхугольник (скруглённые углы, закрытый край) — берём повёрнутый прямоугольник
    box = cv2.boxPoints(cv2.minAreaRect(hull))
    return box.astype(np.float32), contour


def _order_corners(points: np.ndarray) -> np.ndarray:
    """Порядок: левый-верхний, правый-верхний, правый-нижний, левый-нижний."""
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    s = points.sum(axis=1)
    d = np.diff(points, axis=1).ravel()
    return np.array([points[np.argmin(s)], points[np.argmin(d)], points[np.argmax(s)], points[np.argmax(d)]], dtype=np.float32)


def _tilt_deg(corners: np.ndarray) -> float:
    """Наклон верхнего ребра относительно горизонтали, градусы."""
    dx, dy = corners[1] - corners[0]
    return abs(float(np.degrees(np.arctan2(dy, dx))))


REF_PROFILE = np.array([
    -2.25, -1.85, -0.23, 0.16, -0.56, -0.34, 0.48, 0.96, 0.69, 0.09, 0.06, 0.65, 1.63, 1.16, 0.56, 0.05,
    0.81, 0.79, 0.60, 0.90, 1.03, 0.80, 0.84, 1.39, 0.62, -0.18, -0.21, -0.23, -0.22, -0.22, -0.30, -0.26,
    0.37, 0.68, 1.16, 0.72, -0.19, -0.36, -0.28, -0.20, 0.80, -0.66, 0.13, -0.47, -2.02, -2.15, -2.46, -2.49,
], dtype=np.float32)  # вертикальный профиль чернил Формы-13 (48 полос, нормирован); снят с датасета stage1_demo
LOGO_CONFIDENT = 0.06    # разница «логотип справа сверху» между прямым и перевёрнутым положением
PROFILE_CONFIDENT = 0.10


# Форма-15 (двухсторонняя): логотипа нет, рамка «Форма-15» стоит слева сверху, поэтому признак логотипа
# для неё даёт обратный ответ. Профили сняты с 22 актов new_act (лицевая «Заказ-наряд», оборот «Акт о приеме»).
FORM15_PROFILES = {
    "form15_front": np.array([
    -1.83, -0.99, -0.05, -0.39, -0.59, -1.32, 0.88, 1.38, 0.15, 0.08, -0.60, 0.65, 0.60, 1.69, 0.65, 0.92,
    -0.60, -1.11, 1.01, -0.58, 0.18, 1.21, 0.62, 2.03, 1.32, 0.64, 0.29, 0.44, 0.31, 0.35, 0.16, 0.22,
    0.37, 0.14, -1.85, -1.94, -0.21, -0.86, 0.85, -0.84, -0.33, 0.32, 2.02, -0.10, -0.66, -1.09, -1.81, -1.75,
], dtype=np.float32),
    "form15_back": np.array([
    -1.48, -0.73, -0.02, 0.22, -0.27, 0.01, 0.35, 0.54, 0.12, 0.08, -1.11, -0.29, -1.47, -0.42, -1.12, -0.40,
    -0.18, -1.32, -0.65, -0.10, -1.39, -0.65, 0.19, 1.52, 1.41, 1.00, 0.64, 0.50, 1.20, 1.21, 1.43, 1.56,
    1.18, -0.26, 1.42, 1.46, 0.35, 1.24, 1.66, 0.82, -1.05, 0.30, -1.38, -0.92, -0.79, -1.45, -1.47, -1.48,
], dtype=np.float32),
}
# Совпадение с профилем Формы-15, с которого ему доверяем: на своих листах не ниже 0.87,
# на 106 фото Формы-13 не выше 0.58.
FORM15_MATCH_MIN = 0.70


def _ink_map(page: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(page, cv2.COLOR_RGB2GRAY)
    gray = cv2.resize(gray, (400, max(1, int(400 * gray.shape[0] / gray.shape[1]))), interpolation=cv2.INTER_AREA)
    return (cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15) > 0).astype(np.float32)


def _logo_cue(ink: np.ndarray) -> float:
    """Логотип в правом верхнем углу плотнее левого верхнего (в перевёрнутом положении — наоборот)."""
    h, w = ink.shape
    band = max(1, int(h * 0.10))
    return float(ink[:band, int(w * 0.55):].mean() - ink[:band, :int(w * 0.45)].mean())


def _row_profile(ink: np.ndarray) -> np.ndarray:
    rows = np.array([c.mean() for c in np.array_split(ink.mean(axis=1), len(REF_PROFILE))], dtype=np.float32)
    return (rows - rows.mean()) / (rows.std() + 1e-9)


def _match(rows: np.ndarray, ref: np.ndarray) -> float:
    return float(np.dot(rows, ref) / len(ref))


def _profile_cue(ink: np.ndarray) -> float:
    return _match(_row_profile(ink), REF_PROFILE)


def _form15_upside_down(ink: np.ndarray) -> Optional[bool]:
    """True/False, если лист уверенно похож на Форму-15 (в прямом или перевёрнутом виде), иначе None."""
    rows = _row_profile(ink)
    form13 = max(_match(rows, REF_PROFILE), _match(rows[::-1], REF_PROFILE))
    best_up, best_down = max(
        ((_match(rows, ref), _match(rows[::-1], ref)) for ref in FORM15_PROFILES.values()), key=max)
    if max(best_up, best_down) < max(FORM15_MATCH_MIN, form13):
        return None
    return best_down > best_up


def is_upside_down(page: np.ndarray) -> bool:
    """True, если книжный лист (Форма-13 или Форма-15) снят вверх ногами. Сомнение — False."""
    ink = _ink_map(page)
    form15 = _form15_upside_down(ink)
    if form15 is not None:
        return form15
    flipped = ink[::-1, ::-1]
    logo = _logo_cue(ink) - _logo_cue(flipped)
    if abs(logo) >= LOGO_CONFIDENT:
        return logo < 0
    profile = _profile_cue(ink) - _profile_cue(flipped)
    return profile <= -PROFILE_CONFIDENT


def _portrait_orientation(landscape: np.ndarray) -> np.ndarray:
    """Книжная ориентация из альбомной: поворот на 90°, затем проверка «вверх ногами»."""
    return _fix_upside_down(cv2.rotate(landscape, cv2.ROTATE_90_CLOCKWISE))


def _fix_upside_down(page: np.ndarray) -> np.ndarray:
    return cv2.rotate(page, cv2.ROTATE_180) if is_upside_down(page) else page
