# Матрица фактической реализации API v2 и базовый прогон — 2026-12-16

- Карточка: 1.001.
- Взято в работу: 2026-12-16T10:39:54+03:00.
- Завершено: 2026-12-16T10:53:15+03:00.
- Время работы: 13m.
- Тип: закрывающий для контура `Локально`.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; исходное рабочее дерево чистое, текущее содержит только изменения карточки.
- Среда: локальный checkout `/home/oleg/PycharmProjects/delta/act_processor`; Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7 (`.venv`); системные Node.js 12.22.9 и npm 8.5.1; Docker 29.6.1, Compose 5.3.1.
- Объект сопоставления: [целевой контракт v2](../stroybat_api_contract_v2.md), [целевой OpenAPI](../stroybat_api_v2.openapi.yaml), backend, nginx и существующие тесты на указанном SHA.
- Границы: использованы статическое сопоставление и автономные тесты с синтетическими изображениями и имитаторами БД/OCR. Реальные PostgreSQL, nginx, LLM-шлюз, модель, GPU, контрольные акты и целевые серверы не проверялись.

## 1. Обозначения и базовое покрытие тестами

- **Реализовано** — требуемый путь присутствует в текущем коде; указанные тесты подтверждают только свой фактический сценарий.
- **Частично** — есть работающий прежний срез, но поля, правила или граничные случаи целевой редакции отличаются.
- **Отсутствует** — целевого поведения в текущем backend/nginx нет.

Основной профильный файл [test_stroybat_v2.py](../../docker/api/tests/test_stroybat_v2.py) содержит 15 тестов: две стороны, async/wait, повтор без OCR, изменение эталона, конфликт страницы, continuation, обязательный оборот, дубль содержимого, невалидный эталон, опрос, FAILED-retry, истечение, запрет повтора после review, схему оборота, ручное review и HMAC webhook. Он использует in-memory state и имитатор OCR ([test_stroybat_v2.py:35–160](../../docker/api/tests/test_stroybat_v2.py)), поэтому не закрывает PostgreSQL-миграции, конкурентных воркеров, nginx или реальный OCR.

Дополнительно правила прежней сверки покрыты [test_verification.py](../../docker/api/tests/test_verification.py), API v1 — [test_verification_api.py](../../docker/api/tests/test_verification_api.py), OCR — [test_ocr_pipeline.py](../../docker/api/tests/test_ocr_pipeline.py) и [test_ocr_parallel.py](../../docker/api/tests/test_ocr_parallel.py). Тестов целевых `task_type`, `source_photo_id`, замены фотографии, определения стороны, `reference_missing`, ТМ/ТМЦ, паспортных данных, `/v2/docs` и `/v2/openapi.json` нет.

## 2. Матрица контракта и OpenAPI против реализации

### 2.1. Транспорт, отправка и публикация схемы

| Требование и источник | Статус | Фактическая реализация | Карточка закрытия |
| --- | --- | --- | --- |
| Bearer-авторизация тем же ключом v1; `401 UNAUTHORIZED` (§2; `BearerAuth`) | Реализовано | Общий `_check_api_key` вызывается в POST и GET ([router_stroybat_v2.py:155–161](../../docker/api/router_stroybat_v2.py), [router_stroybat.py:68–74](../../docker/api/router_stroybat.py)); проверки ключа — [test_stage1_core.py:102–130](../../docker/api/tests/test_stage1_core.py). | Регрессия 2.010 |
| `POST /v2/process-act`, multipart, `wait`; `GET /v2/process-act/{request_id}` | Реализовано | Два endpoint объявлены в [router_stroybat_v2.py:150–159](../../docker/api/router_stroybat_v2.py) и [router_stroybat_v2.py:271–285](../../docker/api/router_stroybat_v2.py); сценарии — [test_stroybat_v2.py:188–205](../../docker/api/tests/test_stroybat_v2.py). | Регрессия 2.010 |
| `request_id`: строгий идентификатор до 100 символов | Реализовано | Общее регулярное выражение проверяется до чтения страниц ([router_stroybat_v2.py:169–171](../../docker/api/router_stroybat_v2.py)). | 2.001, регрессия 2.010 |
| Непустые `engineer_id` и исходный `act_number`; оба возвращаются в ответах и ошибках | Частично | Проверяется только отсутствие multipart-полей, пустая строка проходит; `ProcessActResponse` вообще не содержит этих полей ([router_stroybat_v2.py:190–197](../../docker/api/router_stroybat_v2.py), [models_v2.py:46–59](../../docker/api/models_v2.py)). | 2.001 |
| Обязательный `task_type` 1–4, независимый от префикса; сохранение и возврат | Отсутствует | Поле не принимается, не валидируется и не хранится; в immutable-реквизитах его нет ([router_stroybat_v2.py:113–115](../../docker/api/router_stroybat_v2.py), [models_v2.py:46–59](../../docker/api/models_v2.py)). | 2.001; использование в сверке — 2.006 |
| `act_type=service_order` по умолчанию | Реализовано | Значение по умолчанию и отказ другого типа реализованы ([router_stroybat_v2.py:172–174](../../docker/api/router_stroybat_v2.py)). | 2.001, регрессия 2.010 |
| Обязательный `stroybat_data` | Частично | Отсутствующее или пустое поле превращается в `None` и допускается ([router_stroybat_v2.py:180–195](../../docker/api/router_stroybat_v2.py)). | 2.001 |
| `replaces_request_id` в запросе, ответе и идемпотентности | Отсутствует | Поле отсутствует в парсере, `request_data`, моделях ответа и хэше ([router_stroybat_v2.py:190–195](../../docker/api/router_stroybat_v2.py), [models_v2.py:46–59](../../docker/api/models_v2.py)). | 2.001, 2.004 |
| `GET /v2/docs` и `GET /v2/openapi.json` | Отсутствует | Router объявляет только process/status; nginx имеет только `/v2/process-act`, после чего запросы попадают в SPA fallback ([router_stroybat_v2.py:150–159](../../docker/api/router_stroybat_v2.py), [nginx.conf:96–110](../../docker/nginx/nginx.conf), [nginx.conf:167–176](../../docker/nginx/nginx.conf)). | 2.009 |
| Автоматически генерируемая схема совпадает с целевым OpenAPI | Отсутствует | `openapi_extra` описывает прежний multipart без `task_type`, обязательного эталона и замен; Pydantic-модели не содержат целевых полей ([router_stroybat_v2.py:35–49](../../docker/api/router_stroybat_v2.py), [models_v2.py](../../docker/api/models_v2.py)). Контрактного сравнения в тестах нет. | 2.009 |

