from services.confidence_service import estimate_confidence

FULL = {
    "act_number": "СЗ 13-10005", "date": "21.08.2026", "client": "ИП Орлов", "object_number": "ОБ 1",
    "address": "Москва", "customer_person_name": "Орлов А.П.", "completed_works": "Замена ИП",
    "executor_name": "Сидоров С.С.", "customer_name": "Орлов А.П.",
    "items": [{"name": "a", "price": 500, "quantity": 2, "total": 1000}, {"name": "b", "price": 0, "quantity": 1, "total": 0}],
    "grand_total": 1000, "field_issues": [],
}
AGREED = {"compared": 10, "agreed": 10}


def conf(data, cross=AGREED):
    return estimate_confidence(data, cross)[0]


def test_clean_agreed_result_is_high_but_not_one():
    assert 0.95 <= conf(FULL) < 1.0


def test_confidence_is_not_constant():
    assert conf({**FULL, "act_number": None, "client": None}) < conf(FULL) - 0.25


def test_issue_lowers_only_its_field():
    issue = [{"field": "customer_name", "reason": "unreadable"}]
    low = conf({**FULL, "field_issues": issue})
    assert conf(FULL) - 0.15 < low < conf(FULL)


def test_signature_only_costs_less_than_unreadable():
    sig = conf({**FULL, "customer_name": None, "field_issues": [{"field": "customer_name", "reason": "signature_only"}]})
    miss = conf({**FULL, "customer_name": None})
    assert sig <= miss  # значения нет в обоих случаях — оценка не выше


def test_disagreement_between_passes_lowers_confidence():
    assert conf(FULL, {"compared": 10, "agreed": 4}) < conf(FULL, AGREED)


def test_no_cross_check_is_penalized():
    assert conf(FULL, None) < conf(FULL, AGREED)


def test_arithmetic_mismatch_lowers_confidence():
    bad = {**FULL, "grand_total": 5000}
    assert conf(bad) < conf(FULL)
    bad_row = {**FULL, "items": [{"name": "a", "price": 500, "quantity": 2, "total": 700}], "grand_total": 700}
    assert conf(bad_row) < conf(FULL)


def test_string_numbers_do_not_break_arithmetic():
    data = {**FULL, "items": [{"price": "500,00", "quantity": "2", "total": "1 000"}], "grand_total": "1000"}
    assert conf(data) == conf(FULL)


def test_bad_date_format_lowers_confidence():
    assert conf({**FULL, "date": "2026-08-21"}) < conf(FULL)


def test_wrong_document_is_capped():
    data = {**FULL, "field_issues": [{"field": None, "reason": "wrong_document"}]}
    assert conf(data) <= 0.10


def test_empty_result_is_zero():
    assert conf({}) == 0.0


def test_validate_rejects_below_threshold():
    from services.validation_service import validate

    data = {"act_number": "СЗ-1", "client": "ООО", "date": "01.08.2026", "completed_works": "x"}
    kwargs = dict(recognized=data, act_number="СЗ-1", act_type="service_delta")
    assert validate(confidence=0.4, confidence_threshold=0.0, **kwargs).status == "ACCEPTED"
    assert validate(confidence=0.4, confidence_threshold=0.6, **kwargs).status == "REJECTED"
    assert validate(confidence=0.8, confidence_threshold=0.6, **kwargs).status == "ACCEPTED"
