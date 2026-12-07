from functools import partial

from services.verification_service import (
    FULL_CONFIG,
    VerifyConfig,
    blind_contradicts,
    confusable,
    default_config,
    match_rows,
    normalize_reference,
    same,
)
from services.verification_service import verify as _verify

verify = partial(_verify, config=FULL_CONFIG)  # все поля, как в исследовании; набор по умолчанию проверяется ниже

REFERENCE = {
    "act_number": "СЗ76-90001",
    "date": "13.05.2026",
    "client": "ООО «Клик»",
    "object_number": "ОБ137-3000",
    "address": "г. Мытищи, снт. Ромашка, д. 11",
    "executor_name": "Кузнецова Н.П.",
    "grand_total": 1680,
    "items": [{"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1, "price": 1680, "total": 1680}],
}


def reading(**changes):
    data = {
        "act_number": "СЗ76-90001", "date": "13.05.2026", "client": "ООО Клик", "object_number": "ОБ137-3000",
        "address": "г. Мытищи, снт Ромашка, д. 11", "executor_name": "Кузнецова Н.П.", "grand_total": 1680,
        "sheet_rows": [{"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1, "price": 1680, "total": 1680}],
    }
    data.update(changes)
    return data


def reasons(issues):
    return sorted((i["field"], i["reason"]) for i in issues)


def test_clean_act_has_no_issues():
    ref = normalize_reference(REFERENCE)
    assert verify(ref, reading(), reading()) == []


def test_no_reference_or_empty_reference_means_no_check():
    assert verify(None, reading()) == []
    assert normalize_reference({}) is None
    assert normalize_reference("не объект") is None
    assert verify(normalize_reference({"client": ""}), reading()) == []


def test_legacy_stroybat_data_keeps_working():
    ref = normalize_reference({"act_number": "СЗ12-20001", "client": "ООО Клик", "address": "ул. Ленина, д. 15",
                               "engineer_name": "Иванов И.И.", "expected_works": "Замена блока питания"})
    assert ref == {"act_number": "СЗ12-20001", "client": "ООО Клик", "address": "ул. Ленина, д. 15",
                   "executor_name": "Иванов И.И."}
    issues = verify(ref, {"act_number": "СЗ12-20001", "client": "ООО Клик", "address": "ул. Ленина, д. 15",
                          "executor_name": "Петров И.И."})
    assert reasons(issues) == [("executor_name", "submitted_mismatch")]


def test_iso_date_in_reference_is_normalized():
    assert normalize_reference({"date": "2026-05-13"})["date"] == "13.05.2026"


def test_strict_text_catches_one_letter():
    ref = normalize_reference({"executor_name": "Дианов А.А."})
    assert reasons(verify(ref, {"executor_name": "Дианэв А.А."})) == [("executor_name", "submitted_mismatch")]
    assert verify(ref, {"executor_name": "дианов а.а"}) == []


def test_digit_errors_are_errors():
    ref = normalize_reference(REFERENCE)
    issues = verify(ref, reading(act_number="СЗ76-90002", address="г. Мытищи, снт Ромашка, д. 12"), reading())
    assert reasons(issues) == [("act_number", "submitted_mismatch"), ("address", "submitted_mismatch")]


def test_four_seven_confusion_is_warning_with_both_values():
    ref = normalize_reference(REFERENCE)
    [issue] = verify(ref, reading(act_number="СЗ46-90001"), reading())
    assert issue["reason"] == "confusable_digits" and issue["severity"] == "warning"
    assert issue["expected_value"] == "СЗ76-90001" and issue["recognized_value"] == "СЗ46-90001"
    assert confusable("date", "17.05.2026", "14.05.2026")
    assert not confusable("date", "13.05.2026", "14.05.2026")
    assert not confusable("client", "7", "4")


def test_date_off_by_one_day_is_error():
    ref = normalize_reference(REFERENCE)
    assert reasons(verify(ref, reading(date="14.05.2026"))) == [("date", "submitted_mismatch")]


def test_unreadable_field_is_flagged():
    ref = normalize_reference(REFERENCE)
    [issue] = verify(ref, reading(client=None))
    assert issue["reason"] == "submitted_unreadable" and issue["severity"] == "warning"


def test_sycophancy_caught_by_blind_reading():
    # со справочником прочитано как в заявке, но без справочника на бланке другой дом и другое количество
    ref = normalize_reference(REFERENCE)
    blind = reading(address="г. Мытищи, снт Ромашка, д. 5",
                    sheet_rows=[{"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 3, "price": 1680, "total": 1680}])
    issues = verify(ref, reading(), blind)
    assert reasons(issues) == [("address", "blind_disagreement"), ("items[0].quantity", "blind_disagreement")]
    assert all(i["severity"] == "warning" and i["blind_value"] is not None for i in issues)


def test_blind_guard_ignores_numbers_and_date():
    # номера и дату без справочника читают хуже, чем со справочником, поэтому предохранитель их не трогает
    assert not blind_contradicts("act_number", "СЗ76-90001", "СЗ76-90041")
    assert not blind_contradicts("date", "13.05.2026", "17.05.2026")
    assert blind_contradicts("executor_name", "Кузнецова Н.П.", "Петров С.П.")
    assert not blind_contradicts("executor_name", "Кузнецова Н.П.", "Кузнецова Н.")
    assert not blind_contradicts("address", "д. 11", None)


def test_quantity_and_price_compare_as_numbers():
    assert same("quantity", 2, "2,0") and same("price", "1 680", 1680.0)
    assert not same("quantity", 1, 2)


def test_missing_and_extra_rows():
    ref = normalize_reference({**REFERENCE, "grand_total": None, "items": [
        {"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1},
        {"code": "УСЛ-05-01", "name": "Выезд специалиста", "quantity": 1},
    ]})
    hinted = reading(sheet_rows=[
        {"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1, "price": 1680, "total": 1680},
        {"code": "УСЛ-09-99", "name": "Монтаж кабеля", "quantity": 2, "price": 300, "total": 600},
    ])
    issues = verify(ref, hinted, hinted)
    assert reasons(issues) == [("items[1]", "missing_row"), ("items_extra[0]", "extra_row")]
    assert all(i["severity"] == "error" for i in issues)


def test_row_without_reference_items_is_not_checked():
    ref = normalize_reference({"client": "ООО Клик"})
    assert verify(ref, reading(client="ООО Клик", sheet_rows=[{"code": "X", "name": "Лишнее"}])) == []


def test_match_rows_by_code_digits_then_name():
    expected = [{"code": "УСЛ-02-23", "name": "Замена батарейки"}, {"code": None, "name": "Выезд специалиста"}]
    actual = [{"code": "02-23", "name": "Замена батарейки"}, {"code": "", "name": "выезд специалиста"}]
    found, rest = match_rows(expected, actual)
    assert set(found) == {0, 1} and rest == []


def test_default_config_follows_mvp_requirements():
    # группа A сверяется по значению, исполнитель и наименования услуг — только наличие
    cfg = default_config()
    assert "executor_name" not in cfg.header_fields and "name" not in cfg.item_fields
    ref = normalize_reference(REFERENCE)
    other = reading(executor_name="Петров С.П.",
                    sheet_rows=[{"code": "УСЛ-02-23", "name": "Что-то другое", "quantity": 1, "price": 1680, "total": 1680}])
    assert _verify(ref, other, other) == []
    assert reasons(_verify(ref, other, other, config=FULL_CONFIG)) == [("executor_name", "submitted_mismatch"),
                                                                         ("items[0].name", "submitted_mismatch")]


def test_number_prefix_is_ignored_digits_decide():
    ref = normalize_reference({"act_number": "76-90001", "object_number": "137-3000"})
    assert _verify(ref, {"act_number": "СЗ76-90001", "object_number": "ОБ137-3000"}) == []
    assert _verify(ref, {"act_number": "РЗ76-90001", "object_number": "137-3000"}) == []
    assert reasons(_verify(ref, {"act_number": "СЗ76-90002", "object_number": "137-3000"})) == [("act_number", "submitted_mismatch")]


def test_text_similarity_threshold_is_configurable_and_strict_by_default():
    ref = normalize_reference({"client": "ООО Клик", "address": "г. Мытищи, д. 11"})
    read = {"client": "ООО Клин", "address": "г. Мытищи, д. 11"}
    assert reasons(_verify(ref, read)) == [("client", "submitted_mismatch")]
    assert _verify(ref, read, config=VerifyConfig(text_similarity=0.85)) == []
    # цифры адреса допуск не прощает
    assert reasons(_verify(ref, {"client": "ООО Клик", "address": "г. Мытищи, д. 12"},
                           config=VerifyConfig(text_similarity=0.5))) == [("address", "submitted_mismatch")]
