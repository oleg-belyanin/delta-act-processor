from router_stroybat import _build_issues
from services.validation_service import validate


def _rec(**kw):
    base = {"act_number": "СЗ-1", "date": "01.08.2026", "client": "ООО", "object_number": "1", "address": "М",
            "completed_works": "x", "customer_name": "И", "executor_name": "П", "items": [{"name": "a"}], "grand_total": 1.0}
    base.update(kw)
    return base


def test_one_entry_per_field_for_the_audit_scenario():
    # номер не совпал + ФИО заказчика не читается + блик
    rec = _rec(act_number="СЗ-99", customer_name=None,
               field_issues=[{"field": "customer_name", "reason": "signature_only", "message": "Только подпись"}],
               image_quality_issues=[{"field": "image", "reason": "glare", "message": "Блик"}])
    result = validate(rec, 0.8, "СЗ-1", act_type="service_delta")

    issues = _build_issues(result.recognized_data, result.correction_issues)

    assert len(issues) == 3
    fields = [i["field"] for i in issues]
    assert sorted(fields) == ["act_number", "customer_name", "image"]
    by_field = {i["field"]: i for i in issues}
    assert by_field["act_number"]["severity"] == "error" and by_field["act_number"]["code"] == "submitted_mismatch"
    assert by_field["customer_name"]["code"] == "signature_only"  # конкретное замечание важнее «не распознано»
    assert by_field["image"]["severity"] == "info"
    assert all(set(i) == {"field", "code", "severity", "message"} for i in issues)


def test_clean_result_has_no_issues():
    result = validate(_rec(), 0.9, "СЗ-1", act_type="service_delta")
    assert _build_issues(result.recognized_data, result.correction_issues) == []


def test_low_confidence_issue_has_no_field():
    result = validate(_rec(), 0.2, "СЗ-1", act_type="service_delta", confidence_threshold=0.5)
    issues = _build_issues(result.recognized_data, result.correction_issues)
    assert [i["code"] for i in issues] == ["low_confidence"] and issues[0]["field"] is None


def test_missing_non_required_field_is_a_warning():
    issues = _build_issues(_rec(address=None), [])
    assert issues == [{"field": "address", "code": "required_missing", "severity": "warning",
                       "message": "Адрес не распознан или не читается"}]
