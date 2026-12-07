# Commands

- Dev без GPU (Mac, Ollama на хосте :11434): `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db api nginx frontend` → UI http://localhost:8088 (admin/admin)
- GPU-сервер: `docker compose build api frontend vllm`; `docker compose --profile gpu up -d` (или `./scripts/start.sh`, `stop.sh`, `restart.sh`)
- Production: `docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile gpu up -d`; секреты: `python scripts/generate_secrets.py`
- Health: `curl http://localhost:8088/health`; GPU-проверка: `bash scripts/check_gpu_runtime.sh`
- Backend-тесты: `python -m pytest docker/api/tests/` (conftest добавляет `docker/api` в sys.path и стабит yaml)
- API smoke/e2e против запущенного стека: `python scripts/test_api.py`, `python scripts/e2e_test.py`
- Frontend: `cd frontend && npm run dev` (порт 3000, proxy на :8000) / `npm run build`
- Восстановление БД: `docker compose exec -T db psql -U acts acts < backups/backup_acts.sql`
- Darwin: нет `timeout` (GNU coreutils не установлены); `sed -i ''` вместо `sed -i`
- Mac (MLX, обученная модель): `./scripts/mac_setup.sh` (разово), `./scripts/mac_start.sh`; `docker-compose.mac.yml` + `config/config.mac.yaml`
- Адрес/имя нейросети из `config/*.yaml` приоритетнее env (`VLLM_URL`/`VLLM_MODEL`) — переключать модель нужно отдельным config через `CONFIG_PATH`
