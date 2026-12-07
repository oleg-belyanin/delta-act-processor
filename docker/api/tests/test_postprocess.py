import asyncio
import json

import pytest

from services.postprocess import canonical_number, clean_items, fix_latin_in_cyrillic, number_core, postprocess, table_checks


@pytest.mark.parametrize("value, expected", [
    ("СЗ 11 - 10001", "СЗ11-10001"),
    ("11-10001", "СЗ11-10001"),          # префикс напечатан на бланке, модель его потеряла
    ("С312-20002", "СЗ12-20002"),        # «З» прочитана как цифра 3
    ("C3 11-10003", "СЗ11-10003"),       # латиница в префиксе
    ("СЗ-13-30003", "СЗ13-30003"),
    ("РЗ 12-345", "РЗ12-345"),           # чужой для типа, но допустимый префикс не подменяется
    ("СЗ 8d: 997210", "СЗ 8d: 997210"),  # не похоже на номер — не трогаем
    ("997210", "997210"),                # одна группа цифр — не делим наугад
    ("В1-73451", "В1-73451"),            # неизвестный префикс — не трогаем
    (None, None),
])
def test_canonical_act_number(value, expected):
    assert canonical_number(value, {"СЗ", "РЗ"}, "СЗ") == expected


def test_canonical_object_number():
    assert canonical_number("120-3000", {"ОБ"}, "ОБ") == "ОБ120-3000"
    assert canonical_number("Об 55-5555", {"ОБ"}, "ОБ") == "ОБ55-5555"
    assert canonical_number("ОБ ММ - 1111", {"ОБ"}, "ОБ") == "ОБ ММ - 1111"


def test_act_number_without_known_type_gets_no_prefix():
    result = postprocess({"act_number": "11-10001", "field_issues": []})
    assert result["act_number"] == "11-10001"


def test_form15_numbers_are_left_without_printed_prefixes():
    result = postprocess({"act_number": "83-65769", "object_number": "137-8104", "field_issues": []}, "service_order")

    assert result["act_number"] == "83-65769" and result["object_number"] == "137-8104"
    assert "raw_values" not in result


def test_item_code_latin_lookalikes_become_cyrillic():
    from services.postprocess import fix_item_code

    assert fix_item_code("TM-00005") == "ТМ-00005"         # латинские T и M
    assert fix_item_code("ТМ-00005") == "ТМ-00005"
    assert fix_item_code("усл-01-01") == "усл-01-01"        # регистр с бланка не трогаем
    assert fix_item_code("CR123A") == "CR123A"              # не код вида «буквы-цифры»: марка элемента питания
    assert fix_item_code(None) is None


def test_postprocess_fixes_codes_and_keeps_raw_items():
    items = [{"code": "TM-00005", "name": "CR123A", "quantity": 1, "price": 0, "total": 0}]
    result = postprocess({"items": items, "grand_total": 0, "field_issues": []}, "service_order")

    assert result["items"][0]["code"] == "ТМ-00005"
    assert result["raw_values"]["items"][0]["code"] == "TM-00005"


def test_postprocess_without_changes_adds_no_raw_values():
    result = postprocess({"act_number": "СЗ11-10001", "client": "ООО Клик", "field_issues": []}, "service_delta")
    assert "raw_values" not in result


def test_number_core():
    assert number_core("СЗ 11 - 10001") == number_core("11-10001") == number_core("С311-10001") == "1110001"


def test_clean_items_drops_blank_lines_and_total_row():
    items = [
        {"code": "ТМ-1", "name": "ИП 212-45", "price": 0, "quantity": 1, "total": 0},
        {"code": None, "name": None, "price": None, "quantity": None, "total": None},
        {"code": None, "name": "ИТОГО:", "price": None, "quantity": None, "total": 500},
        {"code": None, "name": None, "price": None, "quantity": None, "total": 500},
    ]
    kept, issues = clean_items(items, 500)

    assert kept == items[:1]
    assert issues == []


def test_clean_items_keeps_row_with_only_total_if_not_equal_to_grand_total():
    items = [{"name": None, "code": None, "total": 300}]
    kept, _ = clean_items(items, 500)
    assert kept == items


def test_clean_items_drops_consecutive_duplicate_with_issue():
    row = {"code": "ТМ-02-11", "name": "Установка датчика", "unit": "шт", "price": 500, "quantity": 1, "total": 500}
    kept, issues = clean_items([row, dict(row)], 500)

    assert kept == [row]
    assert [(i["field"], i["reason"]) for i in issues] == [("items", "ambiguous")]


def test_clean_items_keeps_non_consecutive_same_rows():
    a = {"code": "1", "name": "Выезд", "total": 100}
    b = {"code": "2", "name": "Датчик", "total": 200}
    kept, issues = clean_items([a, b, dict(a)], 400)
    assert len(kept) == 3 and issues == []


