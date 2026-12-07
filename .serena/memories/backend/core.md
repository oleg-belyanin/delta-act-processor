# backend (docker/api)

- Entry: `server.py` — грузит `CONFIG_PATH` yaml, CORS, подключает `router_*.py` (без префиксов, nginx режет `/api`)
- `router_stroybat.py` — внешний `POST /process-act` (фото + данные Стройбата): API-key check, валидация изображения (PIL, JPEG/PNG/WEBP, ≤20 МБ), OCR → validate → `save_act`. Ответ — `StroybatResponse`
- Прочие роутеры: auth, acts, analytics, labeling, finetuning, settings, users. Доступ: `Depends(require_role("admin","operator"))` из `utils/auth.py` (JWT, bcrypt)
- `database.py` — asyncpg pool без ORM; JSONB-поля кодируются через `_json`/`decode_record`; fail-fast при падении БД; миграции = идемпотентный SQL в `MIGRATIONS` (id, sql), применяются при старте
- `models.py` — Pydantic-схемы (`RecognizedData`, `StroybatResponse`)
- `services/ocr_service.py` — вызов VLM: OpenAI-compatible (vLLM) или Ollama (dev); основной проход + региональные проходы по кропам (`REGIONS`), нормализация ключей через `KEY_ALIASES`/`ITEM_KEY_ALIASES`. Промпт из `OCR_PROMPT_FILE`/`PROMPT_DIR`
- `services/validation_service.py` — `ValidationResult` dataclass; обязательные поля по типу акта в `REQUIRED_FIELDS_BY_TYPE` (новый тип акта → добавить сюда + `ACT_TYPES`/`TYPE_PREFIXES` в router_stroybat + промпт)
- `services/dataset_service.py` / `training_service.py` — сборка JSONL-датасета из разметки и запуск LLaMA-Factory скрипта; api управляет контейнером vLLM через docker-proxy (DOCKER_HOST, только stop/start/restart)
- Настройки: env-переменные имеют приоритет/дефолты, `settings_service` читает/пишет `config.yaml`
- `stroybat_data` (JSONB) — эталон от Стройбата, пока только сохраняется; полноценная сверка — план этапа 2
- Региональные проходы (`REGIONS`) возвращают номера без печатных префиксов «СЗ»/«ОБ»; `validation_service._norm_text` префикс учитывает → ложный «submitted_mismatch». Итоги бенчмарка внешней модели: `docs/testing_results.md`
