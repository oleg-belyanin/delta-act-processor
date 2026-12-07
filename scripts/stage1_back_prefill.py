"""Черновая разметка оборотов Формы-15 («Акт о приеме выполненных работ») в stage1_demo/labels_back.

    python3 scripts/stage1_back_prefill.py [--force]

Источники (обе — вне git):
  stage1_demo/eval/form15_back_readings.json — чтение оборотов (шапка акта, стороны, договор, сумма, ФИО);
  stage1_demo/eval/form15_back_terms.json    — «Общие условия» и нижняя подпись, дочитанные по увеличенным фрагментам.
Для каждого листа, у которого есть разметка лицевой стороны в stage1_demo/labels, создаётся labels_back/NNN.json
со статусом draft; meta.group берётся с лицевой стороны, чтобы обе стороны листа попали в одну часть train/val.
Значения человеком не проверены. Существующие файлы не перезаписываются без --force (в них могут быть правки).
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docker" / "api"))
from services import form_schema  # noqa: E402
from services.postprocess import normalize_date  # noqa: E402

ROOT = Path(__file__).resolve().parents[1] / "stage1_demo"

# слово в замечании о чтении оборота -> поле, к которому оно относится
NOTE_FIELDS = [
    ("паспорт", "passport_number"), ("выявлены", "defects_detected"), ("договор", "contract_number"),
    ("заказ-наряда", "order_date"), ("даты акта", "act_date"), ("в дате акта", "act_date"),
    ("фамилия", "customer_name"), ("фамилии", "customer_name"), ("год на обороте читается как", "order_date"),
]


def issue(field: str, message: str, reason: str = "ambiguous") -> dict:
    return {"field": field, "reason": reason, "observed_fragment": None, "message": message}


def note_field(note: str) -> str:
    low = note.lower()
    for word, field in NOTE_FIELDS:
        if word in low:
            return field
    return "act_date"


def date_of(value, field: str, issues: list):
    if value in (None, ""):
        return None
    normalized = normalize_date(value)
    if normalized is None:
        issues.append(issue(field, f"дата «{value}» не разобрана", "unreadable"))
    return normalized


def build_target(reading: dict, terms: dict) -> dict:
    issues: list[dict] = []
    target = {"schema_version": form_schema.BACK_SCHEMA_VERSION, **form_schema.BACK_FORM_DEFAULTS}
    for field in form_schema.BACK_TARGET_FIELDS:
        target[field] = None

    for field in ("act_date", "order_date", "contract_date"):
        target[field] = date_of(reading.get(field), field, issues)
    for field in ("executor_org", "client", "executor_name", "customer_name", "order_number", "contract_number"):
        value = reading.get(field)
        target[field] = str(value).strip() if value not in (None, "") else None

    passport = re.findall(r"\d+", str(reading.get("passport") or ""))
    if passport:
        target["passport_series"] = passport[0]
        target["passport_number"] = passport[1] if len(passport) > 1 else None
    target["cost_rub"] = reading.get("amount_words") or None
    target["cost_kop"] = str(reading["kopecks"]) if reading.get("kopecks") not in (None, "") else None

    defects = (reading.get("defects") or "").strip().lower()
    target["defects_detected"] = {"выявлены": True, "не выявлены": False}.get(defects)
    target["defects_text"] = reading.get("remark") or None
    target["warranty"] = {"да": True, "нет": False}.get((reading.get("warranty") or "").strip().lower())

    # подписи в блоках «сдал» и «принял» есть, если рядом с ФИО что-то написано; печатей на оборотах нет
    target["executor_signature_present"] = bool(target["executor_name"])
    target["customer_signature_present"] = bool(target["customer_name"])
    target["stamp_present"] = False

    target["terms_contract_number"] = terms.get("contract_number")
    target["terms_contract_date"] = date_of(terms.get("contract_date"), "terms_contract_date", issues)
    target["terms_customer_signature_present"] = bool(terms.get("signature"))
    # ФИО внизу листа берём по имени заказчика из блока «принял»; при росчерке без читаемого имени — signature_only
    target["terms_customer_name"] = target["customer_name"] if terms.get("signature") else None
    if terms.get("issue"):
        field = "terms_contract_date" if "дате" in terms["issue"] else "terms_contract_number"
        issues.append(issue(field, terms["issue"]))

    for note in reading.get("notes") or []:
        issues.append(issue(note_field(note), note))
    if target["defects_detected"] is None and not any(i["field"] == "defects_detected" for i in issues):
        issues.append(issue("defects_detected", "подчёркнуто ли «выявлены / не выявлены» — по фото", "missing"))
    if target["terms_customer_signature_present"]:
        issues.append(issue("terms_customer_name", "ФИО внизу листа взято из блока «Работы принял», сверьте по фото"))
    target["field_issues"] = issues
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="Черновая разметка оборотов Формы-15")
    parser.add_argument("--stage-dir", default=ROOT, type=Path)
    parser.add_argument("--force", action="store_true", help="перезаписать существующие файлы labels_back")
    args = parser.parse_args()
    stage = args.stage_dir
    readings = json.loads((stage / "eval" / "form15_back_readings.json").read_text(encoding="utf-8"))["acts"]
    terms_file = stage / "eval" / "form15_back_terms.json"
    terms = json.loads(terms_file.read_text(encoding="utf-8"))["acts"] if terms_file.exists() else {}
    out = stage / "labels_back"
    out.mkdir(exist_ok=True)
    made = skipped = 0
    for name, reading in sorted(readings.items()):
        front_path = stage / "labels" / f"{name}.json"
        photo = stage / "acts_form15_back" / f"{name}.jpg"
        if not front_path.exists() or not photo.exists():
            print(f"{name}: пропущен (нет разметки лицевой или фото оборота)")
            continue
        path = out / f"{name}.json"
        if path.exists() and not args.force:
            skipped += 1
            continue
        front = json.loads(front_path.read_text(encoding="utf-8"))
        group = (front.get("meta") or {}).get("group") or re.sub(r"\D", "", str((front.get("target") or {}).get("act_number") or ""))
        label = {"image": f"../acts_form15_back/{name}.jpg", "target": build_target(reading, terms.get(name) or {}),
                 "meta": {"quality": "good", "handwritten": True, "verified_by_human": False, "used_for_training": False,
                          "status": "draft", "notes": "prefilled by Claude", "group": group or None}}
        path.write_text(json.dumps(label, ensure_ascii=False, indent=2), encoding="utf-8")
        made += 1
    print(f"Создано {made}, оставлено без изменений {skipped}: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
