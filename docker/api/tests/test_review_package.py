"""Книга проверки эталонов Формы-15: подсказки, сборка пакета и перенос отметок в разметку (scripts/stage1_review_*)."""
import json
import sys
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import stage1_review_apply as apply_mod  # noqa: E402
import stage1_review_package as package  # noqa: E402
from services import form_schema  # noqa: E402
from stage1_review_hints import CHECK, OK, build_hints, names_compatible, words_to_number  # noqa: E402

TARGET = {
    "schema_version": form_schema.SCHEMA_VERSION, **form_schema.FORM_DEFAULTS,
    "act_number": "83-10001", "contract_number": "98-2602-10001", "contract_date": "03.09.2026", "city": "Москва",
    "date": "01.08.2026", "client": "ИП Васильев Олег Игнатьевич", "object_number": "100-1000", "contact_phone": None,
    "address": "г. Москва, ул. Ленина, д. 15", "customer_person_name": None, "executor_org": "ООО «Пример»",
    "executor_person_name": "Петров П.П.",
    "items": [{"code": "ТМ-00005", "name": "CR123A", "unit": "шт", "price": 0, "quantity": 1, "total": 0},
              {"code": "УСЛ-02-23", "name": "Замена бат.", "unit": "шт", "price": 160, "quantity": 1, "total": 160}],
    "grand_total": 160, "executor_name": "Петров П.П.", "executor_signature_present": True,
    "customer_name": "Васильев О.И.", "customer_signature_present": True, "stamp_present": True,
    "field_issues": [{"field": "act_number", "reason": "ambiguous", "observed_fragment": "83-10001", "message": "исправлено поверх"},
                     {"field": "address", "reason": "ambiguous", "observed_fragment": None, "message": "номер дома неуверенно"}],
}
BACK = {"order_number": "83-10001", "order_date": "01.08.2026", "act_date": "01.08.2026", "contract_number": "98-2602-10001",
        "contract_date": "03.09.2026", "client": "ИП Васильев О.И.", "executor_org": "ООО «Пример»",
        "cost_rub": "сто шестьдесят", "cost_kop": "00", "executor_name": "Петров П.П.", "customer_name": "Васильев О.И."}
BACK_TARGET = {
    "schema_version": form_schema.BACK_SCHEMA_VERSION, **form_schema.BACK_FORM_DEFAULTS,
    **{k: None for k in form_schema.BACK_TARGET_FIELDS}, **BACK,
    "defects_detected": False, "warranty": False, "executor_signature_present": True, "customer_signature_present": True,
    "terms_contract_number": "98-2602-10001", "terms_contract_date": "03.09.2026", "terms_customer_name": "Васильев О.И.",
    "terms_customer_signature_present": True, "stamp_present": False, "field_issues": [],
}


def test_review_fields_cover_the_schema():
    keys = [k for k, _, _ in package.HEAD_FIELDS + package.TAIL_FIELDS]
    assert sorted(keys + ["items"]) == sorted(form_schema.TARGET_FIELDS)
    assert [k for k, _, _ in package.BACK_FIELDS] == form_schema.BACK_TARGET_FIELDS


@pytest.mark.parametrize("text,number", [
    ("сто шестьдесят", 160), ("одна тысяча сто девяносто три", 1193), ("Две тысячи сто тридцать", 2130),
    ("четыреста", 400), ("тысяча", 1000), ("сто рублей", 100), ("абракадабра", None), ("", None), (None, None),
])
def test_words_to_number(text, number):
    assert words_to_number(text) == number


def test_names_with_initials_are_compatible():
    assert names_compatible("ИП Сидорова Анна Петровна", "ИП Сидорова А.П.")
    assert names_compatible("ООО «Альфа-системы»", "ООО «Альфа системы»")
    assert not names_compatible("Морозов А.У.", "Морозов А.Д.")
    assert not names_compatible("ИП Белов Иван Николаевич", "ИП Белых И.Н.")


def test_hints_agreement_with_back_lowers_doubt_but_keeps_unconfirmed_ones():
    hints = build_hints(TARGET, BACK)

    assert hints["act_number"]["status"] == OK and "совпало" in hints["act_number"]["text"]  # сомнение снято оборотом
    assert hints["address"]["status"] == CHECK                                               # на обороте адреса нет
    assert hints["grand_total"]["status"] == OK
    assert hints["client"]["status"] == OK