### 2.2. Страницы, стороны и ограничения загрузки

| Требование и источник | Статус | Фактическая реализация | Карточка закрытия |
| --- | --- | --- | --- |
| `file_key`, `source_photo_id`, `replaces_photo_id`, `number`, `document_type`, `document_subtype`, nullable `side`, `required` (§3.2; `PageInput`) | Частично | `PageMeta` принимает только `file_key`, `number`, обязательный `side` и `required`; остальные поля запрещены как extra ([models_v2.py:8–14](../../docker/api/models_v2.py)). | 2.001, 2.002 |
| Последовательные `number` от 1 и уникальный `file_key` | Реализовано | Порядок и уникальность проверяются ([router_stroybat_v2.py:97–101](../../docker/api/router_stroybat_v2.py)). | Расширение проверок 2.002 |
| Дубли `source_photo_id`, `number` и содержимого отклоняются | Частично | Дубли номера отсекаются последовательностью, SHA-256 содержимого проверяется; `source_photo_id` отсутствует ([router_stroybat_v2.py:203–224](../../docker/api/router_stroybat_v2.py), [test_stroybat_v2.py:255–268](../../docker/api/tests/test_stroybat_v2.py)). | 2.002 |
| Только front, только back, continuation без других сторон, несколько фотографий одной стороны/типа | Отсутствует | Требуются ровно один front первым, не более одного back и back только последним ([router_stroybat_v2.py:102–107](../../docker/api/router_stroybat_v2.py)). | 2.002, обработка — 2.005 |
| Ровно один файл на `file_key`, лишние и повторные multipart-файлы отклоняются | Частично | Множества имён сравниваются, но преобразование в dict затирает повторный файл с тем же именем до проверки ([router_stroybat_v2.py:199–201](../../docker/api/router_stroybat_v2.py)). | 2.002 |
| Фактическая сторона по заголовкам; `detected_side`, `side_source`, `side_mismatch`, `side_unknown` | Отсутствует | Переданный `side` напрямую выбирает prompt и объединение; классификации заголовка и соответствующих полей/issues нет ([ocr_service.py:420–427](../../docker/api/services/ocr_service.py), [act_v2_service.py:249–255](../../docker/api/services/act_v2_service.py)). | 2.005 |
| `API_V2_REQUIRE_BACK=false`; отсутствие стороны не ошибка на первом этапе | Реализовано | По умолчанию `false`; опциональное прежнее требование back сохранено ([router_stroybat_v2.py:33](../../docker/api/router_stroybat_v2.py), [router_stroybat_v2.py:108–109](../../docker/api/router_stroybat_v2.py)). Жёсткое требование front остаётся отдельным расхождением 2.002. | 2.002 |
| До 10 страниц; JPEG/PNG/WebP; 20 МБ и ~100 Мпикс/страница; 100 МБ файлов | Реализовано | Лимиты и Pillow-проверки применяются ([router_stroybat_v2.py:28–33](../../docker/api/router_stroybat_v2.py), [router_stroybat_v2.py:203–225](../../docker/api/router_stroybat_v2.py), [router_stroybat.py:28–39](../../docker/api/router_stroybat.py)). | Регрессия 2.002, 2.010 |
| nginx 105 МБ и JSON `REQUEST_TOO_LARGE` | Частично | Лимит и JSON заданы, но error JSON не содержит целевых реквизитов и `source_photo_id`; реальный nginx в этой карточке не запускался ([nginx.conf:96–115](../../docker/nginx/nginx.conf)). | 2.001, 2.009, 2.010 |
| QR обрабатывается Стройбатом; отсутствие признака стороны не блокирует приём | Частично | QR в backend не обрабатывается, что соответствует границе; при этом `side=null` отклоняется Pydantic ([models_v2.py:13](../../docker/api/models_v2.py)). Клиентское поведение Стройбата здесь не проверялось. | 2.001, 2.002; интеграция 5.005 |

