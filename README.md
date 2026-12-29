# Система обработки актов

Первое знакомство с проектом: [ONBOARDING.md](ONBOARDING.md) — карта кода и данных, поток обработки, порядок чтения и решения о переходе на другую модель. Полная карта всей документации: [docs/INDEX.md](docs/INDEX.md). Работа агентов ведётся по [AGENTS.md](AGENTS.md) и [основному плану реализации](docs/implementation-plan.md); формат карточек и проверки описаны в [процессе](docs/plan-process.md) и [методике тестирования](docs/plan-testing.md).

**Первый запуск в закрытом контуре** — [инструкция для администраторов Windows VDI](docs/admin-first-start.md). Сначала проверяем OpenAPI v2 и RapiDoc на `http://10.77.95.68:18080/v2/docs` в доверенной сети с синтетическими данными. HTTPS на 443 сохраняется. Затем проверяем API с базовой `qwen3.8` через LiteLLM. До готовности GitLab выпуск поступает через GitHub Releases. Конечный маршрут после допуска LoRA — `qwen3.8-ocr`.

## Быстрый старт

Основной runtime работает без GPU и обращается к модели через платформенный LLM-шлюз. Перед запуском создайте `.env` по [.env.example](.env.example), задайте секреты и отдельный `LLM_GATEWAY_API_KEY`.

```bash
# Dev-запуск без GPU и локальной модели
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db api nginx frontend

# Интерфейс
# https://localhost (вход: ADMIN_USERNAME / ADMIN_PASSWORD из .env; если пароль не задан —
#   случайный пароль выводится в лог: docker compose logs api | grep администратор)
# https://localhost/stub-stroybat.html (заглушка Стройбата)
```

> Эталонные данные для будущей сверки приходят от Стройбата в том же запросе.

Production-запуск из исходников: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`. Целевая установка использует идентифицируемый AMD64-выпуск с готовыми образами и без внешних загрузок — [инструкция офлайн-поставки](docs/release.md) и [регламент обновления/отката](docs/lifecycle.md). Ежедневные копии, восстановление и сроки хранения описаны в [регламенте backup/restore](docs/backup_restore.md). Разработка и проверка без своего GPU выполняются через платформенный LLM-шлюз (dev-ключ), см. [docs/architecture.md](docs/architecture.md) §6.3.

Прежний стенд Qwen3-VL-8B и его обучение изолированы от основного runtime и запускаются только явно:

```bash
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu up -d
```

В целевой архитектуре все backend-соединения LiteLLM проходят Check Point Security Gateway: внутренние модели LLM Server используют stateful fast path без AI-инспекции, а согласованные внешние FQDN — HTTPS Inspection и AI Agent Security. Guard API дополняет проверку, но не проксирует трафик; отдельный AI-роутер не используется. Для OCR-фотографий внешний маршрут остаётся закрытым до отдельной приёмки защиты изображений и обработки ПДн. См. [схему интеграции](docs/stroybat_component_interaction.md) и [описание для ИБ](docs/security_overview.md).

## Обучение модели (этап 1)

Пошаговая инструкция по подготовке и короткому QLoRA/LoRA-обучению:

- [docs/technical_manual.md](docs/technical_manual.md) — актуальный процесс обучения
- Разметка и данные — `stage1_demo/` (см. список ниже)
- `stage1_demo/` — данные, промпты и инструкции этапа 1
  - [stage1_demo/START_HERE.md](stage1_demo/START_HERE.md)
  - [stage1_demo/LABELING_GUIDE.md](stage1_demo/LABELING_GUIDE.md)
  - [stage1_demo/SERVER_TRAINING_PREP.md](stage1_demo/SERVER_TRAINING_PREP.md)
  - [stage1_demo/FORM_SCHEMAS.md](stage1_demo/FORM_SCHEMAS.md)
  - [stage1_demo/FORM13_DK_DELTA_PRETRAINING_CHECKLIST.md](stage1_demo/FORM13_DK_DELTA_PRETRAINING_CHECKLIST.md)

Внимание: реальные акты, фото, разметки и веса модели **не хранятся в репозитории** (см. `.gitignore`).

## Структура проекта

```
act_processor_docs/
├── config/                  # Конфигурация обработки и интеграции
│   └── config.yaml
├── docker/                  # Docker-контейнеры
│   ├── api/                 # FastAPI backend, CPU-only runtime
│   │   ├── server.py        # Точка входа
│   │   ├── models.py        # Pydantic-схемы
│   │   ├── database.py      # PostgreSQL (asyncpg)
│   │   ├── router_*.py      # Роутеры API
│   │   ├── services/        # OCR, Validation, Dataset, Training
│   │   └── utils/           # Auth, helpers
│   ├── db/init.sql          # Схема БД
│   ├── nginx/nginx.conf     # Reverse proxy
│   └── vllm/                # Только прежний GPU-стенд Qwen3-VL-8B
├── frontend/                # React + Tailwind SPA
│   └── src/
│       ├── api/client.js    # API-клиент
│       ├── pages/           # Страницы
│       ├── components/      # Layout, ProtectedRoute
│       └── contexts/        # AuthContext, ThemeContext
├── scripts/                 # Утилиты
│   ├── test_api.py          # Тесты API
│   ├── e2e_test.py          # E2E тесты
├── static/acts/             # Фото актов
├── web/                     # Статика (заглушка Стройбата)
├── docker-compose.yml       # Основной CPU-only runtime
├── docker-compose.dev.yml       # Dev через LLM-шлюз
├── docker-compose.prod.yml      # Production (требует секреты)
├── docker-compose.legacy-gpu.yml # Прежний GPU-стенд и обучение
├── .env.example             # Переменные окружения
└── docs/INDEX.md            # Карта всей документации проекта
```

## Компоненты

| Сервис | Порт | Описание |
|--------|------|----------|
| Nginx | 443 (HTTPS), 80 → перенаправление, 18080 (HTTP API) | Reverse proxy (точка входа снаружи) |
| FastAPI | 8000 (внутр.) | API обработки актов и клиент LLM-шлюза |
| PostgreSQL | 5432 (только внутр. сеть) | База данных |
| React | 8080 (только внутр. сеть) | Веб-интерфейс |
