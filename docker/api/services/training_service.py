import asyncio
import logging
import os
import json
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("act_processor.training")

TRAIN_SCRIPT = os.getenv("FINETUNE_SCRIPT", "/app/scripts/finetune_stage1_form15.sh")
TRAIN_LOG_DIR = Path(os.getenv("FINETUNE_LOG_DIR", "/app/dataset/training_logs"))
MODEL_DIR = Path(os.getenv("FINETUNE_MODEL_DIR", "/app/models"))
HISTORY_FILE = TRAIN_LOG_DIR / "history.json"


def training_enabled() -> bool:
    return os.getenv("TRAINING_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_history() -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    try:
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_history(history: list[dict]) -> None:
    TRAIN_LOG_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")


def _script_env(output_dir: str) -> dict:
    env = os.environ.copy()
    env.update({
        "MODEL_PATH": os.getenv("FINETUNE_BASE_MODEL", "Qwen/Qwen3-VL-8B-Instruct"),
        "DATASET_DIR": os.getenv("DATASET_DIR", "/app/dataset"),
        "OUTPUT_DIR": output_dir,
        "LLAMA_FACTORY_DIR": os.getenv("LLAMA_FACTORY_DIR", "/opt/LLaMA-Factory"),
        "PYTHONUNBUFFERED": "1",
        # Qwen3-VL требует transformers >= 4.55, но LLaMA-Factory 0.9.3
        # разрешает только <=4.52.4. Скипаем проверку — несовместимость маловероятна.
        "DISABLE_VERSION_CHECK": "1",
    })
    return env


def _model_dir_problem(path: Path) -> str | None:
    if not path.exists():
        return f"Базовая модель не найдена: {path}. Проверьте BASE_MODEL_HOST_DIR в .env и volume /app/models_base/Qwen3-VL-8B."
    if not path.is_dir():
        return f"Путь базовой модели не является папкой: {path}"
    if not (path / "config.json").exists():
        return f"В папке базовой модели нет config.json: {path}. Проверьте, что смонтирована именно папка модели."
    has_weights = any(path.rglob("*.safetensors")) or any(path.rglob("*.bin"))
    if not has_weights:
        return f"В папке базовой модели не найдены веса (.safetensors/.bin): {path}. Без них обучение не запустится."
    return None


async def prepare_dataset() -> str | None:
    """Пересобирает датасет из разметки и правок операторов перед обучением. None — готово, иначе причина отказа.

    Раньше обучение шло на том, что уже лежало в dataset/: правки операторов попадали в обучение только после
    отдельного нажатия «Подготовить датасет». Теперь обучение (кнопка и авто-обучение) собирает датасет само."""
    from database import mark_finetuning_used
    from services.dataset_service import build_dataset, load_operator_labels

    operator = await load_operator_labels()
    result = await asyncio.to_thread(build_dataset, operator)
    if result["status"] == "ERROR":
        return result["message"]
    await mark_finetuning_used([d["meta"]["sample_id"] for _, d in operator])
    return None


class TrainingManager:
    def __init__(self) -> None:
        self.current: dict[str, Any] | None = None
        self.process: asyncio.subprocess.Process | None = None
        self.log_path: Path | None = None
        self._lock = asyncio.Lock()

    async def start(self, labels_count: int) -> tuple[bool, str | dict]:
        async with self._lock:
            if not training_enabled():
                return False, "Обучение доступно только в прежнем GPU-контуре (профиль legacy-gpu)"
            if self.process and self.process.returncode is None:
                return False, "Обучение уже запущено"

            if not Path(TRAIN_SCRIPT).exists():
                return False, f"Скрипт обучения не найден: {TRAIN_SCRIPT}"

            base_model = Path(os.getenv("FINETUNE_BASE_MODEL", "/app/models_base/Qwen3-VL-8B"))
            problem = _model_dir_problem(base_model)
            if problem:
                return False, problem

            problem = await prepare_dataset()  # до остановки vLLM: сбой сборки не должен гасить распознавание
            if problem:
                return False, problem

            # Обучение и vLLM не делят одну карту — гасим vLLM заранее.
            # subprocess синхронный — выносим в thread, чтобы не морозить event loop.
            await asyncio.to_thread(stop_vllm_for_training)

            job_id = uuid.uuid4().hex[:12]
            model_name = f"acts_form15_{job_id}"
            output_dir = str(MODEL_DIR / model_name)
            TRAIN_LOG_DIR.mkdir(parents=True, exist_ok=True)
            log_path = TRAIN_LOG_DIR / f"train_{job_id}.log"

            try:
                # скрипт может быть примонтирован с Windows-хоста с CRLF-переносами —
                # прогоняем через tr, чтобы bash не падал на '\r'
                with log_path.open("wb") as log_file:
                    self.process = await asyncio.create_subprocess_exec(
                        "bash", "-c", f"bash <(tr -d '\\r' < \"{TRAIN_SCRIPT}\")",
                        stdout=log_file,
                        stderr=asyncio.subprocess.STDOUT,
                        env=_script_env(output_dir),
                    )
                # vLLM будет поднят в finalize_if_done() при опросе статуса фронтендом
            except Exception as exc:
                return False, f"Не удалось запустить обучение: {exc}"

            self.log_path = log_path
            self.current = {
                "job_id": job_id,
                "model_name": model_name,
                "output_dir": output_dir,
                "labels_count": labels_count,
                "started_at": _utcnow(),
            }
            logger.info("Training job %s started (pid=%s)", job_id, self.process.pid)
            return True, self.status()

    def _tail(self, lines: int = 40) -> list[str]:
        if not self.log_path or not self.log_path.exists():
            return []
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        except Exception:
            return []

    def status(self) -> dict:
        job = self.current or {}
        running = bool(self.process and self.process.returncode is None)
        tail = self._tail(40)

        eval_loss = None
        for line in reversed(tail):
            m = re.findall(r"eval_loss[^\d]*([\d.]+)", line)
            if m:
                eval_loss = float(m[-1])
                break

        train_loss = None
        for line in reversed(tail):
            if "eval_loss" in line:
                continue
            m = re.findall(r"'loss': ?([\d.]+)", line)
            if m:
                train_loss = float(m[-1])
                break

        epoch = None
        for line in reversed(tail):
            m = re.findall(r"epoch[^\d]*([\d.]+)", line)
            if m:
                epoch = float(m[-1])
                break

        return {
            "job_id": job.get("job_id"),
            "status": "running" if running else ("idle" if not job else "finished"),
            "returncode": self.process.returncode if self.process else None,
            "model_name": job.get("model_name"),
            "labels_count": job.get("labels_count"),
            "started_at": job.get("started_at"),
            "eval_loss": eval_loss,
            "train_loss": train_loss,
            "epoch": epoch,
            "log_tail": tail[-15:],
        }

    async def finalize_if_done(self) -> dict | None:
        if not (self.process and self.process.returncode is not None and self.current):
            return None
        job = self.current
        rc = self.process.returncode
        entry = {
            "job_id": job["job_id"],
            "model_name": job["model_name"],
            "output_dir": job["output_dir"],
            "labels_count": job.get("labels_count"),
            "started_at": job.get("started_at"),
            "finished_at": _utcnow(),
            "returncode": rc,
            "ok": rc == 0,
            "eval_loss": self.status().get("eval_loss"),
        }
        history = _read_history()
        history.append(entry)
        _save_history(history[-50:])
        self.current = None
        self.process = None
        # Обучение завершено — возвращаем vLLM в строй (subprocess — в thread).
        await asyncio.to_thread(start_vllm_after_training)
        return entry


manager = TrainingManager()


# --- управление vLLM вокруг обучения -----------------------------------------
# На одной видеокарте vLLM (~16 ГБ весов + KV-кэш) и обучение 8B-модели не
# умещаются одновременно. Поэтому перед стартом обучения vLLM гасится, а после
# завершения — снова поднимается. Docker API доступен через docker-proxy (DOCKER_HOST), только stop/start/restart.

def _run_docker(args: list[str]) -> str | None:
    if not shutil.which("docker"):
        logger.warning("docker CLI недоступен — не могу переключить vLLM")
        return None
    try:
        proc = subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=120
        )
        if proc.returncode != 0:
            logger.warning("docker %s -> %s", args, proc.stderr.strip())
            return None
        return proc.stdout.strip()
    except Exception as exc:  # pragma: no cover - защита от падения обучения
        logger.warning("docker call failed: %s", exc)
        return None


