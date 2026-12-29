# Онбординг: карта проекта для нового агента

Актуализировано 04.12.2026 по исходникам и решениям владельца. Начните здесь; для первого знакомства запуск сервисов и загрузка весов не нужны.

## 1. Что это за проект

Система распознает фотографии бумажных актов с помощью VLM, преобразует их в структурированный JSON, проверяет поля и возвращает результат внешней системе «Стройбат». Веб-интерфейс позволяет просматривать и исправлять акты, размечать изображения, собирать датасет и запускать дообучение.

Текущая базовая форма — Форма-15: лицевая сторона «Заказ-наряд» и оборот «Акт приемки-сдачи». Прежние модели обучались на Форме-13; ее код, промпты, данные и результаты сохранены. Эти формы нельзя считать взаимозаменяемыми. Схемы: [stage1_demo/FORM_SCHEMAS.md](stage1_demo/FORM_SCHEMAS.md).

**Решение о модели (07.12.2026):** переход на Qwen3.8-27B (нативная VLM, FP8) с LoRA-адаптером `qwen3.8-ocr` на общей LLM-платформе; Qwen3-VL выводится из эксплуатации. Подтверждённый стек миграции (версии vLLM, обучение, регламент замены адаптера) — [docs/architecture.md](docs/architecture.md) §6.4. Прежние ссылки на скачивание моделей передаются владельцем отдельно. Подробнее: [.serena/memories/model_history.md](.serena/memories/model_history.md).

## 2. Прочитать за 10–15 минут

Для работы по основному плану дополнительно обязательны [AGENTS.md](AGENTS.md), [порядок ведения задач](docs/plan-process.md), [методика тестирования](docs/plan-testing.md) и применимая карточка [implementation-plan.md](docs/implementation-plan.md).

1. Этот файл — назначение, компоненты и карта данных.
2. [docs/architecture.md](docs/architecture.md) — текущая и целевая архитектура, версии зависимостей, сайзинг.
3. [FORM_SCHEMAS.md](stage1_demo/FORM_SCHEMAS.md) и [LABELING_GUIDE.md](stage1_demo/LABELING_GUIDE.md) — поля форм и правила разметки.
4. [router_stroybat.py](docker/api/router_stroybat.py) — основной запрос; [ocr_service.py](docker/api/services/ocr_service.py) — обращение к модели.
5. [config.yaml](config/config.yaml), [.env.example](.env.example), [docker-compose.yml](docker-compose.yml) — настройки и связи сервисов.
6. Для выбранной задачи — соответствующая строка таблицы ниже. Не нужно читать все отчеты и веса моделей.

## 3. Из чего состоит

| Компонент | Где смотреть | Назначение |
|---|---|---|
| Backend: Python / FastAPI | `docker/api/server.py`, `router_*.py` | Точка входа, API, авторизация, акты, разметка, обучение, настройки, аудит |
| Схемы API | `docker/api/models.py` | Pydantic-модели запросов и ответов |
| Распознавание | `docker/api/services/ocr_service.py`, `prompt_template.py` | Выбор промпта, вызовы VLM, обработка ответов |
| Подготовка и нормализация | `services/image_quality.py`, `postprocess.py`, `sheet_service.py`, `form_schema.py` внутри `docker/api/` | Качество изображения, поля, таблицы и схемы форм |
| Проверки | `docker/api/services/validation_service.py`, `verification_service.py`, `confidence_service.py` | Валидация, сверка с заявкой, уверенность |
| Хранилище | `docker/api/database.py`, `docker/db/init.sql` | PostgreSQL через asyncpg, исходная схема и миграции в коде |
| Датасет и обучение | `docker/api/services/dataset_service.py`, `training_service.py`, `router_finetuning.py` | Подготовка данных, запуск обучения, история и подключение модели |
| Frontend: React / Vite / Tailwind | `frontend/src/App.jsx`, `pages/`, `components/`, `contexts/` | Маршруты, страницы, общие элементы, авторизация и тема |
| API-клиент UI | `frontend/src/api/client.js` | Обращения frontend к backend |
| Инфраструктура | `docker-compose*.yml`, `docker/nginx/`, `docker/vllm/` | Сервисы, HTTPS, проксирование и GPU-сервинг |
| Конфигурация | `config/`, `.env.example`, `docker/api/services/settings_service.py` | Runtime-настройки, переменные окружения, сохранение настроек из UI |
| Демо интеграции | `web/stub-stroybat.html` | Ручная отправка акта через браузер |
| Проверки кода | `docker/api/tests/` | Backend-тесты; frontend собирается через Vite |

