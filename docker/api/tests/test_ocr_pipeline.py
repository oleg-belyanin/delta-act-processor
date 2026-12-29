import asyncio


def _issue_fields(issues):
    return [(i["field"], i["reason"]) for i in issues]


def test_get_prompt_uses_full_prompt_by_default(monkeypatch, tmp_path):
    from services import ocr_service

    (tmp_path / ocr_service.DEFAULT_PROMPT_NAME).write_text("ПОЛНЫЙ ПРОМПТ", encoding="utf-8")
    monkeypatch.setattr(ocr_service, "OCR_PROMPT_FILE", None)
    monkeypatch.setattr(ocr_service, "PROMPT_DIR", tmp_path)

    assert ocr_service._get_prompt() == "ПОЛНЫЙ ПРОМПТ"


def test_get_prompt_falls_back_when_file_missing(monkeypatch, tmp_path):
    from services import ocr_service

    monkeypatch.setattr(ocr_service, "OCR_PROMPT_FILE", str(tmp_path / "missing.txt"))

    assert ocr_service._get_prompt() == ocr_service.FALLBACK_PROMPT


def test_validate_ignores_image_quality_issues():
    from services.validation_service import validate

    result = validate(
        recognized={
            "act_number": "СЗ-12345",
            "client": "ООО Тест",
            "date": "01.08.2026",
            "completed_works": "Замена блока питания",
            "field_issues": [{"field": "image", "reason": "blur", "message": "Фото размыто"}],
            "image_quality_issues": [{"field": "image", "reason": "blur", "message": "Фото размыто"}],
        },
        confidence=0.8,
        act_number="СЗ-12345",
        act_type="service_delta",
    )

    assert result.status == "ACCEPTED"


def test_merge_region_keeps_full_pass_issue_when_region_reads_value():
    from services.ocr_service import _merge_region

    full = {
        "customer_name": None,
        "field_issues": [{"field": "customer_name", "reason": "signature_only", "message": "Только подпись"}],
    }
    merged = _merge_region(full, {"customer_name": "Иванов И.И.", "field_issues": []}, ["customer_name"])

    assert merged["customer_name"] == "Иванов И.И."
    assert ("customer_name", "signature_only") in _issue_fields(merged["field_issues"])


def test_merge_region_flags_disagreement_between_passes():
    from services.ocr_service import _merge_region

    full = {"act_number": "СЗ 13-10005", "field_issues": []}
    merged = _merge_region(full, {"act_number": "СЗ 82-12708"}, ["act_number"])

    assert merged["act_number"] == "СЗ 82-12708"
    issue = next(i for i in merged["field_issues"] if i["field"] == "act_number")
    assert issue["reason"] == "ambiguous"
    assert issue["observed_fragment"] == "СЗ 13-10005"


def test_merge_region_ignores_formatting_differences():
    from services.ocr_service import _merge_region

    full = {"act_number": "СЗ 13 - 10005", "grand_total": 500, "stamp_present": True, "field_issues": []}
    region = {"act_number": "сз13-10005", "grand_total": "500,00", "stamp_present": "да"}
    merged = _merge_region(full, region, ["act_number", "grand_total", "stamp_present"])

    assert merged["field_issues"] == []


def test_merge_region_does_not_replace_items_with_shorter_list():
    from services.ocr_service import _merge_region

    full_items = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
    merged = _merge_region({"items": full_items, "field_issues": []}, {"items": [{"name": "a"}]}, ["items"])

    assert merged["items"] == full_items
    assert ("items", "partial") in _issue_fields(merged["field_issues"])


def test_merge_region_empty_value_keeps_full_pass():
    from services.ocr_service import _merge_region

    merged = _merge_region({"date": "01.08.2026", "field_issues": []}, {"date": None}, ["date"])

    assert merged["date"] == "01.08.2026"
    assert merged["field_issues"] == []


def test_recognize_keeps_quality_issues_out_of_field_issues(monkeypatch):
    from services import ocr_service

    quality = [{"field": "image", "reason": "blur", "observed_fragment": None, "message": "Фото размыто"}]

    async def fake_once(*args, **kwargs):
        return {"act_number": "СЗ-1", "field_issues": []}

    monkeypatch.setattr(ocr_service, "_prepare_sheet", lambda path: (path, False, {}))
    monkeypatch.setattr(ocr_service, "_encode_image", lambda *a, **k: "")
    monkeypatch.setattr(ocr_service, "assess_image_quality", lambda path, report=None: quality)
    monkeypatch.setattr(ocr_service, "_recognize_once", fake_once)
    monkeypatch.setattr(ocr_service, "_region_passes_enabled", lambda: False)
    monkeypatch.setattr(ocr_service, "_get_prompt", lambda act_type=None: "prompt")

    data, _ = asyncio.run(ocr_service.recognize("photo.jpg"))

    assert data["field_issues"] == []
    assert data["image_quality_issues"] == quality


