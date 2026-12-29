# Техническая инструкция

> Основной runtime — CPU-only: `db`, `api`, `frontend` и `nginx`, инференс через платформенный
> LLM-шлюз. Прежний стенд Qwen3-VL-8B и обучение сохранены в `docker-compose.legacy-gpu.yml`
> с профилем `legacy-gpu`. Архитектура и подтверждённые версии — [architecture.md](architecture.md).

## Назначение проекта

Система предназначена для распознавания бумажных актов по фотографии. Фото акта отправляется в backend, backend передаёт изображение через OpenAI-совместимый LLM-шлюз, получает JSON с распознанными полями, проверяет результат и сохраняет акт в PostgreSQL. Оператор может открыть акт в веб-интерфейсе, проверить данные, исправить ошибки и финализировать результат для дальнейшего дообучения модели.

## Состав системы

- `nginx` — внешний reverse proxy, точка входа для сайта и API.
- `frontend` — веб-интерфейс оператора на React.
- `api` — backend на FastAPI.
- `db` — PostgreSQL с актами, пользователями и датасетом.
- `stage1_demo` — промпты, разметка и датасет для обучения.
- `static/acts` — сохранённые фотографии актов.

Локальные `vllm`, `docker-proxy`, веса и обучающие зависимости входят только в прежний GPU-контур.

## Требования к серверу

- Linux x86_64.
- Docker и Docker Compose plugin.
- Для целевого runtime: 8 vCPU, 32 GB RAM, SSD 500 GB.
- Сетевой доступ к `llmgate.delta.local:8443` и доверенный CA.
- Локальные GPU, NVIDIA driver и NVIDIA Container Toolkit основному runtime не нужны.

## Настройка окружения

В корне проекта должен быть файл `.env`. Если запускать систему через `scripts/start.sh`, файл `.env` создаётся автоматически из `.env.example`, если его ещё нет.

Сгенерировать секреты можно командой:

```bash
python scripts/generate_secrets.py
```

Команда выведет готовые значения для `POSTGRES_PASSWORD`, `JWT_SECRET_KEY` и `API_KEY`. Их нужно перенести в `.env`.

Минимально важные параметры:

```env
POSTGRES_PASSWORD=strong_random_password
JWT_SECRET_KEY=very_long_random_secret
API_KEY=very_long_random_api_key
REQUIRE_API_KEY=false
APP_ENV=development
CORS_ORIGINS=https://your-domain.example
LLM_GATEWAY_BASE_URL=https://llmgate.delta.local:8443
LLM_GATEWAY_MODEL=qwen3.8
LLM_GATEWAY_API_KEY=<отдельный-ключ-OCR>
```

Обычный demo-запуск работает без API-ключа. Для production используйте `docker-compose.prod.yml`: он включает `REQUIRE_API_KEY=true` и требует заполненный `API_KEY`.

Если используется запуск без домена, в `CORS_ORIGINS` можно указать адрес сервера с портом, например:

```env
CORS_ORIGINS=https://192.168.1.50
```

## Проверка модели

Основной runtime не хранит веса. В 3.003 использован имитатор. На первичном стенде 4.012 проверяется документация, в 4.013 — реальная базовая Qwen3.8 через LiteLLM, в 5.003 — подключение допущенного адаптера. До подключения реального шлюза API запускается, а OCR возвращает контрактную `MODEL_UNAVAILABLE`.

Для прежнего GPU-стенда модель должна лежать в `MODEL_HOST_DIR`, по умолчанию `models/Qwen3-VL-8B-Instruct`. Инструкция по переключению прежних моделей — [archive/model_switching.md](archive/model_switching.md); регламент LoRA для платформенного стека — [architecture.md](architecture.md) §6.4.

### Целевой LLM-шлюз и внешние модели

Основной runtime сервиса OCR использует только `https://llmgate.delta.local:8443/v1` и отдельный серверный ключ OCR. LiteLLM выбирает заранее настроенный `api_base`; все backend-соединения проходят Check Point Security Gateway. Внутренний маршрут `qwen3.8` (после допуска LoRA — `qwen3.8-ocr`) направляется к `llm.delta.local:8000` по stateful fast path без AI-инспекции. Прямой доступ OCR к GPU, обход Security Gateway и произвольный внешний `api_base` не настраиваются.

