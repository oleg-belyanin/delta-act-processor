# Система обработки актов

Первое знакомство с проектом: [ONBOARDING.md](ONBOARDING.md) — карта кода и данных, поток обработки, порядок чтения и решения о переходе на другую модель. Полная карта всей документации: [docs/INDEX.md](docs/INDEX.md). Работа агентов ведётся по [AGENTS.md](AGENTS.md) и [основному плану реализации](docs/implementation-plan.md); формат карточек и проверки описаны в [процессе](docs/plan-process.md) и [методике тестирования](docs/plan-testing.md).

## Быстрый старт

```bash
# 1. Запуск проекта (dev без GPU, через ollama на хосте)
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d db api nginx frontend

# 2. Открыть интерфейс
# https://localhost (вход: ADMIN_USERNAME / ADMIN_PASSWORD из .env; если пароль не задан —
#   случайный пароль выводится в лог: docker compose logs api | grep администратор)
# https://localhost/stub-stroybat.html (заглушка Стройбата)
```

> Эталонные данные для будущей сверки приходят от Стройбата в том же запросе.

Разработка и проверка без своего GPU — через платформенный LLM-шлюз (dev-ключ), см. [docs/architecture.md](docs/architecture.md) §6.3.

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
├── config/                  # Конфигурация (vLLM, обработка, уведомления)
│   └── config.yaml
├── docker/                  # Docker-контейнеры
│   ├── api/                 # FastAPI backend
│   │   ├── server.py        # Точка входа
│   │   ├── models.py        # Pydantic-схемы
│   │   ├── database.py      # PostgreSQL (asyncpg)
│   │   ├── router_*.py      # Роутеры API
│   │   ├── services/        # OCR, Validation, Dataset, Training
│   │   └── utils/           # Auth, helpers
│   ├── db/init.sql          # Схема БД
│   ├── nginx/nginx.conf     # Reverse proxy
│   └── vllm/                # сервер VLM-модели (текущий стенд: Qwen3-VL-8B; целевой: платформа, Qwen3.8-27B)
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
├── docker-compose.yml       # Production
├── docker-compose.dev.yml       # Dev (без GPU)
├── docker-compose.prod.yml      # Production (требует секреты)
├── .env.example             # Переменные окружения
└── docs/INDEX.md            # Карта всей документации проекта
```

## Компоненты

| Сервис | Порт | Описание |
|--------|------|----------|
| Nginx | 443 (HTTPS), 80 → перенаправление | Reverse proxy (точка входа снаружи) |
| FastAPI | 8000 (внутр.) | API обработки актов |
| vLLM | 8001 (внутр.) | VLM-модель (Qwen3-VL-8B до миграции / Qwen3.8-27B на платформе) |
| PostgreSQL | 55432 (внутр.) | База данных |
| React | 3000 (внутр.) | Веб-интерфейс |
