import copy

import pytest

from services.validation_service import validate
from services.verification_service import build_verification, same


REFERENCE = {
    "schema": "stroybat_reference_v1",
    "act_number": "СЗ83-1",
    "date": "07.12.2026",
    "client": "ООО Клик",
    "object_number": "137-8104",
    "contract_number": "98-2602-10001",
    "address": "г. Москва, ул. Ленина, д. 15",
    "executor_org": "ООО Подрядчик",
    "grand_total": 150,
    "items": [
        {"code": "УСЛ-01", "name": "Работа", "quantity": 1, "price": 100, "total": 100},
        {"code": "ТМ-01", "name": "Материал", "quantity": 1, "price": 50, "total": 50},
    ],
}


def reading():
    return {
        "act_number": "СЗ83-1",
        "date": "07.12.2026",
        "client": "ООО Клик",
        "object_number": "137-8104",
        "contract_number": "98-2602-10001",
        "address": "г. Москва, ул. Ленина, д. 15",
        "executor_org": "ООО Подрядчик",
        "grand_total": 150,
        "items": [
            {"code": "УСЛ-01", "name": "Работа", "quantity": 1, "price": 100, "total": 150},
            {"code": "ТМ-01", "name": "Материал", "quantity": 1, "price": 0, "total": 0},
        ],
        "back": {"cost_rub": "сто пятьдесят", "cost_kop": "00"},
        "field_issues": [],
        "image_quality_issues": [],
    }


def check(reference=None, recognized=None, mode="on", task_type=2):
    reference = copy.deepcopy(REFERENCE if reference is None else reference)
    recognized = copy.deepcopy(reading() if recognized is None else recognized)
    return build_verification(reference, recognized, recognized, mode, task_type=task_type)["issues"]


def business_issues(reference=None, recognized=None):
    return [issue for issue in check(reference, recognized) if issue["severity"] in ("warning", "error")]


def test_all_header_item_and_document_rules_accept_clean_act():
    issues = check()
    assert [(issue["reason"], issue["severity"]) for issue in issues] == [("tm_included", "info")]
    verification = build_verification(REFERENCE, reading(), reading(), "on", task_type=2)
    result = validate(reading(), 0.9, REFERENCE["act_number"], verification=verification,
                      status_by_severity=True)
    assert result.status == "ACCEPTED"


@pytest.mark.parametrize("task_type,prefix", [(1, "МЗ"), (2, "СЗ"), (3, "РЗ"), (4, "ОЗ")])
def test_act_number_uses_task_type_only_for_comparison(task_type, prefix):
    expected = f"{prefix}83-1"
    assert same("act_number", expected, "83-1", task_type=task_type)
    assert same("act_number", expected, expected, task_type=task_type)
    assert not same("act_number", expected, "СЗ83-1" if prefix != "СЗ" else "РЗ83-1", task_type=task_type)
    assert not same("act_number", expected, "83-2", task_type=task_type)


@pytest.mark.parametrize("field,value,issue_field", [
    ("act_number", "СЗ83-2", "act_number"),
    ("date", "08.12.2026", "date"),
    ("object_number", "137-9999", "object_number"),
    ("contract_number", "98-9999", "contract_number"),
    ("client", "ООО Другой", "client"),
    ("address", "г. Москва, ул. Ленина, д. 16", "address"),
    ("executor_org", "ООО Другой", "executor_org"),
])
def test_each_header_mismatch_is_an_error(field, value, issue_field):
    recognized = reading()
    recognized[field] = value
    assert [(issue["field"], issue["reason"]) for issue in business_issues(recognized=recognized)] == [
        (issue_field, "submitted_mismatch")
    ]


def test_postal_code_is_ignored_only_for_address_comparison():
    reference = {**REFERENCE, "address": "105000, г. Москва, ул. Ленина, д. 15"}
    assert business_issues(reference=reference) == []
    recognized = reading()
    recognized["address"] = "105000, г. Москва, ул. Ленина, д. 16"
    assert [issue["reason"] for issue in business_issues(recognized=recognized)] == ["submitted_mismatch"]


@pytest.mark.parametrize("index,field,value,issue_field", [
    (0, "name", "Другая работа", "items[0].name"),
    (0, "quantity", 2, "items[0].quantity"),
    (0, "price", 90, "items[0].price"),
    (0, "total", 90, "items[0].total"),
])
def test_each_item_cell_is_compared(index, field, value, issue_field):
    recognized = reading()
    recognized["items"][index][field] = value
    mismatches = [issue for issue in business_issues(recognized=recognized)
                  if issue["reason"] == "submitted_mismatch"]
    assert [(issue["field"], issue["reason"]) for issue in mismatches] == [(issue_field, "submitted_mismatch")]


