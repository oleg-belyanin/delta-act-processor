import json

from services import dataset_service as ds
from services.form_schema import SCHEMA_VERSION


def _sample(i=1, recognized=None, corrections=None, image="act.jpg"):
    return {"id": i, "act_id": i, "image_path": f"/app/static/acts/{image}",
            "recognized": recognized or {}, "corrections": corrections or {}}


def test_target_merges_recognized_with_corrections_and_clears_issues():
    target = ds.target_from_correction(
        {"act_number": "СЗ-1", "customer_name": None, "field_issues": [{"field": "customer_name"}], "junk": 1},
        {"customer_name": "Иванов И.И.", "stamp_present": "да", "executor_signature_present": "false"},
    )

    assert target["schema_version"] == SCHEMA_VERSION
    assert target["act_number"] == "СЗ-1" and target["customer_name"] == "Иванов И.И."
    assert target["stamp_present"] is True and target["executor_signature_present"] is False
    assert target["field_issues"] == [] and "junk" not in target
    assert target["items"] is None and "system_details" not in target


def test_operator_labels_skip_missing_photo_and_bad_date(monkeypatch, tmp_path):
    monkeypatch.setattr(ds, "STATIC_ACTS_DIR", tmp_path)
    (tmp_path / "ok.jpg").write_bytes(b"x")
    (tmp_path / "bad.jpg").write_bytes(b"x")
    samples = [
        _sample(1, {"date": "01.08.2026"}, image="ok.jpg"),
        _sample(2, {"date": "01.08.2026"}, image="missing.jpg"),
        _sample(3, {"date": "2026-08-01"}, image="bad.jpg"),
    ]

    labels = ds.operator_labels(samples)

    assert [d["meta"]["sample_id"] for _, d in labels] == [1]
    assert labels[0][1]["image"] == "../static/acts/ok.jpg"


def test_build_dataset_includes_operator_samples(monkeypatch, tmp_path):
    static, out, labels_dir, train_dir = tmp_path / "static", tmp_path / "out", tmp_path / "labels", tmp_path / "train"
    for d in (static, labels_dir, train_dir):
        d.mkdir()
    monkeypatch.setattr(ds, "STATIC_ACTS_DIR", static)
    monkeypatch.setattr(ds, "ACTS_TRAIN_DIR", train_dir)
    monkeypatch.setattr(ds, "LABELS_DIR", labels_dir)
    monkeypatch.setattr(ds, "DATASET_DIR", out)
    monkeypatch.setattr(ds, "MIN_EXAMPLES", 3)
    monkeypatch.setattr(ds, "PROMPT_FILE", tmp_path / "none.txt")
    samples = []
    for i in range(1, 4):
        (static / f"{i}.jpg").write_bytes(b"x")
        samples.append(_sample(i, {"act_number": f"СЗ-{i}", "date": "01.08.2026"}, {"client": "ООО"}, image=f"{i}.jpg"))

    result = ds.build_dataset(ds.operator_labels(samples))

    assert result["status"] == "OK" and result["summary"]["total"] == 3
    rows = [json.loads(l) for f in ("train.jsonl", "val.jsonl") for l in (out / f).read_text(encoding="utf-8").splitlines()]
    assert all(r["image"].startswith("../static/acts/") for r in rows)
    assert all(json.loads(r["messages"][-1]["content"])["schema_version"] == SCHEMA_VERSION for r in rows)


def _label(name, act_number, status="final", schema=SCHEMA_VERSION, group=None):
    from pathlib import Path
    meta = {"status": status}
    if group:
        meta["group"] = group
    return Path(name), {"image": f"../acts_train/{name}.jpg", "target": {"schema_version": schema, "act_number": act_number},
                        "meta": meta}


def test_finalized_labels_take_only_current_schema(monkeypatch, tmp_path):
    import json as _json
    monkeypatch.setattr(ds, "LABELS_DIR", tmp_path)
    for name, schema, status in (("001", SCHEMA_VERSION, "final"), ("002", "form13_service_dk_delta_v2", "final"),
                                 ("003", SCHEMA_VERSION, "draft")):
        _, data = _label(name, "83-1", status, schema)
        (tmp_path / f"{name}.json").write_text(_json.dumps(data), encoding="utf-8")

    assert [p.stem for p, _ in ds.finalized_labels()] == ["001"]


def test_split_keeps_acts_with_one_order_number_together():
    labels = [_label(f"{i:03d}", num)
              for i, num in enumerate(["83-1", "83-1", "83-2", "83-2", "83-3", "83-4", "83-5", "83-5", "83-6", "83-7"])]

    train, val = ds.split_by_group(labels, "prompt")

    def numbers(rows):
        import json as _json
        return {_json.loads(r["messages"][-1]["content"])["act_number"] for r in rows}

    assert train and val and len(train) + len(val) == 10
    assert not numbers(train) & numbers(val)


def test_split_is_deterministic_and_explicit_group_wins():
    labels = [_label("a", "83-1", group="x"), _label("b", "83-2", group="x"), _label("c", "83-3"), _label("d", "83-4"),
              _label("e", "83-5")]

    first = ds.split_by_group(labels, "p")
    assert first == ds.split_by_group(labels, "p")
    in_val = {r["image"] for r in first[1]}
    assert ({"../acts_train/a.jpg", "../acts_train/b.jpg"} <= in_val) or not ({"../acts_train/a.jpg", "../acts_train/b.jpg"} & in_val)


