import argparse
import json
import re
from pathlib import Path


FIELDS = [
    "act_number",
    "date",
    "client",
    "object_number",
    "address",
    "contract_number",
    "executor_name",
    "customer_name",
    "grand_total",
]


def normalize(value):
    if value is None:
        return None
    if isinstance(value, (int, float, bool)):
        return str(value).lower()
    return re.sub(r"\s+", " ", str(value).strip().lower())


def extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        return json.loads(match.group())
    return json.loads(text)


def label_by_image(labels_dir: Path) -> dict:
    result = {}
    for path in labels_dir.glob("*.json"):
        if path.name.startswith("template_"):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        image_name = Path(data["image"]).name
        result[image_name] = data["target"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate stage 1 OCR JSON responses against labels")
    parser.add_argument("--labels", default="stage1_demo/labels")
    parser.add_argument("--predictions", default="stage1_demo/results/baseline_ollama.jsonl")
    parser.add_argument("--report", default="stage1_demo/results/evaluation_report.json")
    args = parser.parse_args()

    labels = label_by_image(Path(args.labels))
    totals = {field: 0 for field in FIELDS}
    correct = {field: 0 for field in FIELDS}
    invalid_json = 0
    checked = 0

    with Path(args.predictions).open("r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            image_name = Path(row["image"]).name
            expected = labels.get(image_name)
            if expected is None:
                continue
            checked += 1
            try:
                actual = extract_json(row["raw_response"])
            except Exception:
                invalid_json += 1
                continue
            for field in FIELDS:
                if field not in expected:
                    continue
                totals[field] += 1
                if normalize(expected.get(field)) == normalize(actual.get(field)):
                    correct[field] += 1

    field_accuracy = {
        field: (correct[field] / totals[field] if totals[field] else None)
        for field in FIELDS
    }
    report = {
        "checked_images": checked,
        "invalid_json": invalid_json,
        "field_accuracy": field_accuracy,
        "correct": correct,
        "totals": totals,
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
