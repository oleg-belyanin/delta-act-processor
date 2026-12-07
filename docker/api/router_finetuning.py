import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from database import mark_finetuning_used
from services.dataset_service import build_dataset, finalized_labels, load_operator_labels
from services.settings_service import get_neural, update_neural
from services import training_service
from utils.auth import require_role

router = APIRouter()
_require_admin = Depends(require_role("admin"))


class ApplyModelIn(BaseModel):
    model: str


@router.get("/finetuning/dataset", dependencies=[_require_admin])
async def get_dataset(limit: int = 100):
    labels = finalized_labels() + await load_operator_labels()
    items = []
    for idx, (path, data) in enumerate(labels, start=1):
        if idx > limit:
            break
        target = data.get("target", {}) or {}
        meta = data.get("meta", {}) or {}
        items.append({
            "id": idx,
            "image": (data.get("image") or "").replace("\\", "/"),
            "act_number": target.get("act_number"),
            "engineer_id": meta.get("engineer_id"),
            "created_at": meta.get("created_at"),
            "used_for_training": True,
            "status": meta.get("status"),
        })
    return {"total": len(labels), "items": items}


@router.post("/finetuning/trigger", dependencies=[_require_admin])
async def trigger_finetuning():
    operator = await load_operator_labels()
    result = build_dataset(operator)
    if result["status"] == "ERROR":
        return result
    await mark_finetuning_used([d["meta"]["sample_id"] for _, d in operator])
    result["message"] += " Можно запускать обучение."
    return result


@router.post("/finetuning/train", dependencies=[_require_admin])
async def start_training():
    labels = finalized_labels() + await load_operator_labels()
    ok, payload = await training_service.manager.start(labels_count=len(labels))
    if not ok:
        return {"status": "ERROR", "message": payload}
    return {"status": "OK", "job": payload}


@router.get("/finetuning/train/status", dependencies=[_require_admin])
async def training_status():
    entry = await training_service.manager.finalize_if_done()
    status = training_service.manager.status()
    last = None
    history = training_service.get_history()
    if history:
        last = history[0]
    return {"current": status, "just_finished": entry, "last": last}


@router.get("/finetuning/history", dependencies=[_require_admin])
async def training_history():
    return {"items": training_service.get_history()[:20]}


BASE_MODEL_NAME = "qwen3-vl"  # имя базовой модели в vLLM (--served-model-name)


def _adapter_problem(name: str) -> str | None:
    """Почему адаптер нельзя подключать, или None. Имя — каталог в models/ (в vLLM он же имя модели)."""
    if "/" in name or "\\" in name or name in {".", ".."}:
        return "Некорректное имя модели"
    path = training_service.MODEL_DIR / name
    if not path.is_dir():
        return f"Каталог адаптера не найден: {name}"
    if not (path / "adapter_model.safetensors").is_file():
        return f"В каталоге {name} нет весов адаптера (adapter_model.safetensors). Обучение не завершилось или веса не сохранены"
    return None


@router.post("/finetuning/apply-model", dependencies=[_require_admin])
async def apply_model(body: ApplyModelIn):
    """Подключает LoRA-адаптер (или возвращает базовую модель).

    В vLLM база и адаптер — разные имена модели, а адаптер подгружается только при старте,
    поэтому нужно одновременно сменить lora_adapter и model в настройках и перезапустить vLLM.
    Если перезапустить не удалось, настройки откатываются — распознавание не должно оставаться на несуществующем имени.
    """
    name = (body.model or "").strip()
    if not name:
        return {"status": "ERROR", "message": "Имя модели не указано"}
    use_base = name == BASE_MODEL_NAME
    if not use_base:
        problem = _adapter_problem(name)
        if problem:
            return {"status": "ERROR", "message": problem}

    previous = get_neural()

    def store(model: str, adapter: str) -> None:
        update_neural(model, adapter, previous.get("max_tokens", 0),
                      previous.get("max_image_side", 0), previous.get("region_passes"))

    store(BASE_MODEL_NAME if use_base else name, "" if use_base else name)
    if not await asyncio.to_thread(training_service.restart_vllm):
        store(previous.get("model", ""), previous.get("lora_adapter", ""))
        return {"status": "ERROR", "message": "Не удалось перезапустить vLLM, настройки модели не изменены. Перезапустите контейнер vllm вручную и повторите"}
    label = "базовая модель" if use_base else f"адаптер «{name}»"
    return {
        "status": "OK",
        "message": f"Подключена {label}. vLLM перезапускается (1–3 минуты), распознавание на это время недоступно",
        "model": BASE_MODEL_NAME if use_base else name,
    }


@router.get("/finetuning/current-model", dependencies=[_require_admin])
async def current_model():
    return {"model": get_neural().get("model", "")}