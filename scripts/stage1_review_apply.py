"""Перенос заполненной книги проверки эталонов Формы-15 в разметку (лицевая сторона и оборот).

    python3 scripts/stage1_review_apply.py --review "Проверка_эталонов_Форма-15/Проверка_эталонов_Форма-15.xlsx" [--dry-run]

Книгу делает stage1_review_package.py. Лицевая сторона переносится в stage1_demo/labels, оборот (строки с ключом
«back.…») — в stage1_demo/labels_back; каждая сторона листа обрабатывается отдельно. По каждой стороне, где отмечены ВСЕ строки:
  «да»                          — значение подтверждено, пометка о сомнении по этому полю снимается;
  «нет» + правильное значение   — значение исправляется («пусто» — поле очищается);
  «не читается» или «нет» без значения — поле очищается и получает пометку: лучше пусто, чем неверно;
  строки таблицы                — исправления из «↳ исправление», «удалить» в наименовании убирает строку,
                                  «+ пропущенная строка» добавляет.
Такая сторона получает статус «Готово» (meta.status=final) и попадает в обучение. Стороны, отмеченные не полностью
или с неразрешимой отметкой (строка таблицы «не читается», число строк «нет» без исправлений), не изменяются —
причина пишется в отчёт. Перед записью делается копия папок разметки.
"""
import argparse
import copy
import datetime
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docker" / "api"))
from services import form_schema  # noqa: E402
from services.postprocess import normalize_date  # noqa: E402
from stage1_compare import ROOT  # noqa: E402
from stage1_eval_review import read_review  # noqa: E402
from stage1_review_package import BACK_FIELDS, BACK_PREFIX, EMPTY, HEAD_FIELDS, ITEM_COLS, TAIL_FIELDS, num  # noqa: E402

FIELD_KINDS = {key: kind for key, _, kind in HEAD_FIELDS + TAIL_FIELDS}
FIELD_LABELS = {key: label for key, label, _ in HEAD_FIELDS + TAIL_FIELDS}
BACK_KINDS = {key: kind for key, _, kind in BACK_FIELDS}
BACK_LABELS = {key: label for key, label, _ in BACK_FIELDS}
ITEM_KINDS = {key: kind for key, _, kind in ITEM_COLS}
BLANK_WORDS = {"пусто", "(пусто)", "нет значения", "-", "—"}
DELETE_WORDS = {"удалить", "нет строки", "лишняя"}


class Blocked(Exception):
    """Отметки акта нельзя перенести без уточнения у проверяющего."""


def convert(value: str, kind: str):
    """Значение из ячейки книги в значение разметки. «пусто» -> None."""
    text = str(value).strip()
    if text.lower() in BLANK_WORDS:
        return None
    if kind == "bool":
        flag = {"есть": True, "да": True, "нет": False}.get(text.lower())
        if flag is None:
            raise Blocked(f"ожидалось «есть» или «нет», вписано «{text}»")
        return flag
    if kind == "num":
        number = num(text)
        if number is None:
            raise Blocked(f"«{text}» не похоже на число")
        return int(number) if number == int(number) else number
    if kind == "date":
        date = normalize_date(text)
        if date is None:
            raise Blocked(f"дата «{text}» не в формате ДД.ММ.ГГГГ")
        return date
    return text


def split_review(review: dict) -> tuple[dict, dict]:
    """(лицевая, оборот): строки с ключом «back.…» относятся к обороту, ключ приводится к имени поля схемы."""
    front = {**review, "fields": {k: v for k, v in review["fields"].items() if not k.startswith(BACK_PREFIX)}}
    back = {"fields": {k[len(BACK_PREFIX):]: v for k, v in review["fields"].items() if k.startswith(BACK_PREFIX)},
            "items": {}, "items_count": "да", "extra_rows": []}
    return front, back


def missing_verdicts(review: dict) -> list[str]:
    """Строки листа без отметки."""
    todo = [FIELD_LABELS.get(k, BACK_LABELS.get(k, k)) for k, v in review["fields"].items() if v["verdict"] is None]
    todo += [f"строка таблицы {n}" for n, v in sorted(review["items"].items()) if v["verdict"] is None]
    if review["items_count"] is None:
        todo.append("число строк таблицы")
    return todo


def apply_back_to_target(target: dict, review: dict) -> tuple[dict, dict]:
    """Оборот: те же правила отметок, что для лицевой, но без таблицы."""
    target = copy.deepcopy(target)
    stats = {"confirmed": 0, "fixed": 0, "cleared": 0}
    issues = [i for i in (target.get("field_issues") or []) if isinstance(i, dict)]
    unknown = set(review["fields"]) - set(form_schema.BACK_TARGET_FIELDS)
    if unknown:
        raise Blocked(f"в книге поля другой формы: {', '.join(sorted(unknown))}")
    for key, v in review["fields"].items():
        verdict, kind = v["verdict"], BACK_KINDS.get(key, "text")
        issues[:] = [i for i in issues if i.get("field") != key]
        label = BACK_LABELS.get(key, key)
        if verdict == "да":
            stats["confirmed"] += 1
        elif verdict == "нет" and v["fix"]:
            try:
                target[key] = convert(v["fix"], "text" if kind == "id" else kind)
            except Blocked as exc:
                raise Blocked(f"{label}: {exc}") from None
            stats["fixed"] += 1
        elif verdict in ("нет", "не читается"):
            target[key] = None
            issues.append({"field": key, "reason": "unreadable", "observed_fragment": None,
                           "message": "Проверяющий: значение не читается" if verdict == "не читается"
                           else "Проверяющий: значение неверно, правильное не указано"})
            stats["cleared"] += 1
        else:
            raise Blocked(f"{label}: неизвестная отметка «{verdict}»")
    target["field_issues"] = issues
    return target, stats


