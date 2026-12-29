# Целевой Compose без GPU и локального vLLM — 2026-12-18

- Карточка: 3.002.
- Взято в работу: 2026-12-18T16:03:55+03:00.
- Завершено: 2026-12-18T21:07:50+03:00.
- Время работы: 5h4m (оценочно).
- Тип: закрывающий для контуров `Локально` и `Docker` в объёме CPU-only runtime; реальный LLM-шлюз и прежний GPU-стенд не входят в проверку.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточки 3.002 и предшествующие незакоммиченные результаты карточек этапов 1–2 и 3.001.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7; Docker 29.6.1; Compose 5.3.1; PostgreSQL 18.6; Node.js 22 и Vite 5.4.21 в сборке frontend.
- Секреты: только синтетические значения через окружение; Compose всегда вызывался с `--env-file /dev/null`, реальный `.env` не читался.

## 1. Реализация

- [docker-compose.yml](../../docker-compose.yml) содержит только `db`, `api`, `frontend`, `nginx`. Удалены локальные vLLM/docker-proxy, NVIDIA reservation, Docker socket, веса и обучающие тома; PostgreSQL и frontend не публикуют порты на хосте. Заданы healthchecks и `service_healthy`-зависимости.
- [docker-compose.legacy-gpu.yml](../../docker-compose.legacy-gpu.yml) и [Dockerfile.legacy-gpu](../../docker/api/Dockerfile.legacy-gpu) сохраняют прежние Qwen3-VL, vLLM, ограниченный Docker socket proxy, CUDA/LLaMA-Factory и обучение только с явным профилем `legacy-gpu`.
- [Dockerfile](../../docker/api/Dockerfile) собирает CPU-only API без torch/CUDA, transformers, LLaMA-Factory, git и Docker CLI. В [server.py](../../docker/api/server.py) и [training_service.py](../../docker/api/services/training_service.py) scheduler, ручной и автоматический запуск обучения отключены при `TRAINING_ENABLED=false`.
- [dev override](../../docker-compose.dev.yml), [Mac override](../../docker-compose.mac.yml), `.env.example`, скрипты запуска и действующие инструкции используют платформенный шлюз без Ollama/MLX. Архивные документы сохранены как история.

## 2. Compose и сборка

С синтетическими `POSTGRES_PASSWORD`, `API_KEY`, `JWT_SECRET_KEY` и без обязательного ключа шлюза для legacy выполнены шесть команд вида:

```bash
docker compose --env-file /dev/null <файлы-варианта> <профиль-для-legacy> config --quiet
```

| Вариант | Файлы / профиль | Exit status |
| --- | --- | --- |
| base | `docker-compose.yml` | 0 |
| prod | base + `docker-compose.prod.yml` | 0 |
| dev | base + `docker-compose.dev.yml` | 0 |
| mac | base + `docker-compose.mac.yml` | 0 |
| legacy | base + `docker-compose.legacy-gpu.yml`, `--profile legacy-gpu` | 0 |
| legacy-prod | base + prod + legacy, `--profile legacy-gpu` | 0 |

Дополнительный разбор `config --format json` завершился с exit status 0 и подтвердил:

- base/prod/dev/mac содержат ровно четыре целевых сервиса, healthchecks и healthy-зависимости;
- API не имеет GPU reservation, `VLLM_URL`, `DOCKER_HOST`, весов и обучающих mount; `TRAINING_ENABLED=false`;
- db/frontend не имеют опубликованных портов в поддерживаемых конфигурациях;
- legacy и legacy-prod содержат `vllm`, `docker-proxy`, `vllm_cache`, NVIDIA reservation, прежний Dockerfile и `TRAINING_ENABLED=true`.

Финальные сборки:

| Команда с синтетической средой | Exit status | Результат |
| --- | --- | --- |
| `docker compose -p act-processor-3002 --env-file /dev/null -f docker-compose.yml -f docker-compose.prod.yml build api` | 0 | CPU-only API собран. |
| Та же Compose-основа: `build frontend nginx` | 0 | Frontend и nginx собраны; Vite обработал 64 модуля. |
| `bash -n scripts/start.sh scripts/restart.sh scripts/stop.sh scripts/mac_start.sh scripts/check_gpu_runtime.sh` | 0 | Синтаксис shell-сценариев корректен. |

Идентификаторы фактически запущенных AMD64-образов:

| Образ | Image ID |
| --- | --- |
| `act-processor-3002-api:latest` | `sha256:1bc79ca73654a6287b5b33ad0851bfbe8bccae3f9a7bac6db0ef452cc66ade29` |
| `act-processor-3002-frontend:latest` | `sha256:e635ead28efc7b57d65d46cdf0bd72c5b12f1bbcb83279b149b09c05fb3460f8` |
| `act-processor-3002-nginx:latest` | `sha256:35fc325e1539a7b734a40afe0bcf08081f0db004608cf57c9ab49bf89aef9c3a` |
| `postgres:18.6` | `sha256:8bca9649e52d948114ccc8164b55b7ab26b64e729893e420114bb5c87bf7c7cc` |

## 3. Изолированный Docker-стек

Запущен отдельный проект `act-processor-3002` из production Compose и временного test-only override с отдельными томами. Порты: HTTP 18080 и HTTPS 18443; PostgreSQL для автономных тестов опубликован только на `127.0.0.1:15432`. Команда `up -d --no-build` завершилась с exit status 0. Рабочие bind-каталоги статики, конфигурации, разметки, датасета и сертификатов не использовались.

Все четыре контейнера достигли `healthy`. Для HTTPS создан самоподписанный синтетический сертификат `CN=localhost`; публичный сертификат скопирован из тестового тома и передан клиенту как доверенный. Проверка TLS не отключалась.

Реальные вызовы через nginx дали ожидаемый результат (exit status 0):

- `GET /health` → 200, `status=OK`, `db=connected`;
- `GET /` → 200 HTML frontend;
- `GET /v2/openapi.json` → 200, четыре интеграционных path;
- `POST /v2/process-act` без Bearer → 401 `UNAUTHORIZED`;
- вход синтетического admin → 200, авторизованный `GET /api/acts` → 200.

`docker inspect`, вызовы Python внутри API и журнал запуска подтвердили (exit status 0):

- ровно четыре runtime-сервиса, нет vLLM/docker-proxy;
- нет NVIDIA DeviceRequests и `/var/run/docker.sock`;
- процесс API работает от uid 10001;
- отсутствуют torch, transformers, Docker CLI и `/opt/LLaMA-Factory`;
- ручной и автоматический запуск обучения отклоняются, журнал содержит `Training scheduler disabled` и не содержит `Training scheduler started`;
- `nginx -t` успешен.

## 4. Backend и процесс

| Команда | Exit status | Результат |
| --- | --- | --- |
| `ACT_TEST_DATABASE_URL=<одноразовый-DSN> ACT_TEST_POSTGRES_CONTAINER=act-processor-3002-db-1 .venv/bin/python -m pytest docker/api/tests/test_database_v2.py -q` | 0 | 12 passed, включая миграции и восстановление pre-migration dump. |
| `.venv/bin/python -m pytest docker/api/tests/ -q` | 0 | 407 passed, 12 skipped: пропущены только PostgreSQL-тесты, которые отдельно прошли зелёной командой выше. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` | 0 | 13 passed. |
| `git diff --check` | 0 | Ошибок форматирования нет; Git сообщает о предшествующих CRLF в `router_acts.py`. |

Для штатного PostgreSQL-теста восстановления в одноразовой БД добавлена синтетическая служебная роль `postgres`, поскольку тест вызывает `pg_dump` от этого имени, а проект создаёт роль `acts`. После этого все 12 PostgreSQL-тестов прошли. Два объединённых прогона с этой БД дали по 418 passed и один сбой `test_all_calls_of_one_act_run_concurrently`: фактический `peak=5` корректен, но wall-clock 195/384 мс превысил порог 175 мс. Отдельный повтор этого теста успешен; OCR-код карточкой не изменялся, тест не ослаблялся. Штатный общий прогон и отдельный PostgreSQL-файл зелёные.

## 5. Границы и очистка

- Проверен целевой Compose и реальный изолированный CPU-only runtime. Реальные `llmgate.delta.local`, Qwen3.8/LoRA, внешний Стройбат и целевой сервер не вызывались; это относится к 3.003 и стендовым карточкам.
- Прежний GPU-стенд проверен статически во всех поддерживаемых Compose-комбинациях. NVIDIA, обучение и legacy-образ фактически не запускались.
- Проект `act-processor-3002` удалён вместе с его одноразовыми томами, сетью, тремя тестовыми образами и временным каталогом `.tmp-compose-3002`. Рабочие проекты, пользовательские данные и реальные секреты не затрагивались.
- Evidence не содержит секретов, закрытых ключей, содержимого сертификатов, фотографий, распознанных полей, эталонов заявок или пользовательских данных.