def test_ocr_postprocess_normalizes_both_dates_and_comma_money():
    from services.ocr_service import _postprocess

    result = _postprocess({"date": "7.11.26", "contract_date": "03 09 2026", "grand_total": "1193,51", "field_issues": []})

    assert result["date"] == "07.11.2026" and result["contract_date"] == "03.09.2026"
    assert result["grand_total"] == 1193.51


def test_ocr_postprocess_reports_unreadable_contract_date():
    from services.ocr_service import _postprocess

    result = _postprocess({"contract_date": "3.9.", "field_issues": []})

    assert result["contract_date"] is None
    assert [i["field"] for i in result["field_issues"]] == ["contract_date"]


def test_fix_latin_in_cyrillic():
    assert fix_latin_in_cyrillic("Орлoв Aндрей") == "Орлов Андрей"
    assert fix_latin_in_cyrillic("Датчик Bolid C2000") == "Датчик Bolid C2000"
    assert fix_latin_in_cyrillic(None) is None


def test_table_checks():
    data = {"items": [{"price": 500, "quantity": 2, "total": 1000}, {"price": 100, "quantity": 1, "total": 150}], "grand_total": 1150}
    checks = table_checks(data)
    assert checks["rows_bad"] == [2] and checks["total_check"] == "ok"

    assert table_checks({"items": [{"total": 100}], "grand_total": 0})["total_check"] == "mismatch"
    assert table_checks({"items": [{"total": None}], "grand_total": 100})["total_check"] == "unknown"
    assert table_checks({"items": [{"total": 100}], "grand_total": None})["total_check"] == "unknown"


VALID = {"act_number": "СЗ11-10001", "client": "ООО Клик", "date": "01.08.2026", "completed_works": "Замена ИП"}


def test_submitted_number_matches_by_digits():
    from services.validation_service import validate

    for read in ("11-10001", "СЗ 11 - 10001", "С311-10001"):
        result = validate({**VALID, "act_number": read}, 0.9, "СЗ11-10001", act_type="service_delta")
        assert result.status == "ACCEPTED", read


def test_submitted_number_mismatch_still_detected():
    from services.validation_service import validate

    result = validate({**VALID, "act_number": "СЗ11-10002"}, 0.9, "СЗ11-10001", act_type="service_delta")
    assert result.status == "REJECTED"
    assert any(i["reason"] == "submitted_mismatch" for i in result.comparison_issues)

    result = validate({**VALID, "act_number": "РЗ11-10001"}, 0.9, "СЗ11-10001", act_type="service_delta")
    assert result.status == "REJECTED"


def test_items_total_mismatch_is_a_warning():
    from services.validation_service import validate

    data = {**VALID, "items": [{"name": "a", "total": 0}, {"name": "b", "total": 100}], "grand_total": 0}
    result = validate(data, 0.9, "СЗ11-10001", act_type="service_delta", manual_review_enabled=True)

    assert result.status == "PENDING_REVIEW"
    issue = next(i for i in result.correction_issues if i["reason"] == "items_total_mismatch")
    assert issue["field"] == "grand_total" and issue["severity"] == "warning"
    assert "100" in issue["message"]


def test_row_arithmetic_issue_lists_rows():
    from services.validation_service import validate

    data = {**VALID, "items": [{"name": "a", "price": 500, "quantity": 2, "total": 900}], "grand_total": 900}
    result = validate(data, 0.9, "СЗ11-10001", act_type="service_delta")

    issue = next(i for i in result.correction_issues if i["reason"] == "row_arithmetic")
    assert issue["field"] == "items" and "1" in issue["message"]


def test_consistent_table_adds_no_issues():
    from services.validation_service import validate

    data = {**VALID, "items": [{"name": "a", "price": 500, "quantity": 2, "total": 1000}], "grand_total": 1000}
    assert validate(data, 0.9, "СЗ11-10001", act_type="service_delta").status == "ACCEPTED"


def test_invalid_json_retry_adds_strict_instruction(monkeypatch):
    from services import ocr_service

    prompts = []
    answers = iter(["{\"act_number\": \"СЗ1\",", json.dumps({"act_number": "СЗ1-2"})])

    async def fake_call(prompt, *args, **kwargs):
        prompts.append(prompt)
        return next(answers)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(ocr_service, "_call_openai_compatible", fake_call)
    monkeypatch.setattr(ocr_service, "_recognize_attempts", lambda: 2)
    monkeypatch.setattr(ocr_service.asyncio, "sleep", no_sleep)

    result = asyncio.run(ocr_service._recognize_once("PROMPT", "", "x.jpg", "http://m", "m", "openai", 100))

    assert result["act_number"] == "СЗ1-2"
    assert prompts == ["PROMPT", "PROMPT" + ocr_service.JSON_RETRY_SUFFIX]


def test_region_pass_without_prefix_is_not_a_conflict():
    from services.ocr_service import _merge_region

    merged = _merge_region({"act_number": "СЗ 11-10001", "field_issues": []}, {"act_number": "11-10001"}, ["act_number"])

    assert merged["field_issues"] == []
    assert merged["act_number"] == "СЗ 11-10001"