### 2.3. Эталон заявки

| Требование и источник | Статус | Фактическая реализация | Карточка закрытия |
| --- | --- | --- | --- |
| `schema=stroybat_reference_v1`, строгие типы и запрет неизвестных полей | Частично | Alias и `extra=forbid` есть; обязательные ключи, кроме `schema`, не заданы ([models_v2.py:62–83](../../docker/api/models_v2.py)). | 2.001 |
| Обязательные `act_number`, `date`, `client`, `object_number`, `address`, `grand_total`, `items` с nullable-значениями | Частично | Поля есть, но все необязательны; `act_number` допускает null ([models_v2.py:72–83](../../docker/api/models_v2.py)). | 2.001 |
| Обязательные `contract_number` и `executor_org` | Отсутствует | В модели нет `contract_number`; вместо целевого `executor_org` принимается прежний `executor_name` ([models_v2.py:76–83](../../docker/api/models_v2.py)). | 2.001, сверка — 2.006 |
| Совпадение `stroybat_data.act_number` с верхнеуровневым `act_number` | Отсутствует | После независимого парсинга такой проверки нет ([router_stroybat_v2.py:180–197](../../docker/api/router_stroybat_v2.py)). | 2.001 |
| Старые `engineer_name`, `executor_name`, `expected_works` отклоняются | Частично | `engineer_name` и `expected_works` отклоняются extra=forbid, но `executor_name` явно принимается; normalize_reference также поддерживает legacy-aliases ([models_v2.py:81](../../docker/api/models_v2.py), [verification_service.py:73–75](../../docker/api/services/verification_service.py)). | 2.001; v1 сохранить в 2.010 |
| `reference_missing` для обязательного ключа со значением null | Отсутствует | `normalize_reference` молча пропускает пустые значения и не создаёт issue ([verification_service.py:107–131](../../docker/api/services/verification_service.py)). | 2.006 |
| Эталон не подставляется в распознанные значения | Реализовано | Blind и hinted хранятся раздельно; основной результат формируется из blind ([act_v2_service.py:106–144](../../docker/api/services/act_v2_service.py), [act_v2_service.py:200–207](../../docker/api/services/act_v2_service.py)). | Регрессия 2.005, 2.006 |

### 2.4. Обработка, ответы и сверка

