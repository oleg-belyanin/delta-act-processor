# Сквозной CPU-стек с HTTPS-имитатором LLM-шлюза — 2026-12-18

- Карточка: 3.003.
- Взято в работу: 2026-12-18T21:40:05+03:00.
- Завершено: 2026-12-18T22:09:40+03:00.
- Время работы: 30m (оценочно).
- Тип: закрывающий для контура `Docker` с имитатором модели; реальный LLM-шлюз, Qwen3.8/LoRA и внешний Стройбат не входят в проверку.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения 3.003 и предшествующие незакоммиченные результаты карточек этапов 1–2, 3.001–3.002.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7; Docker 29.6.1; Compose 5.3.1; PostgreSQL 18.6; Node.js 22 и Vite 5.4.21 в сборке frontend.
- Данные и секреты: синтетические изображения, эталон, пользователи и ключи; реальный `.env`, фотографии актов и внешние системы не использовались.

## 1. Реализация проверки

- [e2e_v2_cpu_stack.yml](../../scripts/e2e_v2_cpu_stack.yml) — постоянный test-only override для изолированного production-стека и HTTPS-имитатора шлюза.
- [e2e_v2_regression.py](../../scripts/e2e_v2_regression.py) дополнен TLS-сервером, проверками Bearer, имени `qwen3.8-ocr` и JPEG data URL, отдельным локальным webhook-приёмником, фактическими stop/start имитатора и объединением его счётчиков до/после перезапуска.
- [Техническая инструкция](../technical_manual.md) содержит параметры и команды воспроизведения.
- API использует реальный `docker/api/services/ocr_service.py` в собранном контейнере, `LLM_GATEWAY_BASE_URL=https://gateway-stub:8000`, отдельный синтетический Bearer и `LLM_GATEWAY_CA_CERT=/etc/act-e2e-ca/ca.crt`.

Синтетический CA и серверный сертификат созданы на один день с SAN `localhost`, `gateway-stub`, `127.0.0.1`. Проверка цепочки через `openssl verify` успешна. Клиенты nginx и имитатора используют `ACT_E2E_CA`; TLS verification не отключалась.

## 2. Конфигурация и образы

`docker compose ... -f scripts/e2e_v2_cpu_stack.yml config --quiet` завершился с exit status 0. Разбор resolved JSON подтвердил маршрут API к HTTPS-имитатору, отсутствие `VLLM_URL`, `DOCKER_HOST`, GPU reservation и локального vLLM.

Сборка `api frontend nginx` завершилась с exit status 0; frontend Vite обработал 64 модуля. Идентификаторы фактически запущенных AMD64-образов:

| Образ | Image ID |
| --- | --- |
| `act-processor-3003-api:latest` | `sha256:ece90d735d698492102f458ac9920fad5f59359561d0d8cf4d5330201d213293` |
| `act-processor-3003-frontend:latest` | `sha256:4a2c973433a504464beb5cbb889ed9228361e922a35c2181569e6714d52aaf5f` |
| `act-processor-3003-nginx:latest` | `sha256:58b71a0ea8f2cad57f2d0706d483bf817acbc9b75402468784e4b23b370c06c3` |
| `postgres:18.6` | `sha256:8bca9649e52d948114ccc8164b55b7ab26b64e729893e420114bb5c87bf7c7cc` |

## 3. Сквозной прогон

Изолированный проект `act-processor-3003` запущен с синтетической средой, отдельными томами, портами приложения 18080/18443 и точки управления имитатором 18444. Перед прогоном приложение и HTTPS-имитатор отвечали 200 через доверенный CA. Все `db`, `api`, `frontend`, `nginx` завершили сценарий в состоянии `healthy`.

Команда без секретов в фиксируемом виде:

```bash
ACT_E2E_API_KEY=<синтетический> ACT_E2E_ADMIN_PASSWORD=<синтетический> \
ACT_E2E_CA=<временный-CA> ACT_E2E_BASE_URL=https://localhost:18443 \
ACT_E2E_STUB_URL=https://localhost:18444 ACT_E2E_DOCKER_PREFIX=act-processor-3003 \
ACT_E2E_GATEWAY_CONTAINER=act-processor-3003-gateway ACT_E2E_STATIC_DIR=/app/static/acts \
.venv/bin/python scripts/e2e_v2_regression.py
```

Exit status: **0**. Итог: **106 проверок**, 52 вызова имитатора, 10 уникальных webhook-событий.

Подтверждено:

- v2: обе стороны синтетического акта прошли API → реальный OCR-клиент → HTTPS-имитатор, получены `COMPLETED/ACCEPTED` и правильные фактические стороны;
- v1 `/process-act` прошёл тот же маршрут и вернул `ACCEPTED`;
- имитатор принял отдельный Bearer, модель `qwen3.8-ocr` и JPEG data URL; `gateway_errors` пуст;
- идемпотентный повтор, повторная сверка и ручной review не вызывали новую модель; частичная замена читала только изменённую сторону;
- очередь вернула `429 QUEUE_FULL` с `Retry-After`, задание после задержки завершилось;
- HTTP 500 имитатора и фактическая остановка контейнера шлюза вернули безопасную `503 MODEL_UNAVAILABLE` с сохранением `FAILED`; повтор после восстановления завершился успешно;
- HMAC webhook, retry и все события `job.completed`, `job.failed`, `verification.completed` подтверждены без содержимого актов;
- при остановке БД публичный вызов вернул `503 DB_UNAVAILABLE`; после восстановления сохранились 6 заданий, 11 страниц, 9 ревизий и 11 файлов с совпадающим общим SHA-256;
- TTL, 19 публичных кодов ошибок, frontend, RapiDoc/OpenAPI и retention успешно проверены.

## 4. Сетевые маршруты

- `api`, `db`, `frontend` находятся только в `act-processor-3003_internal` с `Internal=true`.
- `nginx` и `gateway-stub` дополнительно подключены к test-only `edge` для HTTPS-доступа с хоста; это не даёт API внешнего маршрута.
- Из контейнера API HTTPS `https://gateway-stub:8000/health` с указанным CA вернул 200.
- DNS `vllm` в API не разрешается; такого Compose-сервиса нет.
- Пробное TCP-подключение API к внешнему `1.1.1.1:443` завершилось ожидаемой сетевой ошибкой; данные не отправлялись.
- NVIDIA DeviceRequests у API отсутствуют. Локальная модель и GPU не использовались.

Webhook между API и локальным приёмником использовал HTTP только внутри изолированной сети. Это не подтверждение HTTPS/TLS внешнего Стройбата; HMAC и доставка проверены отдельно от маршрута инференса.

## 5. Общие проверки

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/ -q` | 0 | 407 passed, 12 skipped; пропущены только PostgreSQL-тесты без `ACT_TEST_DATABASE_URL`. Схема БД карточкой не менялась, а реальные операции с БД прошли в E2E. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` | 0 | 13 passed. |
| `.venv/bin/python -m py_compile scripts/e2e_v2_regression.py` | 0 | Синтаксис сценария корректен. |
| `docker exec act-processor-3003-nginx nginx -t` | 0 | Конфигурация nginx корректна. |
| `git diff --check` | 0 | Ошибок форматирования нет; предупреждение относится к предшествующим CRLF в `router_acts.py`. |

## 6. Границы и очистка

- Имитатор подтверждает интеграцию приложения с OpenAI-совместимым HTTPS API, но не совместимость с реальным LiteLLM, качество Qwen3.8/LoRA, лимиты платформы и промышленную сеть. Эти проверки относятся к 5.003–5.005.
- Проект `act-processor-3003`, его тома, сети, три тестовых образа, временные CA/сертификаты и pycache удалены. Рабочие проекты и пользовательские данные не затрагивались.
- Evidence не содержит секретов, закрытых ключей, изображений, распознанных полей, эталонов заявок или содержимого webhook.
