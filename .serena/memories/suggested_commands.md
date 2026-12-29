# Commands

- Dev без GPU через платформенный шлюз: `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db api nginx frontend` → UI `https://localhost`.
- Mac без GPU через платформенный шлюз: `./scripts/mac_start.sh`; `docker-compose.mac.yml` + `config/config.mac.yaml`.
- Прежний GPU-стенд: `docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu up -d` (или `./scripts/start.sh --gpu`).
- Production: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`; секреты: `python scripts/generate_secrets.py`, отдельно задаётся `LLM_GATEWAY_API_KEY`.
- Health: `curl --cacert <CA> https://localhost/health`; проверка прежнего GPU-контура: `bash scripts/check_gpu_runtime.sh`.
- Backend-тесты: `python -m pytest docker/api/tests/ -v` (conftest добавляет `docker/api` в sys.path).
- API smoke/e2e против запущенного стека: `python scripts/test_api.py`, `python scripts/e2e_test.py`.
- Frontend: `cd frontend && npm run dev` / `npm run build`.
- Восстановление БД: по `docs/disaster_recovery.md`, без прямого импорта поверх рабочей базы.
- Darwin: нет `timeout` (GNU coreutils не установлены); `sed -i ''` вместо `sed -i`.
- Для основного runtime адрес и модель задаются `LLM_GATEWAY_BASE_URL`/`LLM_GATEWAY_MODEL`; прежние `VLLM_URL`/`VLLM_MODEL` используются только в `legacy-gpu`.
