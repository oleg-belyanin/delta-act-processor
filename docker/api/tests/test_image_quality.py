import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from services.image_quality import assess


def _page(size=(1400, 2000)) -> Image.Image:
    """Белый лист со строками текста — как бланк акта (резкость как у наших фото, ~0.84)."""
    image = Image.new("RGB", size, (205, 205, 200))  # бумага на фото телефоном, не скан
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(10, size[0] // 64))
    for y in range(size[1] // 25, size[1] - size[1] // 25, max(12, size[1] // 60)):
        draw.text((size[0] // 20, y), "AKT 13 SZ 11-10001 Client OOO Klik 1500,00 Address 35", fill=(30, 30, 40), font=font)
    return image


def _reasons(image):
    return sorted(i["reason"] for i in assess(image)[1])


def test_clean_page_has_no_issues():
    assert _reasons(_page()) == []


def test_blurred_page_is_flagged():
    assert _reasons(_page().filter(ImageFilter.GaussianBlur(4))) == ["blur"]


def test_dark_page_is_flagged_once():
    assert _reasons(ImageEnhance.Brightness(_page()).enhance(0.2)) == ["unreadable"]


def test_glare_is_flagged():
    page = np.asarray(_page(), dtype=np.float32)
    h, w = page.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    blob = np.exp(-(((xx - w * 0.6) / (w * 0.12)) ** 2 + ((yy - h * 0.4) / (h * 0.08)) ** 2))[..., None]
    assert "glare" in _reasons(Image.fromarray(np.clip(page + blob * 255, 0, 255).astype(np.uint8)))


def test_small_frame_is_flagged():
    assert "blur" in _reasons(_page((600, 850)))


def test_issue_format_matches_field_issues():
    issue = assess(_page().filter(ImageFilter.GaussianBlur(4)))[1][0]
    assert issue["field"] == "image" and issue["message"] and issue["observed_fragment"].startswith("blur_score=")


def test_assess_image_quality_reports_missing_sheet(tmp_path):
    from services.ocr_service import assess_image_quality

    path = tmp_path / "a.jpg"
    _page().save(path)
    issues = assess_image_quality(str(path), {"applied": False, "reason": "sheet_too_small"})
    assert [(i["reason"], i["observed_fragment"]) for i in issues] == [("cropped", "sheet_too_small")]