OpenAI-совместимый клиент в `docker/api/services/ocr_service.py` настраивается серверными переменными:

- `LLM_GATEWAY_BASE_URL=https://llmgate.delta.local:8443` — базовый адрес без `/v1`; клиент вызывает `/v1/chat/completions`. Адрес с завершающим `/v1` также принимается без дублирования пути. Явно заданный адрес имеет приоритет над прежними `VLLM_URL`/`VLLM_MODEL`.
- `LLM_GATEWAY_MODEL=qwen3.8` задаётся явно для первого запуска. В примере окружения, Compose и клиенте по умолчанию выбран конечный маршрут `qwen3.8-ocr`, который требует реализации и приёмки LoRA.
- `LLM_GATEWAY_API_KEY` — отдельный ключ OCR, передаётся только в заголовке `Authorization: Bearer`.
- `LLM_GATEWAY_CA_CERT` — необязательный путь к PEM корпоративного УЦ. Без него HTTPS-клиент использует стандартное доверенное хранилище CA; проверка TLS всегда включена, отключение `verify` не поддерживается.

Запрос содержит изображение как JPEG data URL и `chat_template_kwargs.enable_thinking=false`. Таймаут ограничен `OCR_TIMEOUT`/настройкой обработки. Повторяются только таймауты, временные сетевые ошибки, неразобранные ответы и HTTP 429/500/503 в пределах `OCR_RECOGNIZE_ATTEMPTS`; HTTP 400/401/403 сразу возвращают нормализованную ошибку. Ключ, prompt, эталон заявки, изображение и тело ответа шлюза в журнал не записываются.

Внешние согласованные FQDN проходят Check Point HTTPS Inspection и AI Agent Security; прочие назначения отклоняются. AI Guardrails / Guard API дополняет проверку входа, выхода и custom API, но не проксирует трафик. Сервис OCR и LiteLLM не имеют прямого внешнего egress, внешние ключи провайдеров на сервере OCR не хранятся. Fallback настраивается только между совместимыми deployment и не обходит проверку нового destination. Ошибка обязательной внешней проверки возвращает безопасную ошибку (fail-closed). Отказ AI-blade или Guard API не останавливает внутренний fast path при исправном Security Gateway; полный отказ Security Gateway обрабатывается HA-схемой платформы.

До завершения карточки 5.009 внешние OCR-модели для фотографий актов не используются: первый срез Check Point рассчитан на текст, а защита изображений, обработка ПДн и потоковые ответы требуют отдельной стендовой приёмки. Workforce AI Security администрируется на рабочих местах и не заменяет серверный контроль OCR.

## Идентифицируемый выпуск и офлайн-установка

До доступности GitLab действуют [команды первичного запуска через GitHub и Windows VDI](admin-first-start.md). Вход HTTP включён по умолчанию. В базовом Compose `HTTP_API_BIND_IP=127.0.0.1`, `HTTP_API_PORT=18080`. На первом стенде адрес 10.77.95.68 с ограничением источников по NET-11. До выдачи сертификата предприятия доступны документация и API по HTTP только с синтетическими данными и тестовым ключом. После получения сертификата для проверки HTTPS на VDI без DNS имени OCR используйте `--resolve ocr.delta.local:443:10.77.95.68` в curl и `https://10.77.95.68/v2/docs` в браузере при доверенном IP SAN. Прямой доступ должен быть разрешён. Примеры локальной диагностики с отключённой проверкой TLS для стенда запрещены. Сохраните штатный URL API, настройки CORS, проверку TLS и DNS на ВМ.

Для целевой поставки используется [повторяемый AMD64-выпуск](release.md). `scripts/build_release.py` закрепляет `VERSION`, полный commit и хеш дерева, собирает `api`/`frontend`/`nginx` для linux/amd64, сохраняет PostgreSQL и формирует Docker-архивы, манифест, SHA256SUMS, CycloneDX SBOM, Trivy и Gitleaks. Номер повторно используется только для неизменённого снапшота; после частичного сбоя готовые компоненты переиспользуются.

`scripts/verify_release.py` проверяет чистую распаковку, все хеши, digest/Image ID и запускает изолированный HTTPS-стек с `docker load`, `--no-build --pull never` и полным v1/v2 E2E на синтетических данных. На целевом сервере исходники распаковываются из архива выпуска, а Compose дополнительно получает `docker-compose.release.yml`; базовые образы и зависимости из внешней сети не загружаются. Команды сборки, проверки и запуска приведены в [инструкции поставки](release.md).

