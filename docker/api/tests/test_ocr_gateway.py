import asyncio
import json

import httpx
import pytest

from services import ocr_service


SUCCESS = {"choices": [{"message": {"content": '{"act_number": null}'}}]}


@pytest.fixture
def gateway(monkeypatch):
    state = {"responses": [], "requests": [], "client_kwargs": []}
    real_client = httpx.AsyncClient

    def handler(request):
        state["requests"].append(request)
        response = state["responses"].pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, int):
            return httpx.Response(response, request=request, text="SYNTHETIC_PRIVATE_RESPONSE")
        return httpx.Response(200, request=request, json=response)

    transport = httpx.MockTransport(handler)

    def client_factory(**kwargs):
        state["client_kwargs"].append(kwargs)
        return real_client(transport=transport, timeout=kwargs["timeout"])

    monkeypatch.setattr(ocr_service.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(ocr_service, "_ocr_timeout", lambda: 7.0)
    monkeypatch.delenv("LLM_GATEWAY_API_KEY", raising=False)
    monkeypatch.delenv("LLM_GATEWAY_CA_CERT", raising=False)
    return state


def call_gateway(url="https://llmgate.delta.local:8443"):
    return asyncio.run(ocr_service._call_openai_compatible(
        "SYNTHETIC_PROMPT", "c3ludGhldGlj", "synthetic.jpg", url, "qwen3.8-ocr", 100,
    ))


def test_default_endpoint_is_platform_gateway(monkeypatch):
    monkeypatch.setattr(ocr_service, "get_neural_settings", lambda: {})
    monkeypatch.setattr(ocr_service, "VLLM_URL_ENV", "")
    monkeypatch.setattr(ocr_service, "MODEL_NAME_ENV", "")
    monkeypatch.delenv("LLM_GATEWAY_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_GATEWAY_MODEL", raising=False)

    assert ocr_service._endpoint_config() == (
        "https://llmgate.delta.local:8443", "qwen3.8-ocr",
    )


def test_explicit_gateway_settings_override_legacy_endpoint(monkeypatch):
    monkeypatch.setenv("LLM_GATEWAY_BASE_URL", "https://gateway.test:8443/v1/")
    monkeypatch.setenv("LLM_GATEWAY_MODEL", "synthetic-model")
    monkeypatch.setattr(ocr_service, "get_neural_settings", lambda: {
        "vllm_url": "http://vllm:8000", "model": "qwen3-vl",
    })

    assert ocr_service._endpoint_config() == ("https://gateway.test:8443/v1", "synthetic-model")


def test_openai_request_has_image_auth_system_ca_and_thinking_off(gateway, monkeypatch):
    monkeypatch.setenv("LLM_GATEWAY_API_KEY", "synthetic-ocr-key")
    gateway["responses"] = [SUCCESS]

    assert call_gateway() == '{"act_number": null}'

    request = gateway["requests"][0]
    payload = json.loads(request.content)
    assert request.url == "https://llmgate.delta.local:8443/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer synthetic-ocr-key"
    assert payload["model"] == "qwen3.8-ocr"
    assert payload["stream"] is False
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["temperature"] == 0.0
    assert payload["messages"][0]["content"][0] == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64,c3ludGhldGlj"},
    }
    assert payload["messages"][0]["content"][1] == {"type": "text", "text": "SYNTHETIC_PROMPT"}
    assert gateway["client_kwargs"][0]["verify"] is True
    assert gateway["client_kwargs"][0]["timeout"] == 7.0


def test_openai_request_uses_configured_ca_and_accepts_v1_base_url(gateway, monkeypatch):
    monkeypatch.setenv("LLM_GATEWAY_CA_CERT", "/synthetic/gateway-ca.pem")
    gateway["responses"] = [SUCCESS]

    call_gateway("https://gateway.test:8443/v1")

    assert gateway["requests"][0].url == "https://gateway.test:8443/v1/chat/completions"
    assert gateway["client_kwargs"][0]["verify"] == "/synthetic/gateway-ca.pem"


@pytest.mark.parametrize("status, expected_calls", [
    (400, 1),
    (401, 1),
    (403, 1),
    (429, 2),
    (500, 2),
    (503, 2),
])
def test_retries_are_limited_to_safe_http_errors(gateway, monkeypatch, caplog, status, expected_calls):
    async def no_sleep(_):
        return None

    monkeypatch.setenv("LLM_GATEWAY_API_KEY", "synthetic-secret-key")
    monkeypatch.setattr(ocr_service, "_recognize_attempts", lambda: 2)
    monkeypatch.setattr(ocr_service, "_encode_image", lambda *args: "c3ludGhldGlj")
    monkeypatch.setattr(ocr_service.asyncio, "sleep", no_sleep)
    gateway["responses"] = [status, status]

    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        asyncio.run(ocr_service._recognize_once(
            "SYNTHETIC_PRIVATE_REFERENCE", "c3ludGhldGlj", "synthetic.jpg",
            "https://llmgate.delta.local:8443", "qwen3.8-ocr", "openai", 100,
        ))

    assert len(gateway["requests"]) == expected_calls
    assert "synthetic-secret-key" not in caplog.text
    assert "SYNTHETIC_PRIVATE_RESPONSE" not in caplog.text
    assert "SYNTHETIC_PRIVATE_REFERENCE" not in caplog.text
    assert "c3ludGhldGlj" not in caplog.text


def test_timeout_is_retried_and_then_succeeds(gateway, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(ocr_service, "_recognize_attempts", lambda: 2)
    monkeypatch.setattr(ocr_service.asyncio, "sleep", no_sleep)
    gateway["responses"] = [httpx.ReadTimeout("synthetic timeout"), SUCCESS]

    result = asyncio.run(ocr_service._recognize_once(
        "SYNTHETIC_PROMPT", "c3ludGhldGlj", "synthetic.jpg",
        "https://llmgate.delta.local:8443", "qwen3.8-ocr", "openai", 100,
    ))

    assert result["act_number"] is None
    assert len(gateway["requests"]) == 2
