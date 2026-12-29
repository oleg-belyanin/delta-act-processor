# Публикация OpenAPI и контрактные проверки API v2 — 2026-12-16

- Карточка: 2.009.
- Взято в работу: 2026-12-16T17:57:02+03:00.
- Завершено: 2026-12-16T18:50:42+03:00.
- Время работы: 54m.
- Тип: закрывающий для контуров `Локально, Docker` в объёме публикации документации и согласования схемы.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточек 1.001–2.009 и предшествующие пользовательские документы/evidence.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7 (`.venv`), pytest 8.3.4, FastAPI 0.142.2, Pydantic 2; Docker 29.6.1, Compose 5.3.1.
- SHA-256 `docs/stroybat_api_v2.openapi.yaml`: `2f9b28ed9b9177ca6abd55ea39ced35116ed55f5000ccc1b8faca09cd2ef84c0`.

## 1. Реализация

- [openapi_v2.py](../../docker/api/openapi_v2.py) собирает OpenAPI 3.1 через штатный `get_openapi` из реальных роутов и Pydantic-моделей, ограничивает её четырьмя путями v2, добавляет компоненты ответов, BearerAuth и три webhook. Отдельный кэш v2 не изменяет общую FastAPI-схему `/docs` и `/openapi.json`.
- [models_v2.py](../../docker/api/models_v2.py) описывает multipart, запросы страниц, ответы, ошибки, issues, распознанные данные и webhook с контрактными типами, nullable-полями и ограничениями. Сохранённые OCR-результаты не подвергаются дополнительной валидации при возврате.
- [router_stroybat_v2.py](../../docker/api/router_stroybat_v2.py) публикует read-only `GET /v2/docs` и `GET /v2/openapi.json`. Swagger UI использует `/v2/openapi.json`; рабочая Bearer-авторизация не требуется для чтения документации и доступна через `Authorize` для Try it out.
- [nginx.conf](../../docker/nginx/nginx.conf) содержит отдельные exact-location для документации до SPA fallback, без multipart-лимита и 900-секундных таймаутов обработки акта.
- [test_stroybat_v2.py](../../docker/api/tests/test_stroybat_v2.py) полностью сравнивает HTTP-ответ и сгенерированную схему с эталонным YAML, валидирует её моделью FastAPI `OpenAPI`, проверяет четыре path, три webhook, 23 схемы, отсутствие вызовов OCR и configured secret, а также HTML Swagger UI.
- [Контракт](../stroybat_api_contract_v2.md), [архитектура](../architecture.md), [техническая инструкция](../technical_manual.md) и [история изменений](../api_contract_changes.md) приведены к фактическому поведению.

## 2. Локальные и статические проверки

| Команда/проверка | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py -q` | 0 | **152 passed, 2 предупреждения инфраструктуры FastAPI/Starlette**; полное сравнение с YAML и read-only endpoint успешны. |
| `ACT_TEST_DATABASE_URL=<одноразовый-DSN> ACT_TEST_POSTGRES_CONTAINER=act-processor-2009-pg .venv/bin/python -m pytest docker/api/tests/ -q` | 0 | **405 passed, 15 предупреждений, без пропусков** за 36.06 с; включены 12 PostgreSQL-сценариев и восстановление pre-migration dump. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` | 0 | **13 passed** при карточке `в работе`; финальный прогон после закрытия указан ниже. |
| `POSTGRES_PASSWORD=<синтетический> API_KEY=<синтетический> JWT_SECRET_KEY=<синтетический> docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.prod.yml config` | 0 | Конфигурация успешно построена; реальный `.env` не читался. |
| `POSTGRES_PASSWORD=<синтетический> docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.dev.yml config` | 0 | Конфигурация успешно построена; реальный `.env` не читался. |
| `git diff --check` | 0 | Ошибок форматирования нет; Git лишь сообщает о сохранении исходных CRLF в ранее изменённом `router_acts.py`. |