Для эксплуатации `scripts/release_lifecycle.py` поддерживает `install`, `update` и `rollback`. Выпуски находятся в `releases/<VERSION>`, а `.env`, конфигурация, фотографии, разметка и датасеты сохраняются в `shared`. Перед обновлением/откатом проверяются health, место, версии и миграции, создаются проверенный custom-format `pg_dump` и копия настроек. Все запуски выполняются с `--no-build --pull never`; `down -v` не предусмотрен. Автоматический откат допускается при совпадающей схеме БД. Подробные команды, восстановление после неуспешного запуска и E2E-прогон описаны в [регламенте жизненного цикла](lifecycle.md).

## Сборка из исходников для разработки

```bash
docker compose build api frontend nginx
```

## Запуск

Основной CPU-only runtime:

```bash
docker compose up -d db api frontend nginx
```

Для development используется `docker-compose.dev.yml`, для Mac — `docker-compose.mac.yml`; оба варианта обращаются к платформенному шлюзу и не требуют Ollama, MLX или локальных весов.

Для production-запуска используйте дополнительный compose-файл, который требует обязательные секреты приложения. Для OCR также задайте ключ шлюза:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Проверка контейнеров:

```bash
docker compose ps
```

Проверка backend:

```bash
curl -k https://localhost/health
```

### Прежний GPU-стенд

Прежний Qwen3-VL-8B, Docker socket proxy и обучение запускаются только явно выделенным профилем:

```bash
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu build api frontend nginx vllm
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu up -d
```

На GPU-сервере комплексная проверка прежнего контура выполняется командой `bash scripts/check_gpu_runtime.sh`.

### Изолированная проверка CPU-стека с HTTPS-имитатором

[scripts/e2e_v2_cpu_stack.yml](../scripts/e2e_v2_cpu_stack.yml) добавляет HTTPS-имитатор LLM-шлюза к изолированному production-стеку. API, PostgreSQL и frontend находятся только во внутренней сети без внешнего маршрута; edge-сеть используется nginx и точкой управления имитатором для доступа с хоста. Синтетический CA и серверный сертификат должны иметь SAN `localhost` и `gateway-stub`.

Перед запуском задаются синтетические `POSTGRES_PASSWORD`, `API_KEY`, `JWT_SECRET_KEY`, `ADMIN_PASSWORD`, `LLM_GATEWAY_API_KEY` и `STROYBAT_WEBHOOK_SECRET`. Пути: `ACT_E2E_TLS_DIR` содержит `server.crt`/`server.key`, `ACT_E2E_CA_DIR` — `ca.crt`. Запуск:

```bash
export ACT_E2E_DOCKER_PREFIX=act-processor-3003
export ACT_E2E_API_IMAGE=act-processor-3003-api
export ACT_E2E_TLS_DIR=/absolute/path/to/synthetic-tls
export ACT_E2E_CA_DIR=/absolute/path/to/synthetic-ca
export HTTP_PORT=18080 HTTPS_PORT=18443 TLS_SERVER_NAME=localhost

docker compose -p "$ACT_E2E_DOCKER_PREFIX" --env-file /dev/null \
  -f docker-compose.yml -f docker-compose.prod.yml build api frontend nginx
docker compose -p "$ACT_E2E_DOCKER_PREFIX" --env-file /dev/null \
  -f docker-compose.yml -f docker-compose.prod.yml -f scripts/e2e_v2_cpu_stack.yml up -d --no-build

ACT_E2E_API_KEY=<синтетический> ACT_E2E_ADMIN_PASSWORD=<синтетический> \
ACT_E2E_CA="$ACT_E2E_CA_DIR/ca.crt" ACT_E2E_BASE_URL=https://localhost:18443 \
ACT_E2E_STUB_URL=https://localhost:18444 ACT_E2E_DOCKER_PREFIX="$ACT_E2E_DOCKER_PREFIX" \
ACT_E2E_GATEWAY_CONTAINER="$ACT_E2E_DOCKER_PREFIX-gateway" ACT_E2E_STATIC_DIR=/app/static/acts \
.venv/bin/python scripts/e2e_v2_regression.py
```