def _vllm_container() -> str | None:
    return _run_docker([
        "ps", "-a",
        "--filter", "label=com.docker.compose.service=vllm",
        "--format", "{{.Names}}",
    ])


def stop_vllm_for_training() -> None:
    name = _vllm_container()
    if not name:
        return
    logger.info("Останавливаю vLLM (%s) перед обучением", name)
    _run_docker(["stop", name])


def start_vllm_after_training() -> None:
    name = _vllm_container()
    if not name:
        logger.warning("Не найден контейнер vLLM — не могу перезапустить")
        return
    logger.info("Поднимаю vLLM (%s) после обучения", name)
    _run_docker(["start", name])


def restart_vllm() -> bool:
    """Перезапуск vLLM (нужен, чтобы он перечитал neural_network.lora_adapter из config.yaml)."""
    name = _vllm_container()
    if not name:
        logger.warning("Не найден контейнер vLLM — не могу перезапустить")
        return False
    logger.info("Перезапускаю vLLM (%s)", name)
    return _run_docker(["restart", name]) is not None


def get_history() -> list[dict]:
    return list(reversed(_read_history()))


async def maybe_auto_retrain(trigger: str = "auto") -> bool:
    """Если авто-обучение включено и накопилось ≥N новых финализированных разметок — запустить."""
    if not training_enabled():
        return False
    try:
        from services.settings_service import get_training
        from services.dataset_service import finalized_labels, load_operator_labels

        cfg = get_training()
        if not cfg.get("auto_retrain_enabled"):
            return False
        if manager.process and manager.process.returncode is None:
            return False

        ready = len(finalized_labels()) + len(await load_operator_labels())
        last_ok = next((h for h in get_history() if h.get("ok")), None)
        last_count = (last_ok or {}).get("labels_count") or 0
        new_labels = ready - last_count if last_ok else ready

        if new_labels >= max(1, cfg.get("min_new_labels", 5)):
            ok, payload = await manager.start(labels_count=ready)
            logger.info("Auto-retrain (%s) new_labels=%s: %s", trigger, new_labels, payload if not ok else "started")
            return ok
    except Exception as exc:
        logger.warning("Auto-retrain check failed: %s", exc)
    return False