def test_hints_flag_mismatch_with_back_and_broken_arithmetic():
    target = {**TARGET, "grand_total": 400, "field_issues": []}
    hints = build_hints(target, {**BACK, "order_number": "83-10007", "contract_date": "03.09.2025"})

    assert hints["act_number"]["status"] == CHECK and "83-10007" in hints["act_number"]["text"]
    assert hints["contract_date"]["status"] == CHECK
    assert hints["grand_total"]["status"] == CHECK


def test_partial_reading_stays_flagged_even_if_back_agrees():
    target = {**TARGET, "field_issues": [{"field": "contract_number", "reason": "partial", "message": "посчитайте знаки"}]}
    assert build_hints(target, BACK)["contract_number"]["status"] == CHECK


# ── круг: пакет -> отметки -> разметка ─────────────────────────────────────────────────────────

@pytest.fixture
def stage(tmp_path):
    from PIL import Image

    root = tmp_path / "stage"
    for folder in ("labels", "labels_back", "acts_train", "acts_form15_back", "eval"):
        (root / folder).mkdir(parents=True)
    for name in ("041", "042"):
        Image.new("RGB", (210, 297), "white").save(root / "acts_train" / f"{name}.jpg")
        Image.new("RGB", (210, 297), "white").save(root / "acts_form15_back" / f"{name}.jpg")
        label = {"image": f"../acts_train/{name}.jpg", "target": json.loads(json.dumps(TARGET)),
                 "meta": {"status": "draft", "verified_by_human": False, "used_for_training": False, "group": "8310001"}}
        (root / "labels" / f"{name}.json").write_text(json.dumps(label, ensure_ascii=False), encoding="utf-8")
    old = {"image": "../acts_train/001.jpg", "target": {"schema_version": "form13_service_dk_delta_v2"}, "meta": {"status": "final"}}
    (root / "labels" / "001.json").write_text(json.dumps(old), encoding="utf-8")
    back_label = {"image": "../acts_form15_back/041.jpg", "target": json.loads(json.dumps(BACK_TARGET)),
                  "meta": {"status": "draft", "verified_by_human": False, "used_for_training": False, "group": "8310001"}}
    (root / "labels_back" / "041.json").write_text(json.dumps(back_label, ensure_ascii=False), encoding="utf-8")
    return root


def _fill(book: Path, sheet: str, verdicts: dict, fixes: dict | None = None, extra_row: dict | None = None,
          item_fix: dict | None = None) -> None:
    """Проставляет отметки по ключам из скрытого столбца J (как это делает проверяющий в Excel)."""
    wb = openpyxl.load_workbook(book)
    ws = wb[sheet]
    for row in range(1, ws.max_row + 1):
        key = ws.cell(row, 10).value
        if not key or key not in verdicts:
            continue
        column = 8 if key.startswith("items") else 4
        ws.cell(row, column, verdicts[key])
        if fixes and key in fixes:
            ws.cell(row, 5, fixes[key])
        if item_fix and key in item_fix:
            for col, (name, _, _) in enumerate(package.ITEM_COLS, 2):
                if name in item_fix[key]:
                    ws.cell(row + 1, col, item_fix[key][name])
    if extra_row:
        row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "+ пропущенная строка")
        for col, (name, _, _) in enumerate(package.ITEM_COLS, 2):
            ws.cell(row, col, extra_row.get(name))
    wb.save(book)


def _all_yes_back() -> dict:
    return {package.BACK_PREFIX + k: "да" for k, _, _ in package.BACK_FIELDS}


def _all_yes() -> dict:
    keys = [k for k, _, _ in package.HEAD_FIELDS + package.TAIL_FIELDS] + ["items[1]", "items[2]", "items_count"]
    return {k: "да" for k in keys}


