# Проверка прежнего GPU-стенда

Документ относится только к `docker-compose.legacy-gpu.yml` с профилем `legacy-gpu`; основной CPU-only runtime GPU не использует.

## Быстрая проверка

Запустите из корня проекта:

```bash
bash scripts/check_gpu_runtime.sh
```

Скрипт проверит:

- доступность NVIDIA GPU;
- Docker;
- NVIDIA Container Toolkit;
- наличие модели;
- корректность Docker Compose конфигурации;
- запуск контейнеров;
- healthcheck API;
- доступность vLLM.

## Ручной запуск проверки

1. Проверить GPU:

```bash
nvidia-smi
```

2. Проверить GPU внутри Docker:

```bash
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

3. Проверить модель:

```bash
ls -la ${MODEL_HOST_DIR:-./models/Qwen3-VL-8B-Instruct}
```

4. Собрать и запустить:

```bash
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu build api frontend vllm
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu up -d db vllm api frontend nginx
```

5. Проверить состояние:

```bash
docker compose ps
curl -k https://localhost/health
curl http://localhost:8001/v1/models
```

6. Посмотреть логи:

```bash
docker compose logs --tail=100 api
docker compose logs --tail=100 vllm
```

## Если проверка не прошла

- Ошибка `no NVIDIA GPU` означает проблему с драйвером или NVIDIA Container Toolkit.
- Ошибка `model is not found` означает, что неправильно задан `MODEL_HOST_DIR` или модель не скопирована.
- Ошибка vLLM `CUDA out of memory` означает нехватку VRAM или слишком большой `max-model-len`.
- Ошибка API `/health` чаще всего означает проблему с PostgreSQL или переменными `.env`.