def test_page_recognition_exposes_heading_only_to_v2(monkeypatch):
    from services import ocr_service

    async def fake_once(*args, **kwargs):
        return {"act_number": "83-1", "document_heading": "ЗАКАЗ-НАРЯД №", "field_issues": []}

    monkeypatch.setattr(ocr_service, "_prepare_sheet", lambda path: (path, False, {}))
    monkeypatch.setattr(ocr_service, "_encode_image", lambda *a, **k: "")
    monkeypatch.setattr(ocr_service, "assess_image_quality", lambda path, report=None: [])
    monkeypatch.setattr(ocr_service, "_recognize_once", fake_once)
    monkeypatch.setattr(ocr_service, "_region_passes_enabled", lambda: False)
    monkeypatch.setattr(ocr_service, "_get_prompt", lambda act_type=None: "prompt")

    v1, _ = asyncio.run(ocr_service.recognize("photo.jpg"))
    page, _, _ = asyncio.run(ocr_service.recognize_page("photo.jpg", None, None, "front"))

    assert "document_heading" not in v1
    assert page["document_heading"] == "ЗАКАЗ-НАРЯД №"


def test_merge_region_counts_agreement_for_confidence():
    from services.ocr_service import _merge_region

    full = {"act_number": "СЗ-1", "client": "ООО А", "date": None, "field_issues": []}
    region = {"act_number": "сз 1", "client": "ООО Б", "date": "01.08.2026"}
    merged = _merge_region(full, region, ["act_number", "client", "date"])

    assert merged["_cross_check"] == {"compared": 2, "agreed": 1}


def test_get_prompt_prefers_typed_prompt(monkeypatch, tmp_path):
    from services import ocr_service

    (tmp_path / "service_delta_prompt.txt").write_text("ПРОМПТ ТИПА", encoding="utf-8")
    (tmp_path / ocr_service.DEFAULT_PROMPT_NAME).write_text("ОБЩИЙ", encoding="utf-8")
    monkeypatch.setattr(ocr_service, "OCR_PROMPT_FILE", None)
    monkeypatch.setattr(ocr_service, "PROMPT_DIR", tmp_path)

    assert ocr_service._get_prompt("service_delta") == "ПРОМПТ ТИПА"
    assert ocr_service._get_prompt("reglament_delta") == "ОБЩИЙ"


def test_recognize_passes_act_type_to_prompt_selection(monkeypatch):
    from services import ocr_service

    seen = []

    async def fake_once(*args, **kwargs):
        return {"act_number": "СЗ-1", "field_issues": []}

    monkeypatch.setattr(ocr_service, "_prepare_sheet", lambda path: (path, False, {}))
    monkeypatch.setattr(ocr_service, "_encode_image", lambda *a, **k: "")
    monkeypatch.setattr(ocr_service, "assess_image_quality", lambda path, report=None: [])
    monkeypatch.setattr(ocr_service, "_recognize_once", fake_once)
    monkeypatch.setattr(ocr_service, "_region_passes_enabled", lambda: False)
    monkeypatch.setattr(ocr_service, "_get_prompt", lambda act_type=None: seen.append(act_type) or "prompt")

    asyncio.run(ocr_service.recognize("photo.jpg", "service_delta"))

    assert seen == ["service_delta"]


def test_normalize_date_variants():
    from services.ocr_service import _normalize_date

    assert _normalize_date("21.08.2026") == "21.08.2026"
    assert _normalize_date("2026-08-21") == "21.08.2026"
    assert _normalize_date("1.8.26") == "01.08.2026"
    assert _normalize_date("21/08/2026") == "21.08.2026"
    assert _normalize_date("31.02.2026") is None
    assert _normalize_date("21 августа") is None
    assert _normalize_date(None) is None


def test_to_number_handles_russian_formats():
    from services.ocr_service import _to_number

    assert _to_number("1 500,00") == 1500.0
    assert _to_number("1 500 руб.") == 1500.0
    assert _to_number("1.500.00") == 1500.0
    assert _to_number("abc") == "abc"
    assert _to_number(None) is None


def test_postprocess_nulls_bad_date_and_total_with_issue():
    from services.ocr_service import _postprocess

    result = _postprocess({"date": "21 августа", "grand_total": "много", "field_issues": []})

    assert result["date"] is None and result["grand_total"] is None
    assert {i["field"] for i in result["field_issues"]} == {"date", "grand_total"}


def test_postprocess_converts_valid_values():
    from services.ocr_service import _postprocess

    result = _postprocess({"date": "2026-08-21", "grand_total": "1 500,00", "field_issues": []})

    assert result["date"] == "21.08.2026" and result["grand_total"] == 1500.0 and result["field_issues"] == []


def test_normalize_keys_always_returns_schema_keys():
    from services.ocr_service import KEY_ALIASES, _normalize_keys

    out = _normalize_keys({"document_id": "СЗ-1"})

    assert out["act_number"] == "СЗ-1"
    assert set(KEY_ALIASES) <= set(out) and out["client"] is None


def test_bool_parsing_is_consistent_everywhere():
    from router_labeling import _bool_or_none
    from services.ocr_service import _as_bool
    from utils.parsing import as_bool

    for value, expected in [("да", True), ("отсутствует", False), ("null", None), ("", None), (None, None), ("false", False), (1, True)]:
        assert as_bool(value) is expected
        assert _as_bool(value) is expected
        assert _bool_or_none(value) is expected