def test_package_has_sheet_per_form15_act_with_hints_and_photos(stage, tmp_path):
    out = tmp_path / "pkg"
    result = package.build_package(out, stage)

    assert result["acts"] == 2  # разметка Формы-13 в книгу не попадает
    wb = openpyxl.load_workbook(out / package.XLSX_NAME)
    assert wb.sheetnames == ["Инструкция", "Сводка", "041", "042"]
    ws = wb["041"]
    keys = [ws.cell(r, 10).value for r in range(1, ws.max_row + 1) if ws.cell(r, 10).value]
    assert keys.count("items_count") == 1 and "items[2]" in keys and "contract_number" in keys
    hints = {ws.cell(r, 10).value: ws.cell(r, 9).value for r in range(1, ws.max_row + 1) if ws.cell(r, 10).value}
    assert hints["address"].startswith("⚠") and "совпало с оборотом" in hints["act_number"]
    assert ws["K5"].value == 1 and wb["042"]["K5"].value == 2   # у 042 нет оборота — оба сомнения остаются
    assert [k for k in keys if k.startswith("back.")] == [package.BACK_PREFIX + k for k in form_schema.BACK_TARGET_FIELDS]
    assert not any(k.startswith("back.") for k in [wb["042"].cell(r, 10).value or "" for r in range(1, wb["042"].max_row + 1)])
    assert hints["back.order_number"] == "совпало с лицевой (заказ-наряд №)"
    assert len(ws._images) == 1
    assert sorted(p.name for p in (out / "photos").iterdir()) == ["041.jpg", "041_оборот.jpg", "042.jpg", "042_оборот.jpg"]
    assert ws["B6"].number_format == "@"                         # номера и коды — текст, Excel не сделает из них дату


def test_apply_finalizes_only_fully_checked_acts(stage, tmp_path):
    out = tmp_path / "pkg"
    package.build_package(out, stage)
    book = out / package.XLSX_NAME
    verdicts = {**_all_yes(), "act_number": "нет", "address": "не читается", "contact_phone": "нет", "items[2]": "нет",
                "items_count": "нет", "date": "нет"}
    _fill(book, "041", verdicts, fixes={"act_number": "83-10007", "contact_phone": "8 916 000-00-00", "date": "2.8.26"},
          item_fix={"items[2]": {"price": "170", "total": "170"}},
          extra_row={"code": "усл-01-01", "name": "Выезд", "unit": "усл", "price": "0", "quantity": "1", "total": "0"})
    _fill(book, "042", {"act_number": "да"})   # проверка начата, но не закончена

    dry = apply_mod.apply_review_file(book, stage, dry_run=True)
    assert dry["041"]["state"] == "final" and "_backup" not in dry
    assert json.loads((stage / "labels" / "041.json").read_text(encoding="utf-8"))["meta"]["status"] == "draft"

    report = apply_mod.apply_review_file(book, stage, today="2026-11-14")

    assert report["041"] == {"state": "final", "confirmed": 15, "fixed": 6, "cleared": 1}
    assert report["042"]["state"] == "todo" and report["042"]["left"] == 20
    assert "001" not in report
    done = json.loads((stage / "labels" / "041.json").read_text(encoding="utf-8"))
    target, meta = done["target"], done["meta"]
    assert target["act_number"] == "83-10007" and target["date"] == "02.08.2026"
    assert target["address"] is None and target["contact_phone"] == "8 916 000-00-00"
    assert target["items"][1]["price"] == 170 and target["items"][1]["total"] == 170 and len(target["items"]) == 3
    assert target["items"][2] == {"code": "усл-01-01", "name": "Выезд", "unit": "усл", "price": 0, "quantity": 1, "total": 0}
    assert [(i["field"], i["reason"]) for i in target["field_issues"]] == [("address", "unreadable")]
    assert meta["status"] == "final" and meta["verified_by_human"] is True and meta["group"] == "8310007"
    untouched = json.loads((stage / "labels" / "042.json").read_text(encoding="utf-8"))
    assert untouched["meta"]["status"] == "draft" and untouched["target"]["act_number"] == "83-10001"
    backup = Path(report["_backup"])
    assert json.loads((backup / "041.json").read_text(encoding="utf-8"))["target"]["act_number"] == "83-10001"


