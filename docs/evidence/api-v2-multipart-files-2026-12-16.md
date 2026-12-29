# Массив файлов в multipart-контракте API v2 — 2026-12-16

- Карточка: 2.011.
- Взято в работу: 2026-12-16T19:32:45+03:00.
- Завершено: 2026-12-16T19:45:03+03:00.
- Время работы: 12m.
- Тип: закрывающий для контура `Локально` в объёме изменения multipart-контракта, реализации и локальных проверок.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточек 1.001–2.011 и предшествующие пользовательские документы/evidence.
- Среда: Ubuntu 22.04.5 LTS, Linux x86_64; Python 3.12.7, FastAPI 0.142.2, Pydantic 2.14.4; Docker 29.6.1.
- PostgreSQL-проверка: одноразовый `postgres:18.6`, image ID `sha256:8bca9649e52d948114ccc8164b55b7ab26b64e729893e420114bb5c87bf7c7cc`.
- SHA-256 `docs/stroybat_api_v2.openapi.yaml`: `23e825efe6b35e31ea3a65a535904ef34b0679bef2a5bed587fb6c69b6f55ecb`.

## 1. Реализация

- [Контракт](../stroybat_api_contract_v2.md) и [эталонный OpenAPI](../stroybat_api_v2.openapi.yaml) заменяют динамические multipart-части `<file_key>` и `additionalProperties: binary` обязательным массивом `files` из 1–10 элементов с `items.type=string` и `items.format=binary`. Установлены `additionalProperties=false`, соответствие `files[i]`/`pages[i]` и совпадение числа файлов и метаданных.
- `file_key` сохранён как логический идентификатор страницы в метаданных, ответах, истории и `document_hash`; исходное имя файла по-прежнему не входит в хэш. Порядок `files` теперь определяет соответствие страницам.
- [models_v2.py](../../docker/api/models_v2.py) описывает `files` как `list[fastapi.UploadFile]` с ограничениями длины и запретом дополнительных свойств. [openapi_v2.py](../../docker/api/openapi_v2.py) нормализует элементы массива к OpenAPI `format=binary`.
- [router_stroybat_v2.py](../../docker/api/router_stroybat_v2.py) принимает только файловые части `files`, сохраняет их порядок через `form.multi_items()`, сопоставляет их со страницами через `zip(pages, uploads)` и возвращает `400 INVALID_PAGE_SET` при недостающих, лишних или прежних именованных файловых частях.
- [test_stroybat_v2.py](../../docker/api/tests/test_stroybat_v2.py) использует повторяемое поле `files`; добавлены проверки неизменности повтора при других исходных именах, конфликта при перестановке файлов, отказа прежнего формата и точной multipart-схемы OpenAPI. Сценарии замен, повторов и v1 сохранены.
- Обновлены [архитектура](../architecture.md), [техническая инструкция](../technical_manual.md) и [история API](../api_contract_changes.md). Исторические evidence прежнего multipart-формата не переписывались.

## 2. Проверки

| Команда/проверка | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py -q` | 0 | **153 passed**, 2 предупреждения инфраструктуры FastAPI/Starlette. |
| `ACT_TEST_DATABASE_URL=<одноразовый-DSN> ACT_TEST_POSTGRES_CONTAINER=act-processor-2011-pg .venv/bin/python -m pytest docker/api/tests/ -q` | 0 | **406 passed, без пропусков**, 15 предупреждений; включены PostgreSQL, замены, повторы и v1-регрессии. |
| Inline Python: `get_v2_openapi(app)`, сравнение с YAML и `fastapi.openapi.models.OpenAPI.model_validate` | 0 | `OpenAPI files[] contract: OK`; HTTP-схема и эталон полностью совпадают, массив binary и `additionalProperties=false` подтверждены. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` при карточке `в работе` | 0 | **13 passed**. |
| Реальный HTTP через отдельный Uvicorn на loopback, `httpx`, два синтетических JPEG | 0 | `REAL_HTTP_MULTIPART_OK files=2 index_hash=OK reversed=409 legacy=400 openapi=exact`; SHA-256 страниц соответствуют порядку `files`, перестановка даёт `409 REQUEST_ID_CONFLICT`, прежние имена — `400 INVALID_PAGE_SET`. |
| `git diff --check` | 0 | Ошибок форматирования нет; Git сообщает о сохранении исходных CRLF в ранее изменённом `router_acts.py`. |

## 3. Границы и очистка

- Реальный HTTP-прогон использовал изолированное приложение с заглушками БД/OCR и `wait=false`; он подтверждает multipart-контракт и OpenAPI, но не качество OCR или полный сквозной сценарий. Последний остаётся в 2.010.
- Контейнер `act-processor-2011-pg`, временный каталог и HTTP-сервер удалены/остановлены. Рабочие Docker-проекты и тома не затрагивались.
- Использовались только синтетические изображения и реквизиты. Секреты, пользовательские фотографии, распознанные поля и содержимое актов в evidence не включены.
