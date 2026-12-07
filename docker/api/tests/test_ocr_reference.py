import asyncio
import json
from pathlib import Path

import pytest

from services import ocr_service

PROMPTS = Path(__file__).resolve().parents[3] / "stage1_demo" / "prompts"
REFERENCE = {"act_number": "СЗ76-90001", "client": "ООО «Клик»",
             "items": [{"code": "УСЛ-02-23", "quantity": 1}]}


@pytest.fixture
def model(monkeypatch):
    """Подменённая нейросеть: prompts — все промпты вызовов, fail_hinted — проход со справочником падает."""
    state = {"prompts": [], "fail_hinted": False}

    async def fake_once(prompt, *args, **kwargs):
        state["prompts"].append(prompt)
        if "СПРАВОЧНИК" in prompt:
            if state["fail_hinted"]:
                raise RuntimeError("нейросеть недоступна")
            return {"act_number": "СЗ76-90001", "sheet_rows": []}
        return {"act_number": "СЗ76-90001", "field_issues": []}

    monkeypatch.setattr(ocr_service, "_prepare_sheet", lambda path: (path, False, {}))
    monkeypatch.setattr(ocr_service, "_encode_image", lambda *a, **k: "")
    monkeypatch.setattr(ocr_service, "assess_image_quality", lambda path, report=None: [])
    monkeypatch.setattr(ocr_service, "_recognize_once", fake_once)
    monkeypatch.setattr(ocr_service, "_region_passes_enabled", lambda: False)
    monkeypatch.setattr(ocr_service, "_get_prompt", lambda act_type=None: "prompt")
    monkeypatch.setattr(ocr_service, "PROMPT_DIR", PROMPTS)
    monkeypatch.setattr(ocr_service, "OCR_VERIFY_PROMPT_FILE", None)
    return state


def test_reference_pass_puts_reference_into_v2_prompt(model):
    data, _, hinted = asyncio.run(ocr_service.recognize_with_reference("photo.jpg", None, REFERENCE))

    prompts = model["prompts"]
    assert len(prompts) == 2 and prompts[0] == "prompt"  # обычное чтение осталось как было
    assert "{{EXPECTED}}" not in prompts[1]
    assert json.dumps(REFERENCE, ensure_ascii=False, indent=2) in prompts[1]
    assert hinted["sheet_rows"] == [] and "sheet_rows" not in data  # чтение со справочником не подмешивается в результат


def test_plain_recognize_makes_no_reference_pass(model):
    asyncio.run(ocr_service.recognize("photo.jpg"))
    assert model["prompts"] == ["prompt"]


def test_failed_reference_pass_keeps_main_result(model):
    model["fail_hinted"] = True
    data, confidence, hinted = asyncio.run(ocr_service.recognize_with_reference("photo.jpg", None, REFERENCE))

    assert hinted is None and data["act_number"] == "СЗ76-90001"