def test_apply_blocks_what_cannot_be_resolved(stage, tmp_path):
    out = tmp_path / "pkg"
    package.build_package(out, stage)
    book = out / package.XLSX_NAME
    _fill(book, "041", {**_all_yes(), "items[1]": "не читается"})
    _fill(book, "042", {**_all_yes(), "date": "нет"}, fixes={"date": "вчера"})

    report = apply_mod.apply_review_file(book, stage)

    assert report["041"]["state"] == "blocked" and "строка 1" in report["041"]["why"]
    assert report["042"]["state"] == "blocked" and "дата" in report["042"]["why"]
    assert "_backup" not in report
    assert json.loads((stage / "labels" / "041.json").read_text(encoding="utf-8"))["meta"]["status"] == "draft"


def test_apply_removes_extra_row_and_clears_with_word_pusto(stage, tmp_path):
    out = tmp_path / "pkg"
    package.build_package(out, stage)
    book = out / package.XLSX_NAME
    _fill(book, "041", {**_all_yes(), "items[1]": "нет", "items_count": "нет", "city": "нет"}, fixes={"city": "пусто"},
          item_fix={"items[1]": {"name": "удалить"}})

    report = apply_mod.apply_review_file(book, stage)

    target = json.loads((stage / "labels" / "041.json").read_text(encoding="utf-8"))["target"]
    assert report["041"]["state"] == "final"
    assert [it["code"] for it in target["items"]] == ["УСЛ-02-23"] and target["city"] is None


# ── оборот листа ────────────────────────────────────────────────────────────────────────────────

from stage1_review_hints import build_back_hints, cost_value  # noqa: E402


@pytest.mark.parametrize("rub,kop,value", [
    ("160", None, 160), ("сто шестьдесят", "00", 160), ("одна тысяча сто девяносто три", "51", 1193.51),
    ("1 193,51", None, 1193.51), (None, None, None), ("абракадабра", None, None),
])
def test_cost_value(rub, kop, value):
    assert cost_value(rub, kop) == value


def test_back_hints_compare_with_front_and_inside_the_back():
    hints = build_back_hints(BACK_TARGET, TARGET)
    assert hints["order_number"]["status"] == OK and hints["cost_rub"]["status"] == OK
    assert hints["terms_contract_number"]["status"] == OK and hints["client"]["status"] == OK

    back = {**BACK_TARGET, "order_number": "83-10007", "cost_rub": "двести", "terms_contract_date": "03.09.2025",
            "defects_detected": False, "defects_text": "заменить",
            "field_issues": [{"field": "terms_customer_name", "reason": "ambiguous", "message": "взято из блока «принял»"}]}
    hints = build_back_hints(back, TARGET)
    assert hints["order_number"]["status"] == CHECK and "83-10001" in hints["order_number"]["text"]
    assert hints["cost_rub"]["status"] == CHECK and "160" in hints["cost_rub"]["text"]
    assert hints["terms_contract_date"]["status"] == CHECK
    assert hints["defects_detected"]["status"] == CHECK
    # значение ФИО скопировано из соседнего блока: совпадение не доказательство, остаётся пометка
    assert hints["terms_customer_name"]["status"] == CHECK and "взято из блока" in hints["terms_customer_name"]["text"]


def test_back_hints_without_front_only_show_own_marks():
    back = {**BACK_TARGET, "field_issues": [{"field": "passport_number", "reason": "ambiguous", "message": "неуверенно"}]}
    hints = build_back_hints(back, None)
    assert hints["passport_number"]["status"] == CHECK
    assert "order_number" not in hints and "cost_rub" not in hints


def test_apply_finalizes_each_side_separately_and_keeps_groups_together(stage, tmp_path):
    out = tmp_path / "pkg"
    package.build_package(out, stage)
    book = out / package.XLSX_NAME
    back_keys = _all_yes_back()
    back_keys[package.BACK_PREFIX + "cost_rub"] = "нет"
    back_keys[package.BACK_PREFIX + "passport_number"] = "не читается"
    _fill(book, "041", {**_all_yes(), "act_number": "нет", **back_keys},
          fixes={"act_number": "83-10007", package.BACK_PREFIX + "cost_rub": "двести"})

    report = apply_mod.apply_review_file(book, stage, today="2026-11-17")

    assert report["041"]["state"] == "final"
    assert report["041/оборот"] == {"state": "final", "confirmed": len(package.BACK_FIELDS) - 2, "fixed": 1, "cleared": 1}
    assert "042/оборот" not in report                       # у 042 в книге нет оборота
    back = json.loads((stage / "labels_back" / "041.json").read_text(encoding="utf-8"))
    assert back["target"]["cost_rub"] == "двести" and back["target"]["passport_number"] is None
    assert [(i["field"], i["reason"]) for i in back["target"]["field_issues"]] == [("passport_number", "unreadable")]
    assert back["meta"]["status"] == "final" and back["meta"]["verified_by_human"] is True
    assert back["meta"]["group"] == "8310007"               # номер заказ-наряда на лицевой исправлен — группа обеих сторон та же
    front = json.loads((stage / "labels" / "041.json").read_text(encoding="utf-8"))
    assert front["meta"]["group"] == "8310007"
    assert Path(report["_backup_back"]).name.startswith("labels_back_backup_")
    assert json.loads((Path(report["_backup_back"]) / "041.json").read_text(encoding="utf-8"))["meta"]["status"] == "draft"