def test_changed_item_code_reports_missing_and_extra_rows():
    recognized = reading()
    recognized["items"][0].update(code="УСЛ-99", name="Совсем другая позиция")
    reasons = [(issue["field"], issue["reason"]) for issue in business_issues(recognized=recognized)]
    assert ("items[0]", "missing_row") in reasons
    assert ("items_extra[0]", "extra_row") in reasons


def test_tm_must_have_zero_price_and_total():
    recognized = reading()
    recognized["items"][1]["price"] = 50
    recognized["items"][1]["total"] = 50
    issues = business_issues(recognized=recognized)
    assert [(issue["field"], issue["reason"]) for issue in issues] == [
        ("items[1].price", "tm_nonzero"), ("items[1].total", "tm_nonzero"),
    ]


def test_tm_included_in_service_is_info_and_grand_total_still_must_match():
    issues = check()
    assert [issue["reason"] for issue in issues] == ["tm_included"]
    recognized = reading()
    recognized["grand_total"] = 151
    recognized["back"]["cost_rub"] = "сто пятьдесят один"
    mismatch = business_issues(recognized=recognized)
    assert [(issue["field"], issue["reason"]) for issue in mismatch] == [("grand_total", "submitted_mismatch")]


def test_amount_in_words_is_compared_with_numeric_grand_total():
    recognized = reading()
    recognized["back"]["cost_rub"] = "сто сорок"
    issues = business_issues(recognized=recognized)
    assert [(issue["field"], issue["reason"]) for issue in issues] == [
        ("back.cost_rub", "amount_words_mismatch")
    ]
    recognized["back"]["cost_rub"] = "не читается"
    assert [issue["reason"] for issue in business_issues(recognized=recognized)] == ["amount_unreadable"]


def test_passport_is_required_only_for_individual_client():
    reference = {**REFERENCE, "client": "ИП Иванов И.И."}
    recognized = reading()
    recognized["client"] = reference["client"]
    issues = business_issues(reference=reference, recognized=recognized)
    assert [(issue["field"], issue["reason"]) for issue in issues] == [
        ("back.passport_series", "passport_missing"),
        ("back.passport_number", "passport_missing"),
    ]
    recognized["back"].update(passport_series="1234", passport_number="567890")
    assert business_issues(reference=reference, recognized=recognized) == []


def test_reference_missing_skips_check_and_returns_warning():
    reference = copy.deepcopy(REFERENCE)
    reference["contract_number"] = None
    reference["items"][0]["name"] = None
    issues = check(reference=reference)
    missing = [(issue["field"], issue["reason"], issue["severity"]) for issue in issues
               if issue["reason"] == "reference_missing"]
    assert missing == [
        ("contract_number", "reference_missing", "warning"),
        ("items[0].name", "reference_missing", "warning"),
    ]
    assert not any(issue["field"] in ("contract_number", "items[0].name")
                   and issue["reason"] == "submitted_mismatch" for issue in issues)


def test_missing_recognized_value_is_warning_not_reference_substitution():
    recognized = reading()
    recognized["client"] = None
    issues = business_issues(recognized=recognized)
    assert [(issue["field"], issue["reason"], issue["severity"]) for issue in issues] == [
        ("client", "submitted_unreadable", "warning")
    ]
    assert recognized["client"] is None


def test_verification_modes_and_statuses_follow_severity():
    recognized = reading()
    off = build_verification(REFERENCE, recognized, recognized, "off", task_type=2)
    assert off is None
    shadow = build_verification(REFERENCE, recognized, recognized, "shadow", task_type=2)
    assert shadow["mode"] == "shadow"
    assert [issue["reason"] for issue in shadow["issues"]] == ["tm_included"]

    warning_result = validate(recognized, 0.9, REFERENCE["act_number"], verification=shadow,
                              status_by_severity=True)
    assert warning_result.status == "ACCEPTED"

    recognized["client"] = None
    on = build_verification(REFERENCE, recognized, recognized, "on", task_type=2)
    pending = validate(recognized, 0.9, REFERENCE["act_number"], verification=on,
                       status_by_severity=True)
    assert pending.status == "PENDING_REVIEW"

    recognized = reading()
    recognized["client"] = "ООО Другой"
    on = build_verification(REFERENCE, recognized, recognized, "on", task_type=2)
    rejected = validate(recognized, 0.9, REFERENCE["act_number"], verification=on,
                        status_by_severity=True)
    assert rejected.status == "REJECTED"