def test_build_dataset_has_both_sides_of_a_sheet_in_one_part(monkeypatch, tmp_path):
    from services import form_schema

    dirs = {n: tmp_path / n for n in ("labels", "labels_back", "acts_train", "acts_form15_back", "out")}
    for name in ("labels", "labels_back", "acts_train", "acts_form15_back"):
        dirs[name].mkdir()
    for attr, name in (("LABELS_DIR", "labels"), ("LABELS_BACK_DIR", "labels_back"), ("ACTS_TRAIN_DIR", "acts_train"),
                       ("ACTS_BACK_DIR", "acts_form15_back"), ("DATASET_DIR", "out")):
        monkeypatch.setattr(ds, attr, dirs[name])
    front_prompt, back_prompt = tmp_path / "front.txt", tmp_path / "back.txt"
    front_prompt.write_text("ПРОМПТ ЛИЦЕВОЙ", encoding="utf-8")
    back_prompt.write_text("ПРОМПТ ОБОРОТА", encoding="utf-8")
    monkeypatch.setattr(ds, "PROMPT_FILE", front_prompt)
    monkeypatch.setattr(ds, "BACK_PROMPT_FILE", back_prompt)
    monkeypatch.setattr(ds, "MIN_EXAMPLES", 4)
    for n in range(1, 5):
        group = f"10{n}"
        (dirs["acts_train"] / f"{n}.jpg").write_bytes(b"x")
        (dirs["acts_form15_back"] / f"{n}.jpg").write_bytes(b"x")
        front = {"image": f"../acts_train/{n}.jpg", "meta": {"status": "final", "group": group},
                 "target": {"schema_version": form_schema.SCHEMA_VERSION, "act_number": f"83-10{n}", "date": "01.08.2026"}}
        back = {"image": f"../acts_form15_back/{n}.jpg", "meta": {"status": "final", "group": group},
                "target": {"schema_version": form_schema.BACK_SCHEMA_VERSION, "order_number": f"83-10{n}"}}
        (dirs["labels"] / f"{n}.json").write_text(json.dumps(front), encoding="utf-8")
        (dirs["labels_back"] / f"{n}.json").write_text(json.dumps(back), encoding="utf-8")
    # черновик оборота и оборот с чужой схемой в датасет не идут
    draft = {"image": "../acts_form15_back/9.jpg", "meta": {"status": "draft"},
             "target": {"schema_version": form_schema.BACK_SCHEMA_VERSION}}
    (dirs["labels_back"] / "9.json").write_text(json.dumps(draft), encoding="utf-8")
    wrong = {"image": "../acts_train/8.jpg", "meta": {"status": "final"}, "target": {"schema_version": form_schema.BACK_SCHEMA_VERSION}}
    (dirs["labels"] / "8.json").write_text(json.dumps(wrong), encoding="utf-8")

    result = ds.build_dataset()

    assert result["status"] == "OK" and result["summary"]["front"] == 4 and result["summary"]["back"] == 4
    out = dirs["out"]
    rows = [json.loads(l) for f in ("train.jsonl", "val.jsonl") for l in (out / f).read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 8
    for row in rows:
        back = "acts_form15_back" in row["image"]
        assert row["image"].startswith("../acts_form15_back/" if back else "../acts_train/")
        assert row["messages"][0]["content"] == "<image>\n" + ("ПРОМПТ ОБОРОТА" if back else "ПРОМПТ ЛИЦЕВОЙ")
    parts = {}
    for name in ("train.jsonl", "val.jsonl"):
        for line in (out / name).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            parts.setdefault(row["image"].rsplit("/", 1)[1], set()).add(name)
    assert all(len(v) == 1 for v in parts.values())   # обе стороны одного листа в одной части
    assert len(parts) == 4


def test_build_dataset_refuses_back_labels_without_back_prompt(monkeypatch, tmp_path):
    from services import form_schema

    labels_back, back_photos = tmp_path / "labels_back", tmp_path / "acts_form15_back"
    labels_back.mkdir()
    back_photos.mkdir()
    (back_photos / "1.jpg").write_bytes(b"x")
    label = {"image": "../acts_form15_back/1.jpg", "meta": {"status": "final"},
             "target": {"schema_version": form_schema.BACK_SCHEMA_VERSION}}
    (labels_back / "1.json").write_text(json.dumps(label), encoding="utf-8")
    monkeypatch.setattr(ds, "LABELS_DIR", tmp_path / "none")
    monkeypatch.setattr(ds, "LABELS_BACK_DIR", labels_back)
    monkeypatch.setattr(ds, "ACTS_BACK_DIR", back_photos)
    monkeypatch.setattr(ds, "DATASET_DIR", tmp_path / "out")
    monkeypatch.setattr(ds, "MIN_EXAMPLES", 1)
    monkeypatch.setattr(ds, "BACK_PROMPT_FILE", tmp_path / "missing.txt")

    result = ds.build_dataset()

    assert result["status"] == "ERROR" and "промпта оборота" in result["message"]
