# HTTPS-клиент LLM-шлюза — 2026-12-18

- Карточка: 3.001.
- Взято в работу: 2026-12-18T14:59:56+03:00.
- Завершено: 2026-12-18T15:10:07+03:00.
- Время работы: 10m.
- Тип: закрывающий для контура `Локально`.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения карточки 3.001 и предшествующие незакоммиченные результаты карточек этапов 1–2.
- Среда: Ubuntu 22.04, x86_64; Python 3.12.7; httpx 0.28.1; pytest 8.3.4; локальный `httpx.MockTransport`, синтетические ключ и ответы.
- Реализация: [OCR-клиент](../../docker/api/services/ocr_service.py), [HTTP-тесты](../../docker/api/tests/test_ocr_gateway.py), [пример конфигурации](../../.env.example), [техническая инструкция](../technical_manual.md), [описание ИБ](../security_overview.md).

## 1. Подтверждённое поведение

HTTP-имитатор подтвердил:

- базовый адрес по умолчанию `https://llmgate.delta.local:8443`, модель `qwen3.8-ocr` и вызов `/v1/chat/completions` без дублирования `/v1`;
- приоритет явных `LLM_GATEWAY_BASE_URL`/`LLM_GATEWAY_MODEL` над прежним endpoint;
- Bearer-аутентификацию из `LLM_GATEWAY_API_KEY`, JPEG data URL, `stream=false`, температуру 0 и `chat_template_kwargs.enable_thinking=false`;
- `verify=True` со стандартным доверенным хранилищем CA и передачу пути из `LLM_GATEWAY_CA_CERT` без возможности отключить проверку TLS через конфигурацию;
- нормализованные сообщения для HTTP 400/401/403/429/500/503 и таймаута без тела ответа;
- отсутствие повторов для HTTP 400/401/403, один повтор для HTTP 429/500/503 и таймаута при лимите две попытки, успешное завершение после восстановления;
- отсутствие ключа, prompt, изображения и тела ответа в журнале ошибок.

## 2. Прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_ocr_gateway.py docker/api/tests/test_ocr_pipeline.py docker/api/tests/test_ocr_parallel.py docker/api/tests/test_postprocess.py docker/api/tests/test_stage1_core.py -q` | 0 | 89 passed, включая 11 новых проверок клиента шлюза; 2 предупреждения deprecations сторонних библиотек. |
| `.venv/bin/python -m pytest docker/api/tests/ -v` | 0 | Собрано 418 тестов: 406 passed, 12 skipped. Все новые проверки выполнены. Пропущены только PostgreSQL-тесты `test_database_v2.py`, поскольку `ACT_TEST_DATABASE_URL` не настроен; схема БД карточкой не менялась. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` | 0 | 13 passed: формат карточек, статусы, время, evidence и относительные ссылки. |
| `git diff --check` | 0 | Ошибок форматирования нет; Git вывел предупреждение о прежних CRLF в `docker/api/router_acts.py`, файл карточкой не менялся. |

## 3. Границы подтверждения

Проверки закрывают локальный контракт HTTP-клиента с имитатором. Реальные `llmgate.delta.local`, LiteLLM, Qwen3.8/LoRA, корпоративный УЦ, сетевые ACL и GPU не вызывались; их проверка относится к стендовым карточкам 3.003 и 5.003. Секреты, закрытые ключи, содержимое сертификатов, фотографии актов, распознанные поля и эталоны заявок в тесты и evidence не включались.