def apply_to_target(target: dict, review: dict) -> tuple[dict, dict]:
    """(новый target, счётчики). Бросает Blocked, если отметки нельзя перенести однозначно."""
    target = copy.deepcopy(target)
    stats = {"confirmed": 0, "fixed": 0, "cleared": 0}
    issues = [i for i in (target.get("field_issues") or []) if isinstance(i, dict)]

    def drop_issues(field: str) -> None:
        issues[:] = [i for i in issues if i.get("field") != field]

    unknown = set(review["fields"]) - set(form_schema.TARGET_FIELDS)
    if unknown:
        raise Blocked(f"в книге поля другой формы: {', '.join(sorted(unknown))}")

    for key, v in review["fields"].items():
        verdict, kind = v["verdict"], FIELD_KINDS.get(key, "text")
        drop_issues(key)
        if verdict == "да":
            stats["confirmed"] += 1
        elif verdict == "нет" and v["fix"]:
            try:
                target[key] = convert(v["fix"], kind)
            except Blocked as exc:
                raise Blocked(f"{FIELD_LABELS.get(key, key)}: {exc}") from None
            stats["fixed"] += 1
        elif verdict in ("нет", "не читается"):
            target[key] = None
            issues.append({"field": key, "reason": "unreadable", "observed_fragment": None,
                           "message": "Проверяющий: значение не читается" if verdict == "не читается"
                           else "Проверяющий: значение неверно, правильное не указано"})
            stats["cleared"] += 1
        else:
            raise Blocked(f"{FIELD_LABELS.get(key, key)}: неизвестная отметка «{verdict}»")

    items = [it for it in (target.get("items") or []) if isinstance(it, dict)]
    if set(review["items"]) != set(range(1, len(items) + 1)):
        raise Blocked("строки таблицы в книге не совпадают с разметкой (книга от другой версии черновика?)")
    delete: list[int] = []
    for n, v in sorted(review["items"].items()):
        verdict = v["verdict"]
        if verdict == "да":
            stats["confirmed"] += 1
        elif verdict == "нет" and v["fix"]:
            if str(v["fix"].get("name", "")).strip().lower() in DELETE_WORDS:
                delete.append(n - 1)
            else:
                for k, x in v["fix"].items():
                    try:
                        items[n - 1][k] = convert(x, ITEM_KINDS[k])
                    except Blocked as exc:
                        raise Blocked(f"таблица, строка {n}: {exc}") from None
            stats["fixed"] += 1
        else:
            raise Blocked(f"таблица, строка {n}: отмечено «{verdict}», но исправление не вписано — "
                          "строку нельзя ни оставить, ни убрать")
    items = [it for i, it in enumerate(items) if i not in delete]
    for row in review["extra_rows"]:
        try:
            items.append({k: (convert(x, ITEM_KINDS[k]) if x not in (None, "", EMPTY) else None) for k, x in row.items()})
        except Blocked as exc:
            raise Blocked(f"пропущенная строка: {exc}") from None
        stats["fixed"] += 1
    if review["items_count"] == "да":
        stats["confirmed"] += 1
    elif review["items_count"] == "нет":
        if not delete and not review["extra_rows"]:
            raise Blocked("число строк отмечено «нет», но нет ни пропущенных строк, ни строк на удаление")
        stats["fixed"] += 1
    else:
        raise Blocked(f"число строк таблицы: отмечено «{review['items_count']}»")
    target["items"] = items
    drop_issues("items")
    target["field_issues"] = issues
    return target, stats


def _finalize(label: dict, target: dict, today: str, group_from: str, group: str | None = None) -> dict:
    meta = dict(label.get("meta") or {})
    meta.update(status="final", verified_by_human=True, used_for_training=True,
                notes=f"проверено по книге эталонов {today}")
    # разбиение train/val идёт по номеру заказ-наряда; обе стороны листа — в одной части
    group = group or re.sub(r"\D", "", str(target.get(group_from) or ""))
    if group:
        meta["group"] = group
    return {**label, "target": target, "meta": meta}


