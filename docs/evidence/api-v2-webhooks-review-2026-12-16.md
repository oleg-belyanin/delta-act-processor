# Webhook и окончательное решение оператора API v2 — 2026-12-16

- Карточка: 2.008.
- Взято в работу: 2026-12-16T16:58:46+03:00.
- Завершено: 2026-12-16T17:42:18+03:00.
- Время работы: 44m.
- Тип: закрывающий для контуров `Локально, Docker` в объёме webhook и ручного решения.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточек 1.001–2.008 и предшествующие пользовательские документы/evidence.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7 (`.venv`), pytest 8.3.4, asyncpg 0.30.0; Docker 29.6.1, Compose 5.3.1.
- PostgreSQL: одноразовый `act-processor-2008-pg-20261216`, `postgres:18.6`, digest `sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42`.
- Docker API и приёмник: `python:3.12-slim`, digest `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`; реальный Uvicorn/FastAPI использовал текущий `docker/api` и подготовленные зависимости Python 3.12. Локальный HTTP-приёмник проверял тело и заголовки событий.

## 1. Подтверждённая реализация

- [database.py](../../docker/api/database.py) атомарно создаёт `job.completed`, `job.failed` и `verification.completed` вместе с изменением задания/ревизии. Каждое событие получает UUID, а payload содержит только `event_id`, `event_type`, `request_id`, `status_url`, `job_status` и `verification_status`; время передачи добавляется как `occurred_at`.
- [act_v2_service.py](../../docker/api/services/act_v2_service.py) подписывает неизменённые байты тела через `HMAC-SHA256(secret, timestamp + "." + raw_body)`, отправляет `X-Act-Event-Id`, `X-Act-Timestamp` и `X-Act-Signature`, принимает любой 2xx.
- Отсутствие URL переводит ожидающие события в `DISABLED` без HTTP-клиента. URL без секрета также не создаёт HTTP-клиент; событие получает retry с понятной конфигурационной ошибкой.
- `mark_webhook_retry` назначает 1, 2, 4, 8, 16, 32, 64 и 128 секунд для восьми стандартных попыток; восьмая ошибка переводит событие в `FAILED`. Общий limiter задержки ограничен 300 секундами. Статус недоставленного события не меняет результат задания.
- [router_acts.py](../../docker/api/router_acts.py) и `complete_v2_review` в одной транзакции обновляют акт, создают review-ревизию и `verification.completed` без OCR. Повторный review возвращает 409 и откатывает дублирующие изменения.
- Фактическое поведение добавлено в [техническую инструкцию](../technical_manual.md) и [историю изменений](../api_contract_changes.md). [Контракт](../stroybat_api_contract_v2.md) и [OpenAPI](../stroybat_api_v2.openapi.yaml) уже содержат этот состав событий, полей и заголовков; их схема не менялась.

## 2. Локальные и PostgreSQL-прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_stroybat_v2.py -q` | 0 | **150 passed**: HMAC и точный payload, отключение без URL, запрет HTTP без секрета, HTTP 503/сетевая ошибка, повторная обработка и очередь. |
| `ACT_TEST_DATABASE_URL=<одноразовый-DSN> ACT_TEST_POSTGRES_CONTAINER=act-processor-2008-pg-20261216 .venv/bin/python -m pytest docker/api/tests/test_database_v2.py -v` | 0 | **12 passed**: три события, уникальные UUID, минимальные payload, 8 попыток, задержки 1–128 с, cap 300 с, терминальный FAILED и сохранение результатов. |
| `ACT_TEST_DATABASE_URL=<одноразовый-DSN> ACT_TEST_POSTGRES_CONTAINER=act-processor-2008-pg-20261216 .venv/bin/python -m pytest docker/api/tests/ -q` | 0 | **403 passed, 15 warnings, без пропусков** за 50.54 с. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` | 0 | **13 passed** при карточке `в работе`; финальный прогон после закрытия указан ниже. |
| `git diff --check` | 0 | Ошибок форматирования нет; Git лишь сообщает о сохранении исходных CRLF в ранее изменённом `router_acts.py`. |

PostgreSQL-тест дополнительно подтверждает: повторное ручное решение не добавляет ревизию; после исчерпания попыток событие не возвращается в pending-выборку; автоматический результат и review остаются `COMPLETED/ACCEPTED`, а техническая ошибка остаётся доступной как `FAILED`.

## 3. Реальный локальный HTTP-приёмник в Docker

Изолированные контейнеры и сеть использовали префикс `act-processor-2008-`. Настройки включали `STROYBAT_WEBHOOK_URL=http://receiver:9000/hook`, отдельный синтетический секрет, `API_V2_WORKER_CONCURRENCY=1` и один модельный attempt. Выполнялись реальные multipart POST, GET статуса, вход через `/auth/login` и admin-запрос `/acts/{act_id}/correct`.

1. Для задания с сохранённым синтетическим чтением создан `job.completed`. Первая попытка получила HTTP 503, повтор через задержку — 204. Оба HTTP-запроса имели один `event_id`; в БД событие `DELIVERED`, `attempts=1`.
2. Для нового задания имитатор модели вернул 500. API сохранил `FAILED/MODEL_UNAVAILABLE`, создал и доставил `job.failed` с `job_status=FAILED` и `verification_status=null`; результат и ошибка остались доступны через GET.
3. Через реальный вход admin и `/correct` создана вторая ревизия и доставлено `verification.completed` с `ACCEPTED`. Число вызовов модели до и после ручного решения совпало. Повторный `/correct` вернул 409 и не добавил событие.
4. Приёмник получил четыре HTTP-запроса: две попытки `job.completed`, один `job.failed`, один `verification.completed`; три уникальных `event_id`. Для каждого запроса независимо пересчитан HMAC именно по принятому сырому телу и timestamp. Все payload содержат ровно семь контрактных полей, включая `occurred_at`, и не содержат распознанных данных.
5. Все три записи БД имеют `DELIVERED`; у исходного задания две ревизии (`automatic`, `review`), у технического отказа ревизий нет. Итог сценария: exit status 0, маркер `DOCKER_WEBHOOK_RECEIVER_OK`.

После прогона API, приёмник, PostgreSQL и сеть остановлены и удалены; временные синтетические файлы удалены. Секреты, пользовательские фотографии и распознанные поля в evidence не включены. Реальный внешний Стройбат и его production endpoint не проверялись; это относится к интеграционной приёмке 5.005.

## 4. Финальное закрытие

Карточка 2.008 переведена в `выполнено` с датой завершения `2026-12-16T17:42:18+03:00` и активным временем `44m`. После закрытия `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` завершился со статусом 0: **13 passed** за 0.18 с. Финальный `git diff --check` завершился со статусом 0; временные файлы и Docker-ресурсы отсутствуют.