| Требование и источник | Статус | Фактическая реализация | Карточка закрытия |
| --- | --- | --- | --- |
| Async `202`, `Location`, `Retry-After: 2`, сохранение страниц до ответа | Реализовано | Задание/страницы создаются транзакционно; ответ и заголовки формируются ([router_stroybat_v2.py:240–268](../../docker/api/router_stroybat_v2.py), [database.py:513–540](../../docker/api/database.py), [test_stroybat_v2.py:200–205](../../docker/api/tests/test_stroybat_v2.py)). | Docker-регрессия 2.007, 2.010 |
| `wait=true`: 200/202/422/503, таймаут без отмены задания | Реализовано | Ожидание ограничено `WAIT_TIMEOUT`, задача продолжается; HTTP mapping задан ([router_stroybat_v2.py:70–86](../../docker/api/router_stroybat_v2.py), [router_stroybat_v2.py:261–268](../../docker/api/router_stroybat_v2.py)). | Границы и отказы 2.007, 2.010 |
| Опрос всегда читает состояние без модели; 200 для FAILED, 404 и 410 | Реализовано | GET не вызывает OCR и принудительно возвращает 200 существующего задания ([router_stroybat_v2.py:271–285](../../docker/api/router_stroybat_v2.py), [test_stroybat_v2.py:271–298](../../docker/api/tests/test_stroybat_v2.py)). | 2.004, регрессия 2.010 |
| Жизненный цикл QUEUED→PROCESSING→COMPLETED/FAILED и три verification_status | Реализовано | Статусы объявлены и обновляются через claim/complete/fail ([models_v2.py:46–59](../../docker/api/models_v2.py), [database.py:568–598](../../docker/api/database.py), [database.py:670–739](../../docker/api/database.py)). | Конкурентность/восстановление 2.007 |
| Верхнеуровневые `engineer_id`, `act_number`, `task_type`, `replaces_request_id` | Отсутствует | `ProcessActResponse` и `response_payload` их не возвращают ([models_v2.py:46–59](../../docker/api/models_v2.py), [act_v2_service.py:237–258](../../docker/api/services/act_v2_service.py)). | 2.001 |
| `PageOutput`: исходные и заменяемые ID, типы, client/detected side, `side_source`, SHA и статус | Частично | Возвращаются только number/side/file_key/sha256/status ([models_v2.py:25–30](../../docker/api/models_v2.py), [act_v2_service.py:249–255](../../docker/api/services/act_v2_service.py)). | 2.001, 2.002, 2.005 |
| Базовый `ActResult` с recognized/issues/comparison/review-полями | Реализовано | Модель и сборка результата содержат перечисленные группы ([models_v2.py:33–43](../../docker/api/models_v2.py), [act_v2_service.py:178–188](../../docker/api/services/act_v2_service.py)). | Уточнение содержимого 2.005–2.006 |
| Все `issues` и `comparison_issues` имеют code/field/page/source_photo_id/factual side | Частично | `_build_issues` создаёт code, `_result_payload` иногда добавляет page/side; `source_photo_id` нет, comparison_issues сохраняют прежний `reason` и не получают страницу ([act_v2_service.py:158–177](../../docker/api/services/act_v2_service.py), [verification_service.py:221–234](../../docker/api/services/verification_service.py)). | 2.005, 2.006 |
| `form15_order_v2`, объединение front+continuation и `form15_acceptance_back_v1` | Частично | Схемы и последовательное слияние items есть; существующие ограничения не дают обрабатывать несколько back/front ([act_v2_service.py:69–132](../../docker/api/services/act_v2_service.py), [test_stroybat_v2.py:234–245](../../docker/api/tests/test_stroybat_v2.py)). | 2.005 |
| Только оборот с null-полями front и возвращаемым `back` | Отсутствует | Загрузка без front отклоняется до OCR ([router_stroybat_v2.py:102–103](../../docker/api/router_stroybat_v2.py)). | 2.002, 2.005 |
| `wrong_document` при разных номерах front/back; `ambiguous` при конфликте значений | Частично | Обе причины создаются в field_issues, но без source_photo_id; only-back и множественные стороны недоступны ([act_v2_service.py:86–101](../../docker/api/services/act_v2_service.py), [act_v2_service.py:112–129](../../docker/api/services/act_v2_service.py)). | 2.005 |
| Номер/дата/клиент/объект/адрес/позиции/итог по правилам §4.1 | Частично | Прежняя V2-guard сверка поддерживает эти группы, но состав настраиваемых полей уже целевого: по умолчанию не сверяются name и executor; сравнение ведётся по hinted с blind-guard ([verification_service.py:26–70](../../docker/api/services/verification_service.py), [verification_service.py:269–323](../../docker/api/services/verification_service.py)). | 2.006 |
| Номер с префиксом и учёт `task_type` | Частично | `same_act_number` сравнивает core и несовпадающие явные префиксы, но `task_type` отсутствует ([validation_service.py:107–132](../../docker/api/services/validation_service.py)). | 2.001, 2.006 |
| `contract_number` и юридическое лицо `executor_org` | Отсутствует | Эталонная модель и `HEADER_FIELDS` не содержат этих целевых имён; есть только прежний `executor_name` ([models_v2.py:72–83](../../docker/api/models_v2.py), [verification_service.py:26](../../docker/api/services/verification_service.py)). | 2.001, 2.006 |
| Почтовый индекс адреса игнорируется | Отсутствует | Нормализация сохраняет все цифры адреса, отдельного удаления индекса нет ([verification_service.py:94–96](../../docker/api/services/verification_service.py)). | 2.006 |
| Нулевая стоимость ТМ и допустимое включение ТМЦ в услугу | Отсутствует | Общее сравнение строк не распознаёт код ТМ и не реализует эти исключения ([verification_service.py:294–323](../../docker/api/services/verification_service.py)). | 2.006 |
| Сумма прописью сверяется с числовым итогом документа | Отсутствует в runtime v2 | Runtime validation проверяет арифметику items/grand_total, но не сумму прописью; `words_to_number` относится к offline review package, не к `/v2` ([validation_service.py:135–159](../../docker/api/services/validation_service.py)). | 2.006 |
| Паспортные данные физического лица проверяются на обороте | Отсутствует | Back schema содержит passport-поля, но отдельного правила проверки физического лица нет ([ocr_service.py:509–525](../../docker/api/services/ocr_service.py), [validation_service.py:44–104](../../docker/api/services/validation_service.py)). | 2.006 |
| `shadow/on/off` и корректные ACCEPTED/PENDING_REVIEW/REJECTED | Частично | Режимы реализованы и протестированы для прежнего API; любые correction_issues при выключенном manual review дают REJECTED, поэтому целевое разделение warning/error требует доработки ([validation_service.py:64–104](../../docker/api/services/validation_service.py), [test_verification_api.py:78–140](../../docker/api/tests/test_verification_api.py)). | 2.006 |