Сценарий проверяет v1/v2, обе стороны, Bearer/модель/JPEG на имитаторе, очередь, ошибки, HTTP 500 и фактическую остановку/запуск шлюза, webhook, сохранение при перезапуске API/БД и retention. После проверки одноразовый проект удаляется тем же набором Compose-файлов с `down -v`; рабочий проект этой командой не запускается.

## Вход в веб-интерфейс

Открыть в браузере:

```text
https://SERVER_IP
```

После первого входа администратор должен сменить стандартный пароль и создать пользователей с нужными ролями.

## Роли пользователей

- `admin` — настройки, пользователи, разметка, акты, аналитика; обучение — только в прежнем GPU-контуре.
- `operator` — работа с актами и корректировка.
- `manager` — просмотр аналитики.

## API обработки акта

Доступны прежний синхронный `POST /process-act` для одной лицевой стороны и `/v2` с независимыми
страницами, обязательными реквизитами заявки/эталона, `wait=true`, очередью, опросом, повторной сверкой,
ревизиями и webhook. Замена конкретной фотографии выполняется новым `request_id` со связями
`replaces_request_id`/`replaces_photo_id`: частичный запрос использует сохранённые чтения остальных страниц,
а в полном наборе повторно читаются только изменённые фотографии. После финального решения оператора новые
изменения отклоняются с `REVIEW_ALREADY_COMPLETED`.

В multipart-запросе `/v2/process-act` файлы передаются повторяемым полем `files`: `files[i]` соответствует
`pages[i]`, число файлов и элементов `pages` должно совпадать. `file_key` остаётся логическим идентификатором
страницы и не задаёт имя multipart-части. Лишние файловые поля и прежние части `<file_key>` отклоняются.

`API_V2_RESULT_TTL_MONTHS=3` задаёт три календарных месяца от завершения каждой автоматической, повторной
или ручной ревизии; у незавершённого задания `expires_at` равен `null`, после истечения возвращается
`410 RESULT_EXPIRED`. Полная целевая спецификация — [stroybat_api_contract_v2.md](stroybat_api_contract_v2.md);
исходный baseline — в [матрице 1.001](evidence/implementation-baseline-2026-12-16.md). Фактическая сторона
определяется по `document_heading` из OCR: `ЗАКАЗ-НАРЯД №` или `АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ`; при
расхождении с клиентским признаком добавляется `side_mismatch`, при неизвестной стороне — `side_unknown`.
Повторные страницы обеих сторон и continuation объединяются с привязкой замечаний к фотографии. Сверка
выполняет все правила раздела 4.1 контракта: `task_type` и префикс, договор/объект/клиент/адрес/исполнитель,
позиции, нулевая ТМ, включение ТМЦ в услугу, итог и сумма прописью, паспорт физического лица и
`reference_missing`. Расхождения попадают в `issues` и `comparison_issues` с привязкой к странице; исходные
распознанные значения не изменяются. Предупреждения дают `PENDING_REVIEW`, ошибки — `REJECTED`, информационное
включение ТМЦ в услугу само по себе не отклоняет акт. `GET /v2/docs` открывает локальный RapiDoc 15.0.0, а
`GET /v2/openapi.json` возвращает только схему API v2; оба endpoint read-only, не запускают OCR и доступны без
рабочего Bearer-ключа. RapiDoc использует `focused`-навигацию, перенос длинных названий, древовидные схемы с
описаниями и ограничениями полей, Components, поиск, синтетические примеры и curl. Для TRY используется тот же
`Bearer <API_KEY>` и текущий HTTPS-origin; ключ не сохраняется в браузере. JS размещён локально и отдаётся через
`/v2/docs/rapidoc-15.0.0.min.js`, внешний CDN не нужен. Отдельные правила nginx проксируют документацию и этот
файл в FastAPI до SPA fallback. Генерируемая схема автоматически сравнивается с
`docs/stroybat_api_v2.openapi.yaml`; общие `/docs` и `/openapi.json` продолжают описывать всё приложение.

