import numpy as np
import cv2
from PIL import Image

from services.sheet_service import is_upside_down, rectify_sheet


def make_photo(angle=12.0, size=(1200, 1600)) -> Image.Image:
    """Светлый лист с «логотипом» справа сверху, повёрнутый на тёмно-оранжевом столе."""
    w, h = size
    canvas = np.full((h, w, 3), (150, 90, 40), dtype=np.uint8)           # стол
    sheet_w, sheet_h = 700, 990
    sheet = np.full((sheet_h, sheet_w, 3), 245, dtype=np.uint8)
    cv2.rectangle(sheet, (430, 30), (660, 90), (20, 20, 20), -1)          # логотип справа сверху
    for y in range(150, 900, 30):
        cv2.line(sheet, (40, y), (660, y), (60, 60, 60), 2)               # строки таблицы
    pad = np.zeros((h, w, 3), dtype=np.uint8)
    x0, y0 = (w - sheet_w) // 2, (h - sheet_h) // 2
    pad[y0:y0 + sheet_h, x0:x0 + sheet_w] = sheet
    mask = np.zeros((h, w), dtype=np.uint8)
    mask[y0:y0 + sheet_h, x0:x0 + sheet_w] = 255
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    pad = cv2.warpAffine(pad, matrix, (w, h))
    mask = cv2.warpAffine(mask, matrix, (w, h))
    canvas[mask > 0] = pad[mask > 0]
    return Image.fromarray(canvas)


def test_rectify_straightens_tilted_sheet():
    out, report = rectify_sheet(make_photo(angle=12.0))

    assert report["applied"] is True
    ratio = out.height / out.width
    assert 1.35 < ratio < 1.48  # A4 ≈ 1.414


def test_rectify_turns_sideways_sheet_to_portrait():
    out, report = rectify_sheet(make_photo(angle=90.0))

    assert report["applied"] is True
    assert out.height > out.width


def test_rectify_fixes_upside_down_sheet():
    out, report = rectify_sheet(make_photo(angle=180.0))
    arr = np.asarray(out)

    assert report["applied"] is True
    assert not is_upside_down(arr)


def test_rectify_returns_original_when_no_sheet():
    image = Image.new("RGB", (800, 1000), (120, 120, 120))
    out, report = rectify_sheet(image)

    assert report["applied"] is False
    assert out is image


def test_rectify_never_raises(monkeypatch):
    from services import sheet_service

    monkeypatch.setattr(sheet_service, "_rectify", lambda image: 1 / 0)
    image = Image.new("RGB", (100, 100))

    out, report = rectify_sheet(image)

    assert out is image and report["applied"] is False


def make_light_table_photo() -> Image.Image:
    """Лист лежит боком на светлом столе; правая часть стола освещена и по яркости близка к бумаге."""
    w, h = 1600, 1200
    canvas = np.zeros((h, w, 3), dtype=np.uint8)
    canvas[:] = (120, 105, 80)                    # стол в тени
    canvas[:, w // 2:] = (250, 228, 180)          # освещённая часть стола
    sheet = np.full((700, 990, 3), 245, dtype=np.uint8)
    for x in range(150, 900, 30):
        cv2.line(sheet, (x, 40), (x, 660), (60, 60, 60), 2)
    pad = np.zeros_like(canvas)
    mask = np.zeros((h, w), dtype=np.uint8)
    x0, y0 = (w - 990) // 2, (h - 700) // 2
    pad[y0:y0 + 700, x0:x0 + 990] = sheet
    mask[y0:y0 + 700, x0:x0 + 990] = 255
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), 4.0, 1.0)
    pad, mask = cv2.warpAffine(pad, matrix, (w, h)), cv2.warpAffine(mask, matrix, (w, h))
    canvas[mask > 0] = pad[mask > 0]
    return Image.fromarray(canvas)


def test_rectify_finds_sheet_on_light_table():
    out, report = rectify_sheet(make_light_table_photo())

    assert report["applied"] is True
    assert out.height > out.width
    assert 1.35 < out.height / out.width < 1.48   # лист целиком, а не лист вместе с куском стола


def _ink_with_profile(profile: np.ndarray) -> np.ndarray:
    """Карта чернил, у которой плотность по полосам высоты повторяет заданный профиль."""
    density = (profile - profile.min()) / (profile.max() - profile.min())
    ink = np.zeros((len(profile) * 10, 400), dtype=np.float32)
    for band, value in enumerate(density):
        ink[band * 10:(band + 1) * 10, :int(round(value * 300))] = 1.0
    return ink


def test_form15_orientation_by_profile():
    from services.sheet_service import FORM15_PROFILES, _form15_upside_down

    for profile in FORM15_PROFILES.values():
        ink = _ink_with_profile(profile)
        assert _form15_upside_down(ink) is False
        assert _form15_upside_down(ink[::-1, ::-1]) is True


def test_form15_profile_does_not_take_over_form13():
    from services.sheet_service import REF_PROFILE, _form15_upside_down

    ink = _ink_with_profile(REF_PROFILE)
    assert _form15_upside_down(ink) is None
    assert _form15_upside_down(ink[::-1, ::-1]) is None