### 2.5. Повторы, замены, ревизии, webhook и хранение

| Требование и источник | Статус | Фактическая реализация | Карточка закрытия |
| --- | --- | --- | --- |
| `document_hash` по страницам и отдельный reference hash | Реализовано | Канонические SHA-256 рассчитываются по number/side/sha256 и эталону ([act_v2_service.py:52–62](../../docker/api/services/act_v2_service.py), [router_stroybat_v2.py:226–230](../../docker/api/router_stroybat_v2.py)). | Расширение immutable-метаданных 2.002 |
| Идемпотентность всех реквизитов и метаданных фотографий | Частично | Сравниваются document/reference hash и только engineer_id/act_number/act_type; task_type, source IDs, replaces и типы не участвуют ([router_stroybat_v2.py:113–147](../../docker/api/router_stroybat_v2.py)). | 2.001, 2.002 |
| Повтор во время обработки возвращает то же задание без нового OCR | Реализовано | Существующее задание возвращается, model вызывается только process_job после claim ([router_stroybat_v2.py:126–147](../../docker/api/router_stroybat_v2.py), [test_stroybat_v2.py:208–213](../../docker/api/tests/test_stroybat_v2.py)). | Конкурентный сценарий 2.007 |
| Изменение эталона: повторная сверка без модели и новая ревизия | Реализовано | `reverify_job` использует сохранённые readings; complete_v2_job добавляет revision ([act_v2_service.py:221–234](../../docker/api/services/act_v2_service.py), [database.py:718–722](../../docker/api/database.py), [test_stroybat_v2.py:216–224](../../docker/api/tests/test_stroybat_v2.py)). | Приоритет/границы 2.004, 2.007 |
| Изменение содержимого с тем же request_id → 409 | Частично | Для существующих полей реализовано; целевые поля не представлены и потому не проверяются ([router_stroybat_v2.py:126–129](../../docker/api/router_stroybat_v2.py), [test_stroybat_v2.py:227–231](../../docker/api/tests/test_stroybat_v2.py)). | 2.001, 2.002 |
| FAILED-retry в QUEUED с новой попыткой | Реализовано | `retry_count` увеличивается, задание возвращается в QUEUED ([database.py:634–647](../../docker/api/database.py), [test_stroybat_v2.py:279–290](../../docker/api/tests/test_stroybat_v2.py)). | Восстановление 2.007 |
| `REQUEST_NOT_READY`, `REVIEW_ALREADY_COMPLETED`, `RESULT_EXPIRED` | Реализовано для прежнего TTL | Все три ветки есть и покрыты тестами; срок при этом 48 часов, не 3 месяца ([router_stroybat_v2.py:130–143](../../docker/api/router_stroybat_v2.py), [test_stroybat_v2.py:293–306](../../docker/api/tests/test_stroybat_v2.py)). | 2.004 |
| Замена фотографии по `replaces_request_id`/`replaces_photo_id`, новый OCR только заменённой страницы | Отсутствует | Нет полей, поиска прежней фотографии, ошибок PHOTO_NOT_FOUND, связывания или частичного OCR ([router_stroybat_v2.py](../../docker/api/router_stroybat_v2.py), [database.py:55–101](../../docker/api/database.py)). | 2.001–2.005 |
| История ревизий и повторных отправок | Частично | `act_result_revisions` заполняется при complete/reverify/review; отдельной истории замен и попыток страниц нет ([database.py:94–101](../../docker/api/database.py), [database.py:718–722](../../docker/api/database.py), [database.py:829–833](../../docker/api/database.py)). | 2.003, 2.004 |
| Ручное `/acts/{act_id}/correct` обновляет v2 без нового OCR и emits verification.completed | Реализовано | Endpoint вызывает `complete_v2_review`; создаются revision и webhook ([router_acts.py:115–158](../../docker/api/router_acts.py), [database.py:811–834](../../docker/api/database.py), [test_stroybat_v2.py:324–349](../../docker/api/tests/test_stroybat_v2.py)). | Полный сценарий 2.008 |
| Queue limit, конкурентный claim, stale recovery | Реализовано в коде, требует инфраструктурной приёмки | Есть `QUEUE_LIMIT`, `FOR UPDATE SKIP LOCKED`, worker concurrency и requeue stale; существующие v2-тесты не запускают реальные конкурентные транзакции/перезапуск ([database.py:543–598](../../docker/api/database.py), [act_v2_service.py:261–292](../../docker/api/services/act_v2_service.py)). | 2.007 |
| Три webhook, минимальное тело, UUID event_id, HMAC timestamp+raw body | Реализовано | События создаются при complete/fail/review; подпись и заголовки соответствуют контракту ([database.py:650–667](../../docker/api/database.py), [act_v2_service.py:295–327](../../docker/api/services/act_v2_service.py), [test_stroybat_v2.py:352–402](../../docker/api/tests/test_stroybat_v2.py)). | Реальный приёмник 2.008 |
| До 8 попыток, экспонента до 300 с; URL без секрета не отправляет | Реализовано | Retry-статус и задержка ограничены; при пустом секрете HTTP-вызов не выполняется ([database.py:793–808](../../docker/api/database.py), [act_v2_service.py:299–307](../../docker/api/services/act_v2_service.py)). | Негативные сценарии 2.008 |
| Три календарных месяца от завершения каждой ревизии; `API_V2_RESULT_TTL_MONTHS=3` | Отсутствует | Используются `API_V2_RESULT_TTL_HOURS=48` и `NOW()+hours` при создании задания; expires_at не пересчитывается при ревизии ([router_stroybat_v2.py:31](../../docker/api/router_stroybat_v2.py), [database.py:521–523](../../docker/api/database.py), [database.py:711–720](../../docker/api/database.py)). | 2.004 |
| Отчётные реквизиты заявки/фото/ревизий | Частично | request_data и revisions сохраняются, но task_type, source_photo_id, detected side и replacement links отсутствуют ([database.py:55–101](../../docker/api/database.py), [database.py:670–722](../../docker/api/database.py)). | 2.001–2.005 |
| Без специальных фотокопий для отчётности; временные страницы удаляются по отдельной политике | Частично | Специальных копий для отчётности нет; загруженные страницы остаются в STATIC_DIR, общий retention очищает image_path/reading, но целевой срок результата не реализован ([router_stroybat_v2.py:233–246](../../docker/api/router_stroybat_v2.py), [database.py:461–480](../../docker/api/database.py)). | 2.004, политика 4.003 |
| Полный набор error codes и page/source context | Частично | Большинство прежних кодов и Retry-After есть; отсутствуют PHOTO_NOT_FOUND и source_photo_id, модель ответа не содержит реквизитов заявки ([models_v2.py:17–22](../../docker/api/models_v2.py), [router_stroybat_v2.py:52–67](../../docker/api/router_stroybat_v2.py)). | 2.001, 2.004, 2.009 |
| Требования к Стройбату §14: неблокирующий UX, хранение ID, роли, замены, проверка webhook | Отсутствует подтверждение | Это поведение внешнего клиента, в checkout его реализации нет; локальный backend-прогон не может подтвердить интеграционные требования. | 5.005 |

