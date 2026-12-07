# АРХИВ ФОРМЫ-13: скрипт работает с полями и шаблоном Формы-13 и на Форму-15 не переведён.
# Предразметка Формы-15 — кнопка «Предразметить» в интерфейсе (router_labeling).
import argparse
import json
import re
from pathlib import Path


def infer_field(message: str) -> str | None:
    lower = message.lower()
    mapping = [
        ("заказчик", "customer_name"),
        ("исполнител", "executor_name"),
        ("адрес", "address"),
        ("клиент", "client"),
        ("объект", "object_number"),
        ("дат", "date"),
        ("таблиц", "items"),
        ("товар", "items"),
        ("услуг", "items"),
        ("сумм", "grand_total"),
        ("итого", "grand_total"),
        ("выполненн", "completed_works"),
        ("печат", "stamp_present"),
        ("подпис", "customer_signature_present"),
    ]
    for needle, field in mapping:
        if needle in lower:
            return field
    return None


def migrate(path: Path, write: bool) -> tuple[bool, list[str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    target = data.setdefault("target", {})
    changes = []

    if target.get("schema_version") != "form13_service_dk_delta_v2":
        target["schema_version"] = "form13_service_dk_delta_v2"
        changes.append("schema_version -> v2")

    date = target.get("date")
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(date or ""))
    if match:
        target["date"] = f"{match.group(3)}.{match.group(2)}.{match.group(1)}"
        changes.append("date -> DD.MM.YYYY")

    issues = target.get("field_issues")
    if not isinstance(issues, list):
        issues = []
    warnings = target.pop("warnings", None) or []
    for warning in warnings:
        item = {
            "field": infer_field(str(warning)),
            "reason": "ambiguous",
            "observed_fragment": None,
            "message": str(warning),
        }
        if item not in issues:
            issues.append(item)
    if warnings:
        changes.append(f"warnings -> field_issues ({len(warnings)})")

    if "field_confidence" in target:
        target.pop("field_confidence", None)
        changes.append("removed field_confidence")
    target["field_issues"] = issues

    if write and changes:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return bool(changes), changes


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate Form-13 labels to schema v2 without changing recognized values")
    parser.add_argument("--labels", default="stage1_demo/labels")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    changed = 0
    for path in sorted(Path(args.labels).glob("*.json")):
        if path.name.startswith("template_"):
            continue
        did_change, changes = migrate(path, args.write)
        if did_change:
            changed += 1
            print(f"{path.name}: {', '.join(changes)}")
    print(f"changed: {changed}; mode: {'write' if args.write else 'dry-run'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
