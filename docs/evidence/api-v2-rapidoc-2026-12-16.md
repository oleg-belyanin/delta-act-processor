# Информативная документация API v2 на RapiDoc — 2026-12-16

- Карточка: 2.012.
- Взято в работу: 2026-12-16T20:00:07+03:00.
- Завершено: 2026-12-16T20:51:06+03:00.
- Время работы: 51m.
- Тип: закрывающий для контуров `Локально, Docker` в объёме RapiDoc, содержимого OpenAPI и браузерной HTTPS/TRY-приёмки.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточек 1.001–2.012 и предшествующие пользовательские документы/evidence.
- Среда: Ubuntu 22.04.5 LTS, Linux x86_64; Python 3.12.7, FastAPI 0.142.2, Pydantic 2.14.4; Docker 29.6.1; Chrome 120.0.6099.109.
- RapiDoc: 15.0.0, MIT; официальный npm-пакет `rapidoc-15.0.0.tgz`.
- SHA-256 `rapidoc-15.0.0.min.js`: `c533dcb0ae6c59be27243e3fa5d00a937117e076f6cb94857c3b02249fba0d0c`.
- SHA-256 `docs/stroybat_api_v2.openapi.yaml`: `623a2741b886d83beeeb20b2ae65d05080343783485c59f538cd15c3470cb608`.

## 1. Реализация

- [router_stroybat_v2.py](../../docker/api/router_stroybat_v2.py) заменяет Swagger UI на локальный RapiDoc 15.0.0. `/v2/docs` остаётся read-only, а версионированный JS отдаётся через `/v2/docs/rapidoc-15.0.0.min.js` с immutable Cache-Control и не добавляется в интеграционную OpenAPI-схему.
- UI настроен на `focused`, перенос длинных названий, `schema-style=tree`, начальную глубину 3, раскрытые описания, Components, обычный и расширенный поиск, вкладки схемы/примера, curl и TRY с Bearer. `persist-auth=false`, произвольные URL/файлы спецификаций отключены, выбор сервера не требуется.
- [openapi_v2.py](../../docker/api/openapi_v2.py) содержит структурированный обзор, порядок отправки и повторов, описания операций и всех трёх webhook. Все 23 схемы и все поля 14 объектных схем имеют русскоязычные описания; добавлены синтетические примеры PageInput, StroybatData, ApiError и WebhookEvent, а также ответов и ошибок.
- `servers` OpenAPI использует `/`, поэтому TRY обращается к текущему HTTPS-origin, а не к документационному placeholder. Для текстовых JSON-полей `pages` и `stroybat_data` сохранены `encoding.contentType=application/json` и `contentSchema`; избыточный `contentMediaType` удалён, чтобы UI не представлял их как файлы.
- [Локальный JS](../../docker/api/rapidoc/rapidoc-15.0.0.min.js) получен из официального пакета; его содержимое побайтно совпадает с `package/dist/rapidoc-min.js` из npm tarball. Добавлены [SHA-256](../../docker/api/rapidoc/rapidoc-15.0.0.min.js.sha256) и [MIT-лицензия](../../docker/api/rapidoc/LICENSE.txt). Существующий `COPY . .` Dockerfile включает их в образ и офлайн-поставку без runtime CDN.
- [nginx.conf](../../docker/nginx/nginx.conf) проксирует версионированный JS отдельным exact-location до SPA fallback. Обновлены [архитектура](../architecture.md), [контракт](../stroybat_api_contract_v2.md), [техническая инструкция](../technical_manual.md) и [история API](../api_contract_changes.md).
- [test_stroybat_v2.py](../../docker/api/tests/test_stroybat_v2.py) проверяет HTML-настройки, локальный asset и его хэш, отсутствие CDN/секрета, точное соответствие OpenAPI/YAML, сервер `/`, текстовые JSON-поля и наличие описания у каждой схемы и каждого поля.

## 2. Автоматические и статические проверки

| Команда/проверка | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py -q` | 0 | **154 passed**, 2 инфраструктурных предупреждения FastAPI/Starlette. |
| `ACT_TEST_DATABASE_URL=<одноразовый-DSN> ACT_TEST_POSTGRES_CONTAINER=act-processor-2012-pg .venv/bin/python -m pytest docker/api/tests/ -q` | 0 | **407 passed, без пропусков**, 15 предупреждений; включены PostgreSQL и прежние API-сценарии. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` при карточке `в работе` | 0 | **13 passed**. |
| Обе команды `docker compose --env-file /dev/null ... config` для prod и dev с синтетическими настройками | 0 | Обе конфигурации успешно построены, реальный `.env` не читался. |
| `sha256sum -c rapidoc-15.0.0.min.js.sha256` и сравнение с распакованным npm tarball | 0 | Хэш локального файла совпал с зафиксированным и официальным npm-содержимым. |
| `git diff --check` | 0 | Ошибок форматирования нет; Git сообщает о сохранении исходных CRLF в ранее изменённом `router_acts.py`. |

## 3. Браузерная HTTPS/TRY-приёмка в Docker

Использовались одноразовые ресурсы `act-processor-2012-*`: отдельная сеть, API на `python:3.12-slim` с текущим кодом и тестовыми заглушками БД/OCR, frontend-upstream и `nginx:1.30-alpine`. Для HTTPS создан однодневный синтетический CA/server certificate `CN=localhost` с SAN `DNS:localhost, IP:127.0.0.1`. Chrome доверял ему через отдельное NSS-хранилище; флаги игнорирования TLS-ошибок не применялись. Внешние браузерные запросы блокировались тестовым proxy с исключением localhost.

| Проверка | Exit status | Наблюдаемый результат |
| --- | --- | --- |
| `curl --cacert` к `/v2/docs` | 0 | HTTP 200; HTML через nginx побайтно совпадает с `_RAPIDOC_HTML`. |
| `curl --cacert` к версионированному JS | 0 | HTTP 200; SHA-256 `c533dcb0…fba0d0c`. |
| CDP: открыть POST, заполнить поля, добавить два JPEG через файловые inputs и нажать TRY | 0 | `RAPIDOC_TRY_OK files=2 auth=Bearer hashes=OK external_requests=0 persisted_auth=0`. |
| Проверка сетевого запроса | 0 | `POST /v2/process-act?wait=true`, Bearer с синтетическим ключом, multipart/form-data; HTTP 200. |
| Проверка ответа | 0 | `job_status=COMPLETED`; SHA-256 двух страниц точно соответствуют первому и второму JPEG. |
| Внешние запросы и хранение | 0 | Внешних URL нет; записи `rapidoc*` в localStorage отсутствуют. |
| Визуальный review | 0 | Проверены focused-навигация, описание POST, поля/ограничения и иерархия PageInput/PageOutput; длинные названия переносятся, описания читаемы. |

## 4. Границы и очистка

- Проверка подтверждает документацию, локальную поставку и TRY с имитатором OCR. Реальный шлюз, качество модели, внешний Стройбат и полная сквозная регрессия не входят в этот срез; последняя закреплена за 2.010.
- Docker-проверка использовала закреплённые базовые образы и текущий код через read-only mount. Повторяемость полной сборки выпуска остаётся в контуре поставки 4.001.
- Временные контейнеры, сеть, NSS-профиль, сертификат/ключ, изображения, CDP-сценарий и screenshots удалены. Рабочие проекты и тома не затрагивались.
- В evidence не включены секреты, пользовательские фотографии, распознанные поля или содержимое актов.