## 3. Схема БД, nginx и OpenAPI: краткий вывод

Текущая миграция `0005_act_api_v2` создаёт `act_jobs`, `act_pages`, `act_result_revisions`, `webhook_events` ([database.py:53–117](../../docker/api/database.py)). В `act_pages` уникальны только `(request_id,page_number)` и `(request_id,file_key)`; целевых ограничений и колонок для source/replacement/type/detected side нет. `act_jobs.expires_at` обязателен и рассчитывается в часах при создании. Атомарное создание задания/страниц и `SKIP LOCKED` уже есть; миграция прежней схемы к целевой, новые связи и Docker-приёмка относятся к 2.003.

nginx уже ограничивает v2 105 МБ и проксирует process/status в API, но отдельных documentation location нет. Целевой OpenAPI содержит четыре операции и webhooks; фактический router предоставляет две v2-операции, а webhook является исходящим клиентским вызовом и поэтому не появляется как входящий FastAPI path. Согласование генерируемой и эталонной схем закреплено за 2.009.

## 4. Текущий API v1

### 4.1. Интеграционный `POST /process-act`

- Multipart: обязательные `request_id`, `engineer_id`, `act_number`, одно `image`; необязательные `act_type`, `stroybat_data`; Bearer и dev-only `X-Test-Mode` ([router_stroybat.py:174–184](../../docker/api/router_stroybat.py)).
- Синхронная обработка одной лицевой стороны, JPEG/PNG/WebP до 20 МБ и ~100 Мпикс; ответы 200/202/422/503 и прежняя структура `status`, `recognized_data`, `issues`, `comparison_issues` ([router_stroybat.py:336–396](../../docker/api/router_stroybat.py)).
- При включённой сверке повтор того же request_id и SHA-256 использует сохранённые blind/hinted без модели ([router_stroybat.py:250–333](../../docker/api/router_stroybat.py)).
- Сохранение v1 и совместная регрессия v1/v2 закреплены за 2.010; изменять v1 ради целевых полей v2 не требуется.

