import io
import os

import pytest
from PIL import Image


def make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buf, format="JPEG")
    return buf.getvalue()


def test_validate_rejects_when_photo_number_differs_from_submitted():
    from services.validation_service import validate

    result = validate(
        recognized={"act_number": "СЗ-99999", "client": "ООО Тест", "date": "01.08.2026"},
        confidence=0.9,
        act_number="СЗ-12345",
    )

    assert result.status == "REJECTED"
    assert any("Номер на фото не совпадает" in w for w in result.rejection_reasons)


def test_validate_accepts_when_required_fields_present():
    from services.validation_service import validate

    result = validate(
        recognized={
            "act_number": "СЗ-12345",
            "client": "ООО Тест",
            "date": "01.08.2026",
            "completed_works": "Замена блока питания",
        },
        confidence=0.95,
        act_number="СЗ-12345",
        act_type="service_delta",
    )

    assert result.status == "ACCEPTED"


def test_form15_recognized_data_accepts_new_fields():
    from models import RecognizedData

    data = RecognizedData(
        act_type="service_order",
        form_kind="order_form15",
        form_number="15",
        object_number="137-8104",
        contract_number="98-2602-16916",
        contract_date="03.09.2026",
        city="Москва",
        contact_phone="89160524821",
        executor_org="ООО «Пример»",
        executor_person_name="Петров П.П.",
        items=[{"code": "УСЛ-1234", "quantity": 1}],
        stamp_present=True,
    )

    assert data.schema_version == "form15_order_front_v1"
    assert data.form_kind == "order_form15" and data.contract_number == "98-2602-16916"
    assert data.items[0]["code"] == "УСЛ-1234"


def test_request_id_rejects_path_traversal():
    from router_stroybat import REQUEST_ID_RE

    assert REQUEST_ID_RE.match("REQ-001")
    assert not REQUEST_ID_RE.match("../REQ-001")
    assert not REQUEST_ID_RE.match("REQ/001")


def test_validate_image_accepts_real_jpeg():
    from router_stroybat import _validate_image

    assert _validate_image(make_jpeg_bytes()) == "jpg"


def test_validate_image_rejects_text_file():
    from router_stroybat import _validate_image

    with pytest.raises(ValueError):
        _validate_image(b"not an image")


def test_validate_image_rejects_pixels_over_limit_even_below_double():
    # pillow сам бросает ошибку только выше 2× MAX_IMAGE_PIXELS; между 1× и 2× — лишь предупреждение
    import io

    from PIL import Image
    from router_stroybat import _validate_image

    buf = io.BytesIO()
    Image.new("1", (12000, 9000)).save(buf, format="PNG")  # 108 Мпикс при лимите 100
    with pytest.raises(ValueError, match="IMAGE_TOO_COMPLEX"):
        _validate_image(buf.getvalue())


def test_api_key_check_can_be_disabled(monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "false")
    import importlib
    import router_stroybat

    mod = importlib.reload(router_stroybat)
    assert mod._check_api_key(None)


def test_api_key_check_enabled_by_default(monkeypatch):
    monkeypatch.delenv("REQUIRE_API_KEY", raising=False)
    monkeypatch.delenv("API_KEY", raising=False)
    import importlib
    import router_stroybat

    mod = importlib.reload(router_stroybat)
    assert not mod._check_api_key(None)


def test_api_key_check_requires_exact_bearer(monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "true")
    monkeypatch.setenv("API_KEY", "secret")
    import importlib
    import router_stroybat

    mod = importlib.reload(router_stroybat)
    assert mod._check_api_key("Bearer secret")
    assert not mod._check_api_key("Bearer wrong")
    assert not mod._check_api_key(None)


def test_training_base_model_check_explains_missing_path(tmp_path):
    from services.training_service import _model_dir_problem

    problem = _model_dir_problem(tmp_path / "missing-model")
    assert "Базовая модель не найдена" in problem


def test_message_text_handles_string_parts_and_none():
    from services.ocr_service import _message_text

    def reply(content):
        return {"choices": [{"message": {"content": content}}]}

    assert _message_text(reply('{"a": 1}')) == '{"a": 1}'
    assert _message_text(reply([{"type": "text", "text": '{"a":'}, {"type": "text", "text": " 1}"}])) == '{"a": 1}'
    assert _message_text(reply(None)) == ""


def test_ocr_error_message_is_generic_for_http_errors():
    import httpx
    from services.ocr_service import _ocr_error_message

    request = httpx.Request("POST", "http://vllm:8000/v1/chat/completions")
    error = httpx.HTTPStatusError("err", request=request, response=httpx.Response(401, request=request))
    assert "HTTP 401" in _ocr_error_message(error, "u")


def test_training_base_model_check_requires_weights(tmp_path):
    from services.training_service import _model_dir_problem

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    problem = _model_dir_problem(tmp_path)
    assert "не найдены веса" in problem


def test_jwt_secret_is_required_outside_development(monkeypatch):
    import importlib

    from utils import auth

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    try:
        try:
            importlib.reload(auth)
            raised = False
        except RuntimeError:
            raised = True
        assert raised

        monkeypatch.setenv("APP_ENV", "development")
        importlib.reload(auth)
        assert len(auth.SECRET_KEY) >= 32
    finally:
        monkeypatch.setenv("JWT_SECRET_KEY", "t" * 40)
        importlib.reload(auth)
