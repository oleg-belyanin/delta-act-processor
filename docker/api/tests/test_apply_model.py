import asyncio

import pytest


@pytest.fixture
def env(monkeypatch, tmp_path):
    import router_finetuning as rf
    from services import training_service

    state = {"neural": {"vllm_url": "http://vllm:8000", "model": "qwen3-vl", "lora_adapter": "",
                        "max_tokens": 1200, "max_image_side": 1800, "region_passes": True}}

    def fake_update(model, adapter, max_tokens=0, max_image_side=0, region_passes=None):
        # та же сигнатура, что у settings_service.update_neural (vllm_url оттуда убрали)
        state["neural"] = {"vllm_url": state["neural"]["vllm_url"], "model": model, "lora_adapter": adapter,
                           "max_tokens": max_tokens, "max_image_side": max_image_side, "region_passes": region_passes}

    monkeypatch.setattr(rf, "get_neural", lambda: dict(state["neural"]))
    monkeypatch.setattr(rf, "update_neural", fake_update)
    monkeypatch.setattr(training_service, "MODEL_DIR", tmp_path)
    return rf, training_service, state, tmp_path, monkeypatch


def _adapter(tmp_path, name, weights=True):
    d = tmp_path / name
    d.mkdir()
    if weights:
        (d / "adapter_model.safetensors").write_bytes(b"x")


def _apply(rf, name):
    return asyncio.run(rf.apply_model(rf.ApplyModelIn(model=name)))


def test_apply_adapter_sets_model_and_lora_and_restarts(env):
    rf, ts, state, tmp, mp = env
    _adapter(tmp, "acts_form13_x")
    restarts = []
    mp.setattr(ts, "restart_vllm", lambda: restarts.append(1) or True)

    result = _apply(rf, "acts_form13_x")

    assert result["status"] == "OK"
    assert state["neural"]["model"] == "acts_form13_x" and state["neural"]["lora_adapter"] == "acts_form13_x"
    assert state["neural"]["max_tokens"] == 1200 and state["neural"]["region_passes"] is True  # прочие настройки не затираются
    assert restarts == [1]


def test_apply_rejects_adapter_without_weights(env):
    rf, ts, state, tmp, mp = env
    _adapter(tmp, "broken", weights=False)
    mp.setattr(ts, "restart_vllm", lambda: pytest.fail("не должен перезапускать"))

    result = _apply(rf, "broken")

    assert result["status"] == "ERROR" and "adapter_model.safetensors" in result["message"]
    assert state["neural"]["model"] == "qwen3-vl"


def test_apply_rejects_path_traversal(env):
    rf, ts, state, tmp, mp = env
    assert _apply(rf, "../etc")["status"] == "ERROR"
    assert _apply(rf, "a/b")["status"] == "ERROR"


def test_apply_rolls_back_when_restart_fails(env):
    rf, ts, state, tmp, mp = env
    _adapter(tmp, "acts_form13_x")
    mp.setattr(ts, "restart_vllm", lambda: False)

    result = _apply(rf, "acts_form13_x")

    assert result["status"] == "ERROR"
    assert state["neural"]["model"] == "qwen3-vl" and state["neural"]["lora_adapter"] == ""


def test_apply_base_model_clears_adapter(env):
    rf, ts, state, tmp, mp = env
    state["neural"].update(model="acts_form13_x", lora_adapter="acts_form13_x")
    mp.setattr(ts, "restart_vllm", lambda: True)

    result = _apply(rf, "qwen3-vl")

    assert result["status"] == "OK"
    assert state["neural"]["model"] == "qwen3-vl" and state["neural"]["lora_adapter"] == ""


def test_training_start_rebuilds_dataset_before_stopping_vllm(monkeypatch, tmp_path):
    """Обучение собирает датасет само; сбой сборки не должен останавливать vLLM."""
    import asyncio

    from services import training_service

    monkeypatch.setenv("TRAINING_ENABLED", "true")
    script = tmp_path / "train.sh"
    script.write_text("#!/bin/bash\n")
    calls = []

    async def failing_prepare():
        calls.append("prepare")
        return "Недостаточно финализированных разметок"

    monkeypatch.setattr(training_service, "TRAIN_SCRIPT", str(script))
    monkeypatch.setattr(training_service, "_model_dir_problem", lambda path: None)
    monkeypatch.setattr(training_service, "prepare_dataset", failing_prepare)
    monkeypatch.setattr(training_service, "stop_vllm_for_training", lambda: calls.append("stop_vllm"))

    ok, message = asyncio.run(training_service.TrainingManager().start(labels_count=3))

    assert ok is False and "Недостаточно" in message
    assert calls == ["prepare"]


def test_training_disabled_in_target_runtime(monkeypatch):
    from services import training_service

    monkeypatch.delenv("TRAINING_ENABLED", raising=False)
    ok, message = asyncio.run(training_service.TrainingManager().start(labels_count=3))

    assert ok is False and "legacy-gpu" in message
    assert asyncio.run(training_service.maybe_auto_retrain()) is False


def test_prepare_dataset_builds_from_files_and_operator_samples(monkeypatch):
    import asyncio

    from services import dataset_service, training_service
    import database

    used = []

    async def operator():
        return [(None, {"meta": {"sample_id": 7}}), (None, {"meta": {"sample_id": 9}})]

    async def mark(ids):
        used.extend(ids)

    seen = {}

    def build(extra):
        seen["extra"] = extra
        return {"status": "OK", "message": "ok"}

    monkeypatch.setattr(dataset_service, "load_operator_labels", operator)
    monkeypatch.setattr(dataset_service, "build_dataset", build)
    monkeypatch.setattr(database, "mark_finetuning_used", mark)

    assert asyncio.run(training_service.prepare_dataset()) is None
    assert len(seen["extra"]) == 2 and used == [7, 9]

    monkeypatch.setattr(dataset_service, "build_dataset", lambda extra: {"status": "ERROR", "message": "мало"})
    assert asyncio.run(training_service.prepare_dataset()) == "мало"
