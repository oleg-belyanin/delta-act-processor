import logging
import os
import threading

import yaml

logger = logging.getLogger("act_processor.settings")

CONFIG_PATH = os.getenv("CONFIG_PATH", "/app/config/config.yaml")
_lock = threading.Lock()
_cached: dict | None = None


def _read() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


def load() -> dict:
    global _cached
    if _cached is None:
        with _lock:
            _cached = _read()
    return _cached


def save(cfg: dict) -> None:
    global _cached
    with _lock:
        _cached = cfg
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    logger.info("Settings saved to %s", CONFIG_PATH)


def get_neural() -> dict:
    cfg = load()
    nn = cfg.get("neural_network", {}) or {}
    return {
        "vllm_url": nn.get("vllm_url", ""),
        "model": nn.get("model", ""),
        "lora_adapter": nn.get("lora_adapter", ""),
        "max_tokens": int(nn.get("max_tokens", 0) or 0),
        "max_image_side": int(nn.get("max_image_side", 0) or 0),
        "region_passes": nn.get("region_passes"),
    }


def get_training() -> dict:
    cfg = load()
    tr = cfg.get("training", {}) or {}
    return {
        "auto_retrain_enabled": bool(tr.get("auto_retrain_enabled", False)),
        "min_new_labels": int(tr.get("min_new_labels", 5) or 5),
        "auto_retrain_time": tr.get("auto_retrain_time", "") or "",
    }


def get_processing() -> dict:
    cfg = load()
    p = cfg.get("processing", {}) or {}
    return {
        "ocr_timeout": int(p.get("ocr_timeout", 0) or 0),
        "ocr_attempts": int(p.get("ocr_attempts", 0) or 0),
        "confidence_threshold": float(p.get("confidence_threshold", 0) or 0),
        "max_image_mb": int(p.get("max_image_mb", 0) or 0),
        "test_mode_enabled": bool(p.get("test_mode_enabled", False)),
    }


VERIFY_MODES = ("off", "shadow", "on")


def get_integration() -> dict:
    cfg = load()
    integration = cfg.get("integration", {}) or {}
    verify_mode = str(integration.get("verify_mode") or os.getenv("VERIFY_MODE", "off")).lower()
    return {
        "mode": integration.get("mode", "webhook"),
        "manual_review_enabled": bool(integration.get("manual_review_enabled", False)),
        # сверка с данными заявки: off — не проверяем, shadow — считаем и сохраняем, но ответ не меняем, on — в ответе
        "verify_mode": verify_mode if verify_mode in VERIFY_MODES else "off",
    }


def update_neural(model: str, lora_adapter: str,
                  max_tokens: int = 0, max_image_side: int = 0, region_passes=None) -> dict:
    cfg = load()
    nn = cfg.setdefault("neural_network", {})
    nn["model"] = model
    nn["lora_adapter"] = lora_adapter
    nn["max_tokens"] = int(max_tokens or 0)
    nn["max_image_side"] = int(max_image_side or 0)
    nn["region_passes"] = region_passes
    save(cfg)
    return get_neural()


def update_training(auto_retrain_enabled: bool, min_new_labels: int, auto_retrain_time: str = "") -> dict:
    cfg = load()
    tr = cfg.setdefault("training", {})
    tr["auto_retrain_enabled"] = bool(auto_retrain_enabled)
    tr["min_new_labels"] = int(min_new_labels or 5)
    tr["auto_retrain_time"] = (auto_retrain_time or "").strip()
    save(cfg)
    return get_training()


def update_processing(ocr_timeout: int, ocr_attempts: int, confidence_threshold: float,
                      max_image_mb: int, test_mode_enabled: bool) -> dict:
    cfg = load()
    p = cfg.setdefault("processing", {})
    p["ocr_timeout"] = int(ocr_timeout or 0)
    p["ocr_attempts"] = int(ocr_attempts or 0)
    p["confidence_threshold"] = float(confidence_threshold or 0)
    p["max_image_mb"] = int(max_image_mb or 0)
    p["test_mode_enabled"] = bool(test_mode_enabled)
    save(cfg)
    return get_processing()


def update_integration(mode: str, manual_review_enabled: bool = False, verify_mode: str | None = None) -> dict:
    cfg = load()
    integration = cfg.setdefault("integration", {})
    integration["mode"] = mode
    integration["manual_review_enabled"] = manual_review_enabled
    if verify_mode is not None:
        integration["verify_mode"] = verify_mode
    save(cfg)
    return get_integration()