Предварительный общий прогон без DSN дал 393 passed и 12 ожидаемых пропусков PostgreSQL. После запуска одноразового PostgreSQL и добавления требуемой тестом роли `postgres` полный прогон повторён без пропусков; первый запуск с ролью только `acts` дал 404 passed и одну ошибку подключения `pg_dump` к отсутствующей роли. Код теста и реализации при этом не менялся.

## 3. Реальные HTTPS-запросы в Docker

Использовались изолированные ресурсы с префиксом `act-processor-2009-`: отдельная сеть, PostgreSQL, Uvicorn/FastAPI с текущим `docker/api`, nginx с текущим `nginx.conf` и минимальный frontend-upstream для разрешения имени. Модель не запускалась. Действующий `docker/db/init.sql` применён к одноразовой БД.

| Образ | Закреплённый digest |
| --- | --- |
| `python:3.12-slim` | `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` |
| `nginx:1.30-alpine` | `sha256:f0727776f9401cbf050049551a438f4a5343b007220b14c9432af54a0bb9a849` |
| `postgres:18.6` | `sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42` |

Зависимости Python взяты из подготовленного локального окружения и смонтированы read-only. Для HTTPS создан однодневный синтетический сертификат `CN=localhost` с SAN `DNS:localhost, IP:127.0.0.1`; запросы выполнялись с `curl --cacert`, без `curl -k` и без отключения проверки TLS.

| Проверка | Exit status | Наблюдаемый результат |
| --- | --- | --- |
| `docker exec act-processor-2009-nginx nginx -t` | 0 | Синтаксис и загрузка текущей конфигурации успешны. |
| `GET https://localhost:18443/health` с `--cacert` | 0 | `200`, `status=OK`, `db=connected`. |
| `GET /v2/openapi.json` с `--cacert` | 0 | `200 application/json`; ответ полностью равен YAML, модель `OpenAPI` принимает документ; 4 path, 3 webhook, 23 схемы. |
| `GET /v2/docs` с `--cacert` | 0 | `200 text/html`; присутствуют Swagger UI и `/v2/openapi.json`. |
| `GET /api/openapi.json` с `--cacert` | 0 | `200`; общая схема содержит `/health`, `/v2/process-act` и остальные API, более четырёх path. |
| `POST /v2/process-act` без/с Bearer | 0 | Без ключа — `401 UNAUTHORIZED`; с синтетическим ключом и без multipart — `400`, то есть рабочая авторизация сохранена. |
| Поиск configured secret в HTML/JSON | 0 | Синтетический API-ключ отсутствует в обоих ответах. Локальные тесты дополнительно подтверждают отсутствие заданий и вызовов OCR. |

Итоговый маркер сценария: `DOCKER_HTTPS_OPENAPI_OK paths=4 webhooks=3 schemas=23 docs=200 schema=200 auth=401/400 general_api=preserved`.

## 4. Ограничения среды и очистка

- Попытка собрать API-образ с установкой закреплённых requirements остановилась после повторов DNS при обращении к PyPI (`exit status 1`). Сборка nginx-образа остановилась при `apk upgrade` из-за недоступных Alpine repositories (`exit status 99`). Эти сборки не выдаются за успешные; обязательный для карточки HTTPS-gate выполнен на уже имеющихся закреплённых базовых образах с текущим кодом и конфигурацией. Повторяемость полной сборки относится к поставке 4.001 и целевому runtime 3.002.
- Внешний Стройбат, реальный LLM-шлюз, модель, производственный DNS/TLS и целевой сервер не проверялись. Полная сквозная регрессия v1/v2 и постоянного хранения закреплена за 2.010.
- Контейнеры `act-processor-2009-*`, отдельная сеть, синтетический сертификат/ключ и временные HTTP-ответы удалены. Секреты, пользовательские фотографии, распознанные поля и содержимое актов в evidence не включены.

## 5. Финальное закрытие

Карточка 2.009 переведена в `выполнено` с датой завершения `2026-12-16T18:50:42+03:00` и активным временем `54m`. После закрытия `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` завершился со статусом 0: **13 passed** за 0.21 с. Финальный `git diff --check` завершился со статусом 0; временные файлы и Docker-ресурсы отсутствуют.
