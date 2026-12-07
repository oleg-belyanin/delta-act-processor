import asyncio
import json
import time
from pathlib import Path

import pytest

from services import form_schema, ocr_service

PROMPTS = Path(__file__).resolve().parents[3] / "stage1_demo" / "prompts"
REFERENCE = {"act_number": "83-90001", "client": "ООО «Клик»"}

# что возвращает каждый вызов; ключ — признак промпта
ANSWERS = {
    "full": {"act_number": "83-90001", "client": "ООО Клик", "address": "г. Мытищи, д. 11", "field_issues": []},
    "header": {"act_number": "83-90001", "client": "ООО «Клик»", "date": "13.05.2026", "field_issues": []},
    "table": {"grand_total": 1680, "items": [{"code": "УСЛ-02-23", "name": "Замена батарейки", "quantity": 1,
                                              "price": 1680, "total": 1680}], "field_issues": []},
    "footer": {"executor_name": "Кузнецова Н.П.", "customer_name": "Петрова И.С.", "field_issues": []},
    "hinted": {"act_number": "83-90001", "sheet_rows": [], "field_issues": []},
}


def kind_of(prompt: str) -> str:
    for marker, kind in (("СПРАВОЧНИК", "hinted"), ("contract_number", "header"),
                         ("grand_total", "table"), ("executor_signature_present", "footer")):
        if marker in prompt:
            return kind
    return "full"


@pytest.fixture
def model(monkeypatch):
    """Подменённый HTTP-вызов модели (сами _recognize_once и семафор настоящие).

    state: delay — задержка по видам вызова; fail — виды, которые падают; seen — порядок вызовов;
    running/peak — сколько вызовов в полёте одновременно."""
    state = {"delay": {}, "fail": set(), "seen": [], "running": 0, "peak": 0, "boxes": []}

    async def fake_call(prompt, img_b64, image_path, url, model_name, max_tokens):
        kind = kind_of(prompt)
        state["seen"].append(kind)
        state["running"] += 1
        state["peak"] = max(state["peak"], state["running"])
        try:
            await asyncio.sleep(state["delay"].get(kind, 0.05))
            if kind in state["fail"]:
                raise RuntimeError(f"{kind} недоступен")
            return json.dumps(ANSWERS[kind], ensure_ascii=False)
        finally:
            state["running"] -= 1

    monkeypatch.setattr(ocr_service, "_call_openai_compatible", fake_call)
    monkeypatch.setattr(ocr_service, "OCR_PROVIDER", "openai")
    monkeypatch.setattr(ocr_service, "_endpoint_config", lambda: ("http://vllm:8000", "qwen3-vl"))
    monkeypatch.setattr(ocr_service, "_recognize_attempts", lambda: 1)
    monkeypatch.setattr(ocr_service, "_prepare_sheet", lambda path: (path, False, {}))
    monkeypatch.setattr(ocr_service, "_encode_image", lambda *a, **k: "")
    monkeypatch.setattr(ocr_service, "_encode_crop", lambda path, box: state["boxes"].append(box) or "")
    monkeypatch.setattr(ocr_service, "assess_image_quality", lambda path, report=None: [])
    monkeypatch.setattr(ocr_service, "_region_passes_enabled", lambda: True)
    monkeypatch.setattr(ocr_service, "_get_prompt", lambda act_type=None: "prompt-full")
    monkeypatch.setattr(ocr_service, "PROMPT_DIR", PROMPTS)
    monkeypatch.setattr(ocr_service, "OCR_VERIFY_PROMPT_FILE", None)
    monkeypatch.setenv("OCR_MAX_INFLIGHT", "8")
    monkeypatch.delenv("OCR_BLIND_MODE", raising=False)
    return state


def run(reference=None):
    return asyncio.run(ocr_service.recognize_with_reference("photo.jpg", None, reference)) if reference \
        else asyncio.run(ocr_service.recognize("photo.jpg"))


def test_all_calls_of_one_act_run_concurrently(model):
    started = time.perf_counter()
    run(REFERENCE)
    elapsed = time.perf_counter() - started

    assert sorted(model["seen"]) == ["footer", "full", "header", "hinted", "table"]
    assert model["peak"] == 5
    assert elapsed < 0.05 * 5 * 0.7  # заметно быстрее последовательных 5 вызовов


