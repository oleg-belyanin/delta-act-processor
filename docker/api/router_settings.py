import logging
from typing import Literal

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from services import settings_service
from utils.auth import require_role

logger = logging.getLogger("act_processor.settings")
router = APIRouter()
_require_admin = Depends(require_role("admin"))


class NeuralSettingsIn(BaseModel):
    model: str = ""
    lora_adapter: str = ""
    max_tokens: int = 0
    max_image_side: int = 0
    region_passes: bool | None = None


class IntegrationSettingsIn(BaseModel):
    mode: str = "webhook"
    manual_review_enabled: bool = False
    verify_mode: Literal["off", "shadow", "on"] | None = None  # не передан — остаётся прежним


class TrainingSettingsIn(BaseModel):
    auto_retrain_enabled: bool = False
    min_new_labels: int = 5
    auto_retrain_time: str = ""


class ProcessingSettingsIn(BaseModel):
    ocr_timeout: int = 0
    ocr_attempts: int = 0
    confidence_threshold: float = 0.0
    max_image_mb: int = 0
    test_mode_enabled: bool = False


@router.get("/settings", dependencies=[_require_admin])
async def get_settings():
    neural = settings_service.get_neural()
    return {
        "neural_network": neural,
        "integration": settings_service.get_integration(),
        "training": settings_service.get_training(),
        "processing": settings_service.get_processing(),
    }


@router.put("/settings/neural", dependencies=[_require_admin])
async def update_neural(body: NeuralSettingsIn):
    settings_service.update_neural(
        body.model, body.lora_adapter,
        body.max_tokens, body.max_image_side, body.region_passes,
    )
    return settings_service.get_neural()


@router.put("/settings/training", dependencies=[_require_admin])
async def update_training_settings(body: TrainingSettingsIn):
    settings_service.update_training(body.auto_retrain_enabled, body.min_new_labels, body.auto_retrain_time)
    return settings_service.get_training()


@router.put("/settings/processing", dependencies=[_require_admin])
async def update_processing_settings(body: ProcessingSettingsIn):
    settings_service.update_processing(
        body.ocr_timeout, body.ocr_attempts, body.confidence_threshold,
        body.max_image_mb, body.test_mode_enabled,
    )
    return settings_service.get_processing()


@router.put("/settings/integration", dependencies=[_require_admin])
async def update_integration(body: IntegrationSettingsIn):
    settings_service.update_integration(body.mode, body.manual_review_enabled, body.verify_mode)
    return settings_service.get_integration()


@router.post("/settings/test/neural", dependencies=[_require_admin])
async def test_neural():
    from services.ocr_service import _endpoint_config

    url, model = _endpoint_config()
    if not url:
        return {"ok": False, "message": "URL нейросети не указан"}

    # try Ollama first, then OpenAI-compatible; не прерываемся на первой ошибке
    errors = []
    for name, endpoint in (
        ("ollama", f"{url.rstrip('/')}/api/tags"),
        ("openai", f"{url.rstrip('/')}/v1/models"),
    ):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(endpoint)
            if resp.status_code == 200:
                data = resp.json()
                models = []
                if isinstance(data, dict):
                    if "models" in data:
                        models = [m.get("name") or m.get("id") for m in data["models"]]
                    elif "model" in data:
                        models = [data["model"]]
                found = model in [str(m) for m in models] if models else None
                suffix = f", модель '{model}' доступна" if found else (f", модель '{model}' не найдена" if models else "")
                return {"ok": True, "message": f"Нейросеть доступна ({name}){suffix}"}
            errors.append(f"{name}: HTTP {resp.status_code}")
        except Exception as e:
            errors.append(f"{name}: {e}")

    return {"ok": False, "message": "Нейросеть недоступна: " + "; ".join(errors)}