### 4.2. Операторское и административное API текущего приложения

- `POST /auth/login`; `GET /health`.
- `GET /acts`, `GET /acts/{act_id}`, `GET /acts/images/{filename}`, `POST /acts/{act_id}/correct`.
- `GET /analytics/summary`, `GET /analytics/engineers/{engineer_id}`, `GET /analytics/export`.
- `GET/PUT /settings/*`, `POST /settings/test/neural`; CRUD `/users`; `GET /audit`.
- Labeling endpoints `/labels*`; finetuning endpoints `/finetuning/dataset`, `/finetuning/trigger`, `/finetuning/train`, `/finetuning/train/status`, `/finetuning/history`, `/finetuning/apply-model`, `/finetuning/current-model`.

Эти routes не являются целевым публичным контрактом Стройбата v2; их существование учтено как фактический baseline, а регрессии проверяются общим backend-набором и 2.010.

## 5. GPU- и обучающие зависимости текущего runtime

| Зависимость | Фактическое состояние | Карточка миграции |
| --- | --- | --- |
| Локальный vLLM и модель | Compose содержит `vllm/vllm-openai:v0.11.0`, NVIDIA reservation и `./models/Qwen3-VL-8B-Instruct`; сервис выделен profile `gpu` ([docker-compose.yml:2–41](../../docker-compose.yml)). | 3.002; целевое обучение 5.001 |
| GPU reservation у API | API сам требует NVIDIA device даже при профиле vllm; dev override снимает reservation ([docker-compose.yml:140–147](../../docker-compose.yml), [docker-compose.dev.yml:13–17](../../docker-compose.dev.yml)). | 3.002 |
| Адрес и протокол OCR | По умолчанию `http://vllm:8000`, model `qwen3-vl`; OpenAI-compatible path `/v1/chat/completions`, auto-provider также поддерживает Ollama; Bearer/заданная CA для шлюза не реализованы ([ocr_service.py:82–90](../../docker/api/services/ocr_service.py), [ocr_service.py:158–162](../../docker/api/services/ocr_service.py), [ocr_service.py:667–685](../../docker/api/services/ocr_service.py)). | 3.001, 3.003 |
| Docker socket proxy | `docker-proxy` доступен API по `DOCKER_HOST=tcp://docker-proxy:2375`; API управляет stop/start/restart vLLM ([docker-compose.yml:43–57](../../docker-compose.yml), [docker-compose.yml:98–107](../../docker-compose.yml)). | 3.002 |
| Тома данных и весов | API монтирует labels, labels_back, dataset, models, acts_train, acts_form15_back и базовую Qwen3-VL ([docker-compose.yml:85–97](../../docker-compose.yml)). | 3.002; разделение обучения 5.001 |
| Тяжёлый образ API | Dockerfile устанавливает CUDA torch/torchvision/torchaudio, transformers 4.57.x, LLaMA-Factory commit `dced5f8804bfbf7109ef7c14401db6bd5cce7e53` и docker CLI ([Dockerfile:8–21](../../docker/api/Dockerfile), [Dockerfile:32–38](../../docker/api/Dockerfile)). | 3.002; новый стек 5.001 |
| Обучение в процессе API | `TrainingManager` собирает dataset, останавливает vLLM перед обучением и запускает его после; scheduler стартует вместе с API ([training_service.py:83–140](../../docker/api/services/training_service.py), [training_service.py:191–274](../../docker/api/services/training_service.py), [server.py:110–123](../../docker/api/server.py)). | 3.002, 5.001 |
| Административные функции разметки/обучения | `router_labeling.py`, `router_finetuning.py`, `dataset_service.py`, `training_service.py` и `scripts/finetune_stage1_form15.sh` связаны с локальными весами и датасетами. | 3.002, 5.001 |
| Dev без NVIDIA | Текущий dev override использует Ollama `qwen3-vl:8b` на host.docker.internal, что является прежним малым dev-режимом ([docker-compose.dev.yml:1–17](../../docker-compose.dev.yml)). | 3.001–3.003 |

## 6. Распределение расхождений без изменения объёма этапа 2