def test_inflight_limit_is_respected(model, monkeypatch):
    monkeypatch.setenv("OCR_MAX_INFLIGHT", "2")
    run(REFERENCE)
    assert model["peak"] == 2


def test_inflight_limit_is_shared_between_acts(model, monkeypatch):
    monkeypatch.setenv("OCR_MAX_INFLIGHT", "3")

    async def two_acts():
        await asyncio.gather(ocr_service.recognize("a.jpg"), ocr_service.recognize("b.jpg"))

    asyncio.run(two_acts())
    assert model["peak"] == 3 and len(model["seen"]) == 8


def test_merge_does_not_depend_on_completion_order(model):
    model["delay"] = {"full": 0.01, "header": 0.08, "table": 0.04, "footer": 0.0}
    slow_header, _ = run()
    model["delay"] = {"full": 0.08, "header": 0.0, "table": 0.04, "footer": 0.01}
    fast_header, _ = run()

    assert slow_header == fast_header
    assert slow_header["date"] == "13.05.2026" and slow_header["client"] == "ООО «Клик»"  # зона главнее полного прохода
    assert slow_header["executor_name"] == "Кузнецова Н.П." and slow_header["grand_total"] == 1680


def test_failed_zone_is_a_warning_not_an_error(model):
    model["fail"] = {"table"}
    data, _ = run()
    assert data["date"] == "13.05.2026" and data["address"] == "г. Мытищи, д. 11"
    assert not data.get("items")


def test_failed_full_pass_fails_the_act(model):
    model["fail"] = {"full"}
    with pytest.raises(RuntimeError, match="full недоступен"):
        run()


def test_failed_hinted_pass_keeps_main_result(model):
    model["fail"] = {"hinted"}
    data, _, hinted = asyncio.run(ocr_service.recognize_with_reference("photo.jpg", None, REFERENCE))
    assert hinted is None and data["act_number"]


def test_zones_mode_makes_no_full_pass(model, monkeypatch):
    monkeypatch.setenv("OCR_BLIND_MODE", "zones")
    data, confidence = run()

    assert sorted(model["seen"]) == ["footer", "header", "table"]
    assert data["form_kind"] == "order_form15" and data["act_type"] == "service_order"
    assert data["date"] == "13.05.2026" and data["items"] and data["executor_name"] == "Кузнецова Н.П."
    assert 0.0 <= confidence <= 1.0


def test_zones_mode_fails_when_no_zone_was_read(model, monkeypatch):
    monkeypatch.setenv("OCR_BLIND_MODE", "zones")
    model["fail"] = {"header", "table", "footer"}
    with pytest.raises(RuntimeError, match="ни одну зону"):
        run()


def test_full_mode_makes_no_zone_passes(model, monkeypatch):
    monkeypatch.setenv("OCR_BLIND_MODE", "full")
    run()
    assert model["seen"] == ["full"]


def test_unknown_blind_mode_falls_back_to_default(model, monkeypatch):
    monkeypatch.setenv("OCR_BLIND_MODE", "что-то")
    assert ocr_service._blind_mode() == "full+zones"


def test_zones_mode_reads_table_wider_to_catch_the_total_line(model, monkeypatch):
    run()
    assert ocr_service.REGIONS["table"]["box"] in model["boxes"]  # full+zones: границы прежние
    assert form_schema.ZONES_ONLY_BOXES["table"] not in model["boxes"]

    model["boxes"].clear()
    monkeypatch.setenv("OCR_BLIND_MODE", "zones")
    run()
    assert form_schema.ZONES_ONLY_BOXES["table"] in model["boxes"]
    assert ocr_service.REGIONS["table"]["box"] not in model["boxes"]
    assert ocr_service.REGIONS["table"]["box"] == form_schema.REGIONS["table"]["box"]  # общий словарь не изменён
    assert form_schema.ZONES_ONLY_BOXES["table"][3] > ocr_service.REGIONS["table"]["box"][3]  # «только зоны» читает таблицу ниже