def _side_report(review: dict, label: dict, schema: str, apply, today: str, group_from: str, has_table: bool = True,
                 group: str | None = None):
    """(отчёт, новая разметка или None) для одной стороны листа."""
    if (label.get("target") or {}).get("schema_version") != schema:
        return {"state": "skipped", "why": "разметка другой формы"}, None
    todo = missing_verdicts(review)
    total = len(review["fields"]) + (len(review["items"]) + 1 if has_table else 0)
    if len(todo) == total:
        return {"state": "todo", "why": "проверка не начата", "left": len(todo)}, None
    if todo:
        return {"state": "todo", "why": "не отмечено: " + ", ".join(todo), "left": len(todo)}, None
    try:
        target, stats = apply(label["target"], review)
    except Blocked as exc:
        return {"state": "blocked", "why": str(exc)}, None
    return {"state": "final", **stats}, _finalize(label, target, today, group_from, group)


def apply_review_file(review_path: Path, stage: Path = ROOT, dry_run: bool = False, today: str | None = None) -> dict:
    """Переносит книгу в stage/labels (лицевая) и stage/labels_back (оборот).
    Возвращает отчёт {акт: {...}, «акт/оборот»: {...}}, где state = final | todo | blocked | skipped."""
    labels_dir, back_dir = stage / "labels", stage / "labels_back"
    reviews = read_review(review_path)
    today = today or datetime.date.today().isoformat()
    report, updates = {}, {}
    for name, whole in sorted(reviews.items()):
        front_review, back_review = split_review(whole)
        front_group = None
        path = labels_dir / f"{name}.json"
        if not path.exists():
            report[name] = {"state": "skipped", "why": "нет файла разметки"}
        else:
            label = json.loads(path.read_text(encoding="utf-8"))
            report[name], new = _side_report(front_review, label, form_schema.SCHEMA_VERSION, apply_to_target, today,
                                             "act_number")
            if new:
                updates[path] = new
            front_group = ((new or label).get("meta") or {}).get("group")
        if not back_review["fields"]:
            continue  # книга без оборота (прежней версии)
        back_path = back_dir / f"{name}.json"
        key = f"{name}/оборот"
        if not back_path.exists():
            report[key] = {"state": "skipped", "why": "нет файла разметки оборота"}
            continue
        label = json.loads(back_path.read_text(encoding="utf-8"))
        report[key], new = _side_report(back_review, label, form_schema.BACK_SCHEMA_VERSION, apply_back_to_target, today,
                                        "order_number", has_table=False, group=front_group)
        if new:
            updates[back_path] = new
        elif front_group and (label.get("meta") or {}).get("group") != front_group:
            # номер заказ-наряда на лицевой исправлен: группа оборота должна следовать за ним (остаётся черновиком)
            updates[back_path] = {**label, "meta": {**(label.get("meta") or {}), "group": front_group}}

    if updates and not dry_run:
        stamp = f"{datetime.datetime.now():%Y%m%d_%H%M%S}"
        for directory, key in ((labels_dir, "_backup"), (back_dir, "_backup_back")):
            if directory.exists() and any(p.parent == directory for p in updates):
                backup = stage / f"{directory.name}_backup_{stamp}"
                shutil.copytree(directory, backup)
                report[key] = str(backup)
        for path, label in updates.items():
            path.write_text(json.dumps(label, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def render_report(report: dict, review_path: Path, dry_run: bool) -> str:
    acts = {k: v for k, v in report.items() if not k.startswith("_")}
    count = lambda state: sum(1 for v in acts.values() if v["state"] == state)  # noqa: E731
    lines = [f"# Перенос проверки эталонов Формы-15{' (пробный прогон, разметка не изменена)' if dry_run else ''}", "",
             f"Книга: `{review_path}`", "",
             f"Строки отчёта — стороны листов: «NNN» — лицевая, «NNN/оборот» — оборот.", "",
             f"- готово (в обучение): {count('final')} из {len(acts)}",
             f"- не закончена проверка: {count('todo')}",
             f"- требуют уточнения: {count('blocked')}",
             f"- пропущено: {count('skipped')}"]
    for key, what in (("_backup", "лицевой"), ("_backup_back", "оборота")):
        if report.get(key):
            lines.append(f"- копия разметки {what} до переноса: `{report[key]}`")
    lines += ["", "| Сторона листа | Состояние | Подтверждено | Исправлено | Очищено | Примечание |", "|---|---|---|---|---|---|"]
    names = {"final": "готово", "todo": "в работе", "blocked": "нужно уточнить", "skipped": "пропущен"}
    for name, v in sorted(acts.items()):
        lines.append(f"| {name} | {names[v['state']]} | {v.get('confirmed', '')} | {v.get('fixed', '')} | "
                     f"{v.get('cleared', '')} | {v.get('why', '')} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Перенос заполненной книги проверки эталонов Формы-15 в разметку")
    parser.add_argument("--review", required=True, type=Path, help="заполненная книга Проверка_эталонов_Форма-15.xlsx")
    parser.add_argument("--stage-dir", default=ROOT, type=Path, help="папка stage1_demo")
    parser.add_argument("--dry-run", action="store_true", help="только показать, что будет сделано")
    args = parser.parse_args()
    report = apply_review_file(args.review, args.stage_dir, args.dry_run)
    text = render_report(report, args.review, args.dry_run)
    print(text)
    if not args.dry_run:
        out = args.stage_dir / "eval" / "form15_review_report.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Отчёт: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