| Карточка | Подтверждённый остаток |
| --- | --- |
| 2.001 | Обязательные реквизиты, task_type, строгий эталон, contract/executor, replaces_request_id, верхнеуровневые ответы и error context. |
| 2.002 | Независимые/повторные стороны, nullable side, полные метаданные, дубли и ровно один multipart-файл, полный immutable hash. |
| 2.003 | Новые колонки/ограничения/связи, история замен и попыток, миграция предыдущей PostgreSQL-схемы и конкурентная приёмка. |
| 2.004 | Замены конкретных фотографий, частичный OCR, запрет после review, трёхмесячный календарный TTL и пересчёт expires_at. |
| 2.005 | Определение стороны, side_mismatch/side_unknown, только back, множественные страницы, объединение и page/source/factual-side issues. |
| 2.006 | Полные 13 правил сверки, task_type, договор/исполнитель, индекс, ТМ/ТМЦ, сумма прописью, паспорт, reference_missing и статусы. |
| 2.007 | Реальные конкурентные воркеры, backpressure, приоритет reverify, отказ/перезапуск и отсутствие дублей. |
| 2.008 | Полные негативные webhook-сценарии и сквозное ручное решение с реальным HTTP-приёмником. |
| 2.009 | Documentation endpoints, nginx rules и автоматическое сравнение FastAPI OpenAPI с эталоном. |
| 2.010 | Сквозная HTTPS-регрессия v1/v2, PostgreSQL, файлы, restart, все публичные ошибки и frontend. |
| 3.001–3.003 | HTTPS OpenAI-клиент платформенного шлюза, удаление GPU из обязательного runtime и CPU-стек с имитатором. |
| 4.003 | Политика удаления временных страниц/фото и восстановление, отдельно от TTL результата 2.004. |
| 5.001 | Миграция обучающего стека Qwen3.8 и выделенный GPU ≥80 ГБ. |
| 5.005 | Фактическая интеграционная приёмка внешних требований к Стройбату. |

Новых обязательных работ вне существующих карточек обследование не выявило; объём этапа 2 не изменён.

## 7. Прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/ -v` | 0 | 230 passed, 15 warnings за 14.97 с; warnings — deprecations FastAPI/passlib, падений нет. |
| `cd frontend && npm run build` (до установки зависимостей) | 1 | `vite: not found`; обязательная сборка не засчитана. |
| `cd frontend && npm ci` | 0 | Установлены 135 пакетов строго по lockfile; зафиксированы EBADENGINE для Node.js 12 и 6 npm audit findings (4 moderate, 2 high). Зависимости не обновлялись, lockfile не изменён. |
| `cd frontend && npm run build` (после npm ci) | 1 | Vite 5 не стартовал на Node.js 12: `SyntaxError: Unexpected reserved word` на top-level await; требуется Node.js 18+. Обязательная сборка не засчитана. |
| `docker build --target build --tag act-processor-frontend-build:card-1.001 ./frontend` | 1 | Образ Node.js 22 получен, но шаг `npm ci --no-audit --no-fund` завершился внутренней ошибкой npm `Exit handler never called`; до `npm run build` не дошло. Обязательная сборка не засчитана. |
| `docker run --rm --volume "$PWD/frontend:/app" --workdir /app node:22-alpine sh -c 'node --version && npm --version && npm ci --no-audit --no-fund && npm run build'` | 0 | Node.js 22.24.0, npm 10.9.9; установлены 136 пакетов по lockfile; Vite 5.4.21 собрал 64 модуля за 5.83 с, production `dist` сформирован. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -v` | 0 | 13 passed за 0.19 с при карточке `в работе`; финальный прогон после закрытия — 13 passed за 0.12 с. |
| Проверка относительных ссылок этого evidence скриптом Python | 0 | 144 ссылки проверены, отсутствующих файлов нет. |
| `git diff --check` | 0 | Ошибок форматирования нет; повтор после финального оформления. |

## 8. Идентификаторы и ограничения

- Backend-прогон относится к исходному коду на SHA `b73403df48518c0e8c81499ea2107969985b4919`; изменения карточки ограничены планом и этим evidence и не меняют backend/frontend-код.
- Успешная frontend-сборка выполнена в локальном контейнере `node:22-alpine` (Node.js 22.24.0, npm 10.9.9; image ID `sha256:c96c11305a41cdebda62f4480db5a0603f737cb7eca27bd4646fd4d6496784b8`, digest `sha256:c6834eda01ece9cb38a4d7fac12d334f212bc6361196d8f2346a79ee2b8677bf`) по тем же шагам штатного `frontend/Dockerfile`; это локальная сборка, не проверка изолированного приложения или nginx.
- Локальные тесты не закрывают контуры Docker/Стенд/Протокол и не подтверждают качество OCR, реальную PostgreSQL-миграцию, HTTPS nginx, внешний LLM-шлюз, GPU или поведение Стройбата.
- Созданные проверками `frontend/node_modules`, `frontend/dist` и временные теги Docker-образов удалены после фиксации результатов; `package.json` и `package-lock.json` не изменились.
- Содержимое актов, распознанные поля, реальные эталоны, секреты и пользовательские данные в прогонах и evidence не использовались.