Очередь v2 хранится в PostgreSQL. `API_V2_QUEUE_LIMIT` атомарно ограничивает сумму `QUEUED + PROCESSING` при создании и повторе `FAILED`; переполнение возвращает `429 QUEUE_FULL` с `Retry-After: 60`, недоступность БД — `503 DB_UNAVAILABLE` с тем же заголовком. Фоновый воркер и `wait=true` используют одну задачу на активную попытку; ожидание повторной отправки также длится до `API_V2_WAIT_TIMEOUT`, а по таймауту обработка продолжается. При штатной остановке API активные задачи отменяются и возвращаются в `QUEUED`. После аварийного завершения воркер при старте возвращает `PROCESSING` старше `API_V2_JOB_STALE_SECONDS` (минимум 1 секунда, по умолчанию 900). Номер попытки проверяется при записи страниц и терминального статуса, поэтому устаревший воркер не создаёт лишнюю ревизию. Повторная сверка изменённого эталона выполняется по сохранённым чтениям без модели и не занимает место в очереди.

Webhook создаёт `job.completed`, `job.failed` и `verification.completed` с уникальным UUID и минимальным уведомлением без распознанных полей. Подпись HMAC-SHA256 вычисляется по `X-Act-Timestamp + "." + raw_request_body`. При пустом `STROYBAT_WEBHOOK_URL` ожидающие события получают `DISABLED`; если URL задан без `STROYBAT_WEBHOOK_SECRET`, HTTP-запрос не создаётся. Сетевая ошибка или не-2xx увеличивает `attempts` и назначает задержку 1, 2, 4, 8, 16, 32, 64 и 128 секунд; после восьмой попытки событие получает `FAILED`. Для более длинной заданной последовательности задержка ограничена 300 секундами. Недоставка события не меняет сохранённый результат и ревизии.

Существующий `POST /acts/{act_id}/correct` с ролью admin/operator в одной транзакции обновляет акт, создаёт review-ревизию v2 и событие `verification.completed`. OCR при этом не вызывается. Повтор после окончательного решения возвращает 409 и не создаёт новую ревизию или событие. Получатель дедуплицирует webhook по `event_id` и может получить результат по `status_url`.

Ниже описан прежний endpoint v1.

Адреса API Стройбата как контрагента интеграции: `stroybat-api.delta.ru`, VIP `10.77.241.47`, delta ext `78.31.160.47`, curator `185.94.109.65`. Они не заменяют адрес сервиса OCR (`ocr.delta.local`) в базовом URL API. Для webhook используется `https://stroybat-api.delta.ru/<согласованный-путь-событий>`; фактический путь, DNS и сетевой маршрут подтверждаются перед настройкой.

Endpoint:

```text
POST /process-act
```

Формат:

```text
multipart/form-data
```

При `REQUIRE_API_KEY=true` нужен заголовок:

```text
Authorization: Bearer <API_KEY>
```

Пример проверки:

```bash
curl -k -X POST https://SERVER_IP/process-act \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -F "request_id=test-001" \
  -F "engineer_id=eng-1" \
  -F "act_number=СЗ12-20001" \
  -F 'stroybat_data={"act_number":"СЗ12-20001"}' \
  -F "image=@act.jpg"
```

Поле `stroybat_data` необязательно в v1. При `verify_mode=shadow` или `on` backend использует его для V2-guard: чтение со справочником сравнивается с независимым чтением; повтор с тем же `request_id` и SHA-256 фото может использовать сохранённые чтения без нового OCR. Режим `off` отключает сверку. Целевые поля эталона v2 и его обязательность относятся только к `/v2` и не меняют прежний v1.

Основные статусы ответа:

- `200` — акт принят.
- `202` — акт требует ручной проверки.
- `422` — акт отклонён, нужны исправления.
- `401` — неверный или отсутствующий API-ключ.
- `413` — файл слишком большой.
- `415` — файл не является допустимым изображением.
- `503` — временная недоступность модели или сохранения в БД; для `MODEL_UNAVAILABLE` возвращается `Retry-After: 60`.
- `500` — прочая внутренняя ошибка backend.

## Работа с актами

Оператор открывает раздел актов, выбирает акт, сверяет фото и распознанные поля, исправляет ошибки и нажимает принятие или отклонение. Подтверждённые оператором данные могут использоваться для обучения.

## Разметка и дообучение

Основной CPU-only runtime содержит разметку и сборку датасета, но не запускает обучение: `TRAINING_ENABLED=false`, учебный scheduler и ручной запуск отключены. Прежний сценарий доступен только в контуре `legacy-gpu`:

1. Фото для обучения находятся в `stage1_demo/acts_train`.
2. Разметка находится в `stage1_demo/labels`.
3. Оператор проверяет и финализирует разметку в интерфейсе.
4. Датасет собирается в `stage1_demo/dataset`.
5. Обучение запускается из веб-интерфейса или скриптом в прежнем GPU-контуре.
6. После успешного обучения модель или адаптер подключается к прежнему vLLM.

Важно: на одной видеокарте прежнего стенда vLLM и обучение могут не помещаться одновременно. Система останавливает vLLM перед обучением и запускает обратно после завершения. Миграция обучения Qwen3.8 выполняется отдельно по карточке 5.001.

## Логи

Backend:

```bash
docker compose logs -f api
```

Нейросеть прежнего GPU-стенда:

```bash
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu logs -f vllm
```

Nginx:

```bash
docker compose logs -f nginx
```

База данных:

```bash
docker compose logs -f db
```

## Остановка

```bash
docker compose down
```

## Перезапуск

```bash
docker compose up -d
```

Для прежнего GPU-стенда используется полная команда с `docker-compose.legacy-gpu.yml --profile legacy-gpu`.

## Обновление проекта

1. Остановить систему или убедиться, что нет обработки важных актов.
2. Обновить файлы проекта способом, принятым у заказчика.
3. Пересобрать изменённые образы.
4. Запустить контейнеры.
5. Проверить `/health`, сайт, загрузку акта и логи.

Команды:

```bash
docker compose build api frontend nginx
docker compose up -d
curl -k https://localhost/health
```

### Схема API v2

Миграция `0006_act_api_v2_contract` добавляет реквизиты заявки и связь замены в `act_jobs`, идентификаторы,
типы, переданную/определённую стороны и счётчик попыток в `act_pages`, а также `task_type` в `acts`.
`act_page_attempts` сохраняет чтения и ошибки каждой попытки страницы. В `act_result_revisions` фиксируются
`act_id`, хэш документа, номер попытки, тип и последовательный номер ревизии. Ограничения не допускают дубли
`source_photo_id` и содержимого внутри задания; создание задания и всех страниц выполняется в одной транзакции.
При миграции прежних записей метаданные восстанавливаются из `request_data`; для старых страниц без внешнего
идентификатора создаётся явный служебный `legacy-<id>`, не выдающийся за идентификатор Стройбата.

## Бэкап

Действующий регламент: [резервное копирование, восстановление и retention](backup_restore.md). Команда `python3 scripts/release_backup.py backup --target /srv/act-processor` создаёт согласованный custom-format `pg_dump`, копирует `.env`, конфигурацию, сертификаты, фотографии, разметку и датасеты, проверяет `pg_restore --list` и SHA-256 точного состава. Готовая копия публикуется атомарно; ежедневный запуск настраивается через systemd timer, ротация управляется `BACKUP_RETENTION_COUNT`.

Перед обновлением и откатом копия также создаётся сценарием жизненного цикла. Копии содержат секреты и персональные данные, хранятся в каталоге с правами 700 и переносятся только в согласованное защищённое хранилище.

## Восстановление БД

Восстановление выполняется `python3 scripts/release_backup.py restore --bundle <архив> --backup <копия> --target <пустой-каталог>` по [регламенту](backup_restore.md#3-восстановление-в-пустой-одноразовый-стек). Сценарий проверяет копию до изменений, восстанавливает БД и файлы в новый одноразовый стек, применяет добавочные миграции при запуске API и подтверждает строгий HTTPS health. После этого проверяются сохранённое задание и идемпотентный повтор без OCR; измеряются RTO/RPO. Рабочий том и исходная установка этой командой не удаляются.

## Частые неисправности

Если сайт не открывается:

```bash
docker compose ps
docker compose logs nginx
```

Если API не отвечает:

```bash
curl -k https://localhost/health
docker compose logs api
```

Если модель недоступна в основном runtime, проверьте DNS, доверенный CA, маршрут к `llmgate.delta.local:8443`, права `LLM_GATEWAY_API_KEY` и логи API. Прямой адрес GPU не настраивается.

Если прежний vLLM падает или отвечает 500:

```bash
nvidia-smi
docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu logs vllm
```
