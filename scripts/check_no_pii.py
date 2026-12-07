#!/usr/bin/env python3
"""Проверка, что в отслеживаемых git файлах нет реальных значений из актов.

Реальные значения берутся из локальных файлов вне git: stage1_demo/labels/*.json, stage1_demo/labels_back/*.json, stage1_demo/eval/label_fixes.json,
stage1_demo/prompts/*.local.json. Ищутся номера актов и объектов, клиенты, адреса и ФИО после нормализации
(без регистра, пробелов и знаков). Код возврата 1, если что-то найдено.

  python scripts/check_no_pii.py              # файлы из git ls-files
  python scripts/check_no_pii.py --dir PATH   # распакованный архив
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {"act_number", "client", "object_number", "address", "customer_person_name", "executor_name", "customer_name",
          # оборот: паспорт, ФИО внизу листа, номера заказ-наряда и договора
          "passport_series", "passport_number", "terms_customer_name", "order_number", "contract_number",
          "terms_contract_number"}
MIN_LEN = 8
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".pdf", ".zip", ".woff", ".woff2", ".lock"}


def norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def walk(node, out: set):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FIELDS and isinstance(v, str):
                out.add(v)
            else:
                walk(v, out)
    elif isinstance(node, list):
        for v in node:
            walk(v, out)


def real_values() -> set[str]:
    raw: set[str] = set()
    for pattern in ("stage1_demo/labels/*.json", "stage1_demo/labels_back/*.json", "stage1_demo/prompts/*.local.json", "stage1_demo/eval/label_fixes.json"):
        for path in ROOT.glob(pattern):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if path.name.endswith(".local.json") or path.name == "label_fixes.json":
                # плоский словарь значений либо словарь {акт: {поле: значение}}
                stack = [data]
                while stack:
                    cur = stack.pop()
                    if isinstance(cur, dict):
                        stack.extend(cur.values())
                    elif isinstance(cur, list):
                        stack.extend(cur)
                    elif isinstance(cur, str):
                        raw.add(cur)
            else:
                walk(data, raw)
    # вымышленные примеры (текущей формы и архивной Формы-13) и подписи вроде «г. Москва» не считаем реальными
    fake_values = set()
    for name in ("form15_example.json", "form13_example.json"):
        fake = ROOT / "stage1_demo/prompts" / name
        if fake.exists():
            fake_values |= {norm(v) for v in json.loads(fake.read_text(encoding="utf-8")).values()}
    # даты и числа сами по себе не идентифицируют акт
    raw = {v for v in raw if isinstance(v, str) and not re.fullmatch(r"[\d.,\s-]+", v)}
    result = {norm(v) for v in raw}
    return {v for v in result if len(v) >= MIN_LEN and v not in fake_values}


def files(directory: Path | None) -> list[Path]:
    if directory:
        return [p for p in directory.rglob("*") if p.is_file()]
    out = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    return [ROOT / p for p in out if p]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path)
    args = parser.parse_args()
    values = real_values()
    if not values:
        print("Нет локальных файлов с реальными значениями (labels, label_fixes, *.local.json): проверять нечего.")
        return 0
    hits = 0
    for path in files(args.dir):
        if path.suffix.lower() in SKIP_SUFFIXES or not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            n = norm(line)
            found = [v for v in values if v in n]
            if found:
                hits += 1
                # значения не выводим: только место и длина, чтобы отчёт сам не стал утечкой
                print(f"{path.relative_to(args.dir or ROOT)}:{lineno}: совпадений {len(found)}")
    print(f"Проверено значений: {len(values)}; найдено строк: {hits}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