SCHEDULER_STATE_FILE = TRAIN_LOG_DIR / "scheduler_state.json"


async def scheduled_check() -> None:
    """Планировщик: если задано время авто-обучения (HH:MM) — запускать раз в сутки в это время."""
    from services.settings_service import get_training

    cfg = get_training()
    if not cfg.get("auto_retrain_enabled"):
        return
    time_str = (cfg.get("auto_retrain_time") or "").strip()
    if not time_str:
        return  # без времени — обучение запускается сразу при накоплении (см. финализацию)

    # время задаётся админом в локальном времени сервера
    now = datetime.now()
    try:
        hh, mm = (int(x) for x in time_str.split(":"))
        scheduled_at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except (ValueError, TypeError):
        logger.warning("Некорректное время авто-обучения: %r (ожидается HH:MM)", time_str)
        return

    # запускаем, если время наступило (>=), а не только в точную минуту — иначе
    # дрейф сна планировщика мог пропустить запуск
    if now < scheduled_at:
        return

    state = {}
    if SCHEDULER_STATE_FILE.exists():
        try:
            state = json.loads(SCHEDULER_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    today = now.strftime("%Y-%m-%d")
    if state.get("last_run_date") == today:
        return

    started = await maybe_auto_retrain(trigger="scheduled")
    if started:
        SCHEDULER_STATE_FILE.write_text(json.dumps({"last_run_date": today}), encoding="utf-8")