def test_apply_leaves_back_draft_when_only_front_is_checked(stage, tmp_path):
    out = tmp_path / "pkg"
    package.build_package(out, stage)
    book = out / package.XLSX_NAME
    _fill(book, "041", {**_all_yes(), package.BACK_PREFIX + "order_number": "да"})

    report = apply_mod.apply_review_file(book, stage)

    assert report["041"]["state"] == "final"
    assert report["041/оборот"]["state"] == "todo" and report["041/оборот"]["left"] == len(package.BACK_FIELDS) - 1
    back = json.loads((stage / "labels_back" / "041.json").read_text(encoding="utf-8"))
    assert back["meta"]["status"] == "draft"


def test_rebuild_keeps_old_book_and_carries_reviewer_marks(stage, tmp_path):
    out = tmp_path / "pkg"
    package.build_package(out, stage)
    book = out / package.XLSX_NAME
    _fill(book, "041", {"act_number": "да", "date": "нет", "items[1]": "да", "items_count": "да"}, fixes={"date": "2.8.26"})

    result = package.build_package(out, stage)

    assert result["carried"] == 4
    assert (out / "Проверка_эталонов_Форма-15_до_оборота.xlsx").exists()
    review = apply_mod.read_review(book)["041"]
    assert review["fields"]["act_number"]["verdict"] == "да"
    assert review["fields"]["date"] == {"verdict": "нет", "shown": "01.08.2026", "fix": "2.8.26"}
    assert review["items"][1]["verdict"] == "да" and review["items_count"] == "да"
    assert review["fields"]["address"]["verdict"] is None


def test_back_prefill_builds_drafts_from_readings(tmp_path):
    import stage1_back_prefill as prefill

    reading = {"act_date": "02.11.2026", "executor_org": "ООО «Пример»", "client": "ООО «Ромашка»",
               "passport": "4812 250423", "order_number": "83-10001", "order_date": "02.11.26", "contract_number": None,
               "amount_words": "сто шестьдесят", "kopecks": "00", "defects": "не выявлены", "warranty": "да",
               "remark": None, "executor_name": "Петров П.П.", "customer_name": "Иванов И.И.",
               "notes": ["Номер паспорта читается неуверенно"]}
    terms = {"contract_number": "98-2602-10001", "contract_date": "03.09.2026", "signature": True, "issue": None}

    target = prefill.build_target(reading, terms)

    assert list(target)[:4] == ["schema_version", "act_type", "form_kind", "form_number"]
    assert [k for k in target if k not in ("schema_version", "act_type", "form_kind", "form_number", "field_issues")] \
        == form_schema.BACK_TARGET_FIELDS
    assert target["order_date"] == "02.11.2026" and target["passport_series"] == "4812" and target["passport_number"] == "250423"
    assert target["defects_detected"] is False and target["warranty"] is True and target["stamp_present"] is False
    assert target["terms_contract_number"] == "98-2602-10001" and target["terms_customer_name"] == "Иванов И.И."
    fields = [i["field"] for i in target["field_issues"]]
    assert "passport_number" in fields and "terms_customer_name" in fields

    empty = prefill.build_target({**reading, "defects": None}, {"signature": False})
    assert empty["terms_customer_name"] is None and empty["terms_customer_signature_present"] is False
    assert [i["field"] for i in empty["field_issues"]].count("defects_detected") == 1
