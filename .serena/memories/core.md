# act_processor — core

Первое знакомство: `ONBOARDING.md` в корне — карта компонентов, данных, поток обработки, порядок чтения и расхождения со старыми инструкциями. Решения о прежних моделях и новом обучении: `mem:model_history`.

OCR/VLM-распознавание фото бумажных актов → валидация/сверка → JSON для Стройбата; оператор правит акты в веб-UI, подтверждённые данные идут в датасет. Текущая базовая форма — Форма-15; прежние Qwen3-VL-модели обучались на Форме-13, дальнейшее обучение планируется на другой модели.

## Source map
- `docker/api/` — backend FastAPI (плоские модули, импорт без пакета: `from database import ...`). Details: `mem:backend/core`
- `frontend/` — React SPA (Vite, JSX, Tailwind). Details: `mem:frontend/core`
- `docker/db/init.sql` — исходная схема PostgreSQL; инкрементальные изменения — список `MIGRATIONS` в `docker/api/database.py`
- `docker/nginx/` — reverse proxy :8088 (единственная внешняя точка); `docker/vllm/` — сервинг модели
- `config/config.yaml` — runtime-настройки (монтируется rw в api; UI настроек пишет сюда). 0/''/null = «брать дефолт из кода/env»
- `stage1_demo/` — промпты (`prompts/`, монтируются в api `/app/prompts`), разметка `labels/*.json`, датасет, обучающие фото
- `scripts/` — start/stop, обучение (`finetune_stage1_form15.sh` — текущий дефолт API), stage1_* утилиты датасета/оценки, `test_api.py`/`e2e_test.py`
- `web/stub-stroybat.html` — демо-отправка акта; `docs/` — пользовательская/IT документация (рус.)
- `models/` (gitignored, исключена из Serena) — прежние модели и LoRA-артефакты. История моделей, смена модели для дальнейшего обучения и отдельная передача ссылок: `mem:model_history`

## Invariants
- Реальные акты/фото/веса/датасет не коммитятся (`.gitignore`); `.env` содержит секреты
- Все тексты, комментарии, docs — на русском
- Временные файлы агентов — только в `.serena/claude_tmp/`

Stack/versions: `mem:tech_stack`. Commands: `mem:suggested_commands`. Style: `mem:conventions`. Done-checklist: `mem:task_completion`.
