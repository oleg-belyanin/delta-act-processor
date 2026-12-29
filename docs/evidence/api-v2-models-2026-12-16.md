# Модели и реквизиты API v2 — 2026-12-16

- Карточка: 2.001.
- Взято в работу: 2026-12-16T11:43:52+03:00.
- Завершено: 2026-12-16T11:56:12+03:00.
- Время работы: 12m.
- Тип: закрывающий для контура `Локально`.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточки и предшествующие пользовательские изменения документов и evidence карточек 1.001–1.003.
- Среда: локальный checkout `/home/oleg/PycharmProjects/delta/act_processor`; Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7 (`.venv`), pytest 8.3.4, Pydantic 2 и FastAPI из закреплённых зависимостей проекта.
- Нормативные источники: [контракт v2](../stroybat_api_contract_v2.md), [OpenAPI](../stroybat_api_v2.openapi.yaml), [методика тестирования](../plan-testing.md).

## 1. Реализованный результат

- [models_v2.py](../../docker/api/models_v2.py): добавлены строгие идентификаторы, `task_type` 1–4, nullable `side`, обязательные `source_photo_id`, `document_type` и `document_subtype`, связь `replaces_photo_id`; ответы и ошибки содержат реквизиты заявки и контекст фотографии.
- Эталон `stroybat_reference_v1` требует все десять ключей контракта, включая `contract_number` и `executor_org`; nullable-значения разрешены только для предусмотренных полей. Неизвестные поля, прежние псевдонимы, несоответствие типов и неявное преобразование числовых строк/bool отклоняются.
- [router_stroybat_v2.py](../../docker/api/router_stroybat_v2.py): multipart требует `task_type` и `stroybat_data`, проверяет непустые реквизиты, `replaces_request_id` и совпадение номера заявки с эталоном. Исходный `act_number` сохраняется без удаления префикса. Реквизиты и метаданные страниц сохраняются в `request_data`; `task_type`, `act_type` и `replaces_request_id` входят в проверку неизменности повтора.
- [act_v2_service.py](../../docker/api/services/act_v2_service.py): ответы при создании и опросе восстанавливают метаданные из сохранённого задания; `source_photo_id` добавлен в страницы, ошибки обработки и связанные замечания. Эталон не копируется в распознанные значения.
- [test_stroybat_v2.py](../../docker/api/tests/test_stroybat_v2.py): добавлены позитивные и табличные негативные проверки всех новых полей, обязательных ключей, nullable-значений, типов, прежних псевдонимов, повторов и OpenAPI multipart.

## 2. Прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py -v` | 0 | 80 passed, 2 warnings за 3.06 с; первый профильный прогон после основной реализации. |
| `.venv/bin/python -m pytest docker/api/tests/test_verification_api.py -v` | 0 | 10 passed, 2 warnings за 1.24 с; v1-регрессии. |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py -q` | 0 | 82 passed, 2 warnings за 2.37 с; финальный профильный прогон после граничных случаев. |
| `.venv/bin/python -m pytest docker/api/tests/ -v` | 0 | 297 passed, 15 warnings за 14.39 с; включены v1, v2 и 13 процессных тестов при карточке `в работе`. |
| Inline Python: построение FastAPI OpenAPI и assertions для multipart, `StroybatReference`, `ReferenceItem`, `PageMeta`, `PageResponse`, `ProcessActResponse`, `ApiError` | 0 | `OpenAPI/Pydantic contract checks: OK`; обязательные поля и `additionalProperties=false` подтверждены. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` | 0 | 13 passed за 0.13 с после закрытия карточки; структура, поля времени, evidence и относительные ссылки успешны. |
| `git diff --check` | 0 | Ошибок форматирования нет до и после финального оформления. |

Warnings относятся к закреплённым deprecation-уведомлениям FastAPI/Starlette/passlib; падений и пропущенных тестов нет.

## 3. Идентификаторы и ограничения

- Закрывающий прогон относится к указанному SHA с незакоммиченными изменениями четырёх backend/test-файлов карточки, плана и этого evidence. Предшествующие пользовательские изменения остальных документов не перезаписывались.
- Проверены локальные HTTP-вызовы через FastAPI TestClient, синтетические JPEG и in-memory имитаторы БД/OCR. Реальные PostgreSQL, Docker/nginx, LLM-шлюз, модель и содержимое актов не использовались.
- Независимые наборы и дубли страниц, новые колонки/миграции, замена фотографии, определение стороны по заголовкам и полные правила сверки закрываются карточками 2.002–2.006; полное автоматическое сравнение FastAPI OpenAPI с эталоном — 2.009.
- Секреты, реальные эталоны, распознанные поля и пользовательские данные в evidence не включены.