Точные зависимости смотреть в `docker/api/requirements.txt`, `frontend/package.json` и Dockerfile; версии в старых заметках могут отличаться.

## 4. Как проходят данные

```text
Стройбат / демо-страница
  → POST /process-act: фото + идентификаторы + необязательный stroybat_data
  → проверка API-ключа, запроса и изображения
  → OCR/VLM → нормализация полей
  → валидация; при включенной сверке — сравнение с заявкой
  → сохранение фото и результата → JSON-ответ
  → оператор просматривает/исправляет результат в UI
  → разметка и подтвержденные исправления → сборка датасета → обучение
```

Сверка уже реализована: `router_stroybat.py` использует `verify_mode` (`off`, `shadow`, `on`), `recognize_with_reference` и `build_verification`. В режиме со справочником используются чтения с подсказкой и без нее. Подробности: [docs/hint_verification.md](docs/hint_verification.md). Реализованный механизм не означает, что весь бизнес-контракт интеграции окончательно согласован.

Сборка датасета и запуск обучения — отдельные операции; не предполагать, что все последние исправления автоматически вошли в обучающий набор. Проверять `router_finetuning.py` и `training_service.py`.

## 5. Где данные и результаты

| Путь | Содержимое |
|---|---|
| `stage1_demo/acts_train/`, `acts_demo/` | Обучающие и демонстрационные изображения |
| `stage1_demo/acts_form15_back/` | Обороты Формы-15 |
| `stage1_demo/labels/`, `labels_back/` | JSON-разметка и пустые шаблоны |
| `stage1_demo/prompts/` | Промпты по формам и примеры значений |
| `stage1_demo/dataset/` | Подготовленные наборы и логи обучения |
| `stage1_demo/results/`, `eval/` | Предсказания, оценки и материалы проверок |
| `stage1_demo/archive_form13/` | Архив данных прежней Формы-13 |
| `static/acts/` | Фото обработанных актов |
| `new_act/` | Дополнительные фотографии |
| `Проверка_эталонов_Форма-13/`, `Проверка_эталонов_Форма-15/`, `reports/` | Контрольные материалы, таблицы и отчеты |
| `backups/` | Дамп БД и сохраненные наборы данных |
| `models/` | Прежние базовая/дообученная/MLX-модели, адаптеры и checkpoints |
| `.serena/memories/` | Память агента; корневая заметка — `core.md` |
| `.serena/claude_tmp/`, `frontend/node_modules/` | Локальные инструменты и установленные зависимости |

Многие данные и веса исключены из Git, но присутствуют в рабочей папке. Состав Git-репозитория и полного архива различается. По заявлению владельца данные актов вымышленные и тестовые; их нужно сохранить для контроля качества распознавания. Не заменять и не обезличивать их при подготовке передачи. Из архива исключаются `.env` и `.git`; ссылки на прежние модели передаются отдельно. Не удалять локальные веса автоматически.

## 6. Куда идти с конкретной задачей

| Задача | Начальные файлы |
|---|---|
| Заменить модель | `services/ocr_service.py` внутри `docker/api/`, `config/`, `docker/vllm/entrypoint.sh`, [docs/architecture.md](docs/architecture.md) §6.4 (подтверждённый стек); инструкция для текущего стенда — [docs/archive/model_switching.md](docs/archive/model_switching.md) |
| Адаптировать обучение | `scripts/finetune_stage1_form15.sh`, `docker/api/services/training_service.py`, `dataset_service.py`, `scripts/stage1_build_dataset.py` |
| Изменить схему/промпт | `stage1_demo/FORM_SCHEMAS.md`, `stage1_demo/prompts/`, `docker/api/services/form_schema.py`, `models.py`, `validation_service.py` |
| Проверить качество распознавания | `scripts/stage1_run_ocr.py`, `stage1_evaluate.py`, `stage1_compare.py`, `stage1_report_xlsx.py` в `scripts/` |
| Исследовать сверку с заявкой | `docs/hint_verification.md`, `docker/api/services/verification_service.py`, `scripts/stage1_verify_scenarios.py` |
| Исправить экран | `frontend/src/pages/` и соответствующий `docker/api/router_*.py` |
| Понять внешний контракт | `docs/stroybat_api_contract.md`, `docker/api/router_stroybat.py`, `models.py` |
| Развернуть окружение | `INSTALLATION.md`, [docs/architecture.md](docs/architecture.md) §6.3–7, `HTTPS_SETUP.md`, соответствующий Compose override |

Пути к модели, формат диалога/изображений, шаблон обучения и параметры LoRA могут зависеть от прежнего Qwen3-VL. Смена имени модели сама по себе не подтверждает совместимость. Контрольные данные и результаты прежних прогонов нужны для сравнения; качество новой модели измеряется отдельно.

