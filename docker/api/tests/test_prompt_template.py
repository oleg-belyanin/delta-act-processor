import json

import pytest

from services import prompt_template
from services.prompt_template import render_prompt

TEXT = "Клиент «{{EX_CLIENT}}», номер {{EX_ACT_NUMBER}}, снова {{EX_CLIENT}}."


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_fictional_example_is_used_without_local_file(tmp_path):
    _write(tmp_path / "form15_example.json", {"EX_CLIENT": "ООО Тест", "EX_ACT_NUMBER": "СЗ 1 - 1"})
    assert render_prompt(TEXT, tmp_path) == "Клиент «ООО Тест», номер СЗ 1 - 1, снова ООО Тест."


def test_local_file_has_priority(tmp_path):
    _write(tmp_path / "form15_example.json", {"EX_CLIENT": "вымышленный", "EX_ACT_NUMBER": "1"})
    _write(tmp_path / "form15_example.local.json", {"EX_CLIENT": "локальный", "EX_ACT_NUMBER": "2"})
    assert render_prompt(TEXT, tmp_path) == "Клиент «локальный», номер 2, снова локальный."


def test_explicit_file_via_env(tmp_path, monkeypatch):
    other = tmp_path / "other.json"
    _write(other, {"EX_CLIENT": "из env", "EX_ACT_NUMBER": "3"})
    monkeypatch.setenv("OCR_PROMPT_EXAMPLE_FILE", str(other))
    assert "из env" in render_prompt(TEXT, tmp_path)


def test_missing_value_is_an_error(tmp_path):
    _write(tmp_path / "form15_example.json", {"EX_CLIENT": "ООО Тест"})
    with pytest.raises(RuntimeError, match="EX_ACT_NUMBER"):
        render_prompt(TEXT, tmp_path)


def test_text_without_placeholders_is_returned_as_is(tmp_path):
    assert render_prompt("обычный промпт", tmp_path) == "обычный промпт"


def test_committed_prompt_renders_fully_with_committed_example():
    from pathlib import Path
    prompts = Path(__file__).resolve().parents[3] / "stage1_demo" / "prompts"
    text = (prompts / "form15_order_front_prompt.txt").read_text(encoding="utf-8")
    fake = json.loads((prompts / "form15_example.json").read_text(encoding="utf-8"))
    assert not prompt_template._PLACEHOLDER.findall(
        text.replace("{{", "{{", 1) and prompt_template._PLACEHOLDER.sub(lambda m: fake[m.group(1)], text))