## 7. Запуск и проверки

### Установка зависимостей после распаковки

Архив передачи содержит исходники и тестовые данные, но не установленные библиотеки, виртуальные окружения, кэши или сборку frontend. Память `.serena/memories/` сохраняется; `.serena/claude_tmp/` и `.serena/cache/` не передаются. Также исключены `.env`, `.git` и прежние веса из `models/`; ссылки на веса владелец дает отдельно. Исходная рабочая папка при упаковке не очищается.

- Docker: зависимости устанавливаются при сборке по `docker/api/Dockerfile` и `frontend/Dockerfile`. Нужны Docker Compose, сеть и достаточно места. Основной образ API — CPU-only; прежний стек Qwen3-VL/LLaMA-Factory сохранён только в `Dockerfile.legacy-gpu` и `docker-compose.legacy-gpu.yml`. Для Qwen3.8 требуется миграция обучения по [архитектуре](docs/architecture.md) §6.2/§6.4.
- Локальный frontend: в `frontend/` выполнить `npm ci`, затем `npm run build` или `npm run dev`. Версия Node в Dockerfile — 22.
- Локальный backend: создать отдельное окружение, например `python3.12 -m venv .venv`, затем `.venv/bin/python -m pip install -r docker/api/requirements.txt`. Для тестов использовать `.venv/bin/python -m pytest docker/api/tests/`. Этот requirements-файл описывает API, а не стек GPU-обучения; дополнительные зависимости прежнего обучения заданы в `Dockerfile.legacy-gpu`.
- Локальные dev-режимы на малой модели (Ollama/MLX 8-бит) выведены: инференс — через платформенный шлюз (dev-ключ), см. [docs/architecture.md](docs/architecture.md) §6.3. Историческая инструкция — [docs/archive/mac_setup.md](docs/archive/mac_setup.md).

Перед запуском создать собственный `.env` по `.env.example`; `python3 scripts/generate_secrets.py` печатает новые значения, которые нужно перенести в `.env`. Выбрать и настроить модель/сервер. Для запуска прежней конфигурации потребуются соответствующие веса.

- Основной CPU-only runtime: `docker-compose.yml`; production-ограничения — `docker-compose.prod.yml`, dev через платформенный шлюз — `docker-compose.dev.yml`, Mac — `docker-compose.mac.yml`.
- Прежний GPU-стенд: `docker-compose.legacy-gpu.yml` с обязательным профилем `legacy-gpu`; ему нужны локальные веса Qwen3-VL и NVIDIA.
- По текущему Compose внешний nginx: HTTPS 443, HTTP 80; порты переопределяются окружением. API, frontend и PostgreSQL доступны только во внутренней сети. В прежнем стенде vLLM использует `vllm:8000` и `127.0.0.1:8001` на хосте.
- Часть настроек читается из YAML и может перекрывать env. Для конкретного параметра смотреть `settings_service.py` и место использования, а не предполагать единый порядок приоритетов.

Из корня, в подготовленном Python-окружении с зависимостями:

```bash
python -m pytest docker/api/tests/
```

Frontend, после установки зависимостей по lock-файлу:

```bash
cd frontend
npm run build
```

`scripts/test_api.py` и `scripts/e2e_test.py` обращаются к запущенным сервисам: это не автономные unit-тесты. Команды обучения и оценки сначала изучать через код/`--help`, затем запускать с явными входными данными и отдельным именем результата.

## 8. Что считать актуальным

- Решения о новой модели и передаче: этот файл и `model_history.md`.
- Реальное поведение: код, конфигурации, схемы и тесты. Старые `STATUS.md`, `STAGES*.md`, `START_HERE.md`, `HANDOFF.md` и заметки памяти содержат исторические планы и могут отставать; устаревшие документы перенесены в `docs/archive/`.
- В старых материалах встречаются Форма-13 как текущая, отсутствующий `finetune_stage1_form13.sh`, учетные данные старого стенда и обещание готовых весов/секретов в пакете. Не переносить эти предположения в новое окружение.
- Для ограничений и планов: `docs/known_issues.md` (включая «Исправить перед деплоем»), `docs/architecture.md` §5; утверждения о неисправностях проверять по текущему коду. Карта всех документов — `docs/INDEX.md`.

Первый результат нового агента: определить нужную форму и задачу, найти соответствующие входные данные и код, зафиксировать конфигурацию новой модели после выбора и только затем менять реализацию. Первичное знакомство не требует изменения контрольных данных, восстановления БД или запуска обучения.
