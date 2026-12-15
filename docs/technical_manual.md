# Техническая инструкция

> Статус (07.12.2026): описывает **текущий стенд на Qwen3-VL-8B**, который действует до миграции
> на платформенный стек Qwen3.8-27B. Целевая архитектура, подтверждённые версии и регламенты
> перехода — [architecture.md](architecture.md); список «Исправить перед деплоем» — [known_issues.md](known_issues.md).

## Назначение проекта

Система предназначена для распознавания бумажных актов по фотографии. Фото акта отправляется в backend, backend передаёт изображение в нейросеть Qwen3-VL через vLLM, получает JSON с распознанными полями, проверяет результат и сохраняет акт в PostgreSQL. Оператор может открыть акт в веб-интерфейсе, проверить данные, исправить ошибки и финализировать результат для дальнейшего дообучения модели.

## Состав системы

- `nginx` — внешний reverse proxy, точка входа для сайта и API.
- `frontend` — веб-интерфейс оператора на React.
- `api` — backend на FastAPI.
- `db` — PostgreSQL с актами, пользователями и датасетом.
- `vllm` — сервер нейросети Qwen3-VL с OpenAI-compatible API.
- `models` — локальная директория с моделью нейросети.
- `stage1_demo` — промпты, разметка и датасет для обучения.
- `static/acts` — сохранённые фотографии актов.

## Требования к серверу

- Linux x86_64.
- NVIDIA GPU, желательно 24 GB VRAM или больше.
- NVIDIA driver.
- Docker и Docker Compose plugin.
- NVIDIA Container Toolkit.
- 32 GB RAM желательно.
- 100-200 GB свободного места желательно.

Проверка GPU:

```bash
nvidia-smi
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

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
BASE_MODEL_HOST_DIR=/absolute/path/to/base/model
```

Обычный demo-запуск работает без API-ключа. Для production используйте `docker-compose.prod.yml`: он включает `REQUIRE_API_KEY=true` и требует заполненный `API_KEY`.

Если используется запуск без домена, в `CORS_ORIGINS` можно указать адрес сервера с портом, например:

```env
CORS_ORIGINS=https://192.168.1.50
```

## Проверка модели

Перед запуском убедитесь, что модель лежит в ожидаемой директории:

```bash
ls -la models/Qwen3-VL-8B-Instruct
```

Внутри должны быть файлы модели, например `config.json`, tokenizer-файлы и safetensors/weights.

Путь к основной модели задаётся через `MODEL_HOST_DIR` в `.env`. Инструкция по переключению моделей для текущего стенда — [archive/model_switching.md](archive/model_switching.md); регламент LoRA для платформенного стека — [architecture.md](architecture.md) §6.4.

### Целевой LLM-шлюз и внешние модели

После миграции сервис OCR использует только `https://llmgate.delta.local:8443/v1` и отдельный серверный ключ OCR. LiteLLM выбирает заранее настроенный `api_base`; все backend-соединения проходят Check Point Security Gateway. Внутренний `qwen3.8-ocr` направляется к `llm.delta.local:8000` по stateful fast path без AI-инспекции. Прямой доступ OCR к GPU, обход Security Gateway и произвольный внешний `api_base` не настраиваются.

Внешние согласованные FQDN проходят Check Point HTTPS Inspection и AI Agent Security; прочие назначения отклоняются. AI Guardrails / Guard API дополняет проверку входа, выхода и custom API, но не проксирует трафик. Сервис OCR и LiteLLM не имеют прямого внешнего egress, внешние ключи провайдеров на сервере OCR не хранятся. Fallback настраивается только между совместимыми deployment и не обходит проверку нового destination. Ошибка обязательной внешней проверки возвращает безопасную ошибку (fail-closed). Отказ AI-blade или Guard API не останавливает внутренний fast path при исправном Security Gateway; полный отказ Security Gateway обрабатывается HA-схемой платформы.

До завершения карточки 5.009 внешние OCR-модели для фотографий актов не используются: первый срез Check Point рассчитан на текст, а защита изображений, обработка ПДн и потоковые ответы требуют отдельной стендовой приёмки. Workforce AI Security администрируется на рабочих местах и не заменяет серверный контроль OCR.

## Сборка

```bash
docker compose build api frontend vllm
```

## Запуск

Запуск с GPU:

```bash
docker compose --profile gpu up -d db vllm api frontend nginx
```

Для production-запуска используйте дополнительный compose-файл, который требует обязательные секреты:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile gpu up -d
```

Проверка контейнеров:

```bash
docker compose ps
```

Проверка backend:

```bash
curl -k https://localhost/health
```

На GPU-сервере можно запустить комплексную проверку:

```bash
bash scripts/check_gpu_runtime.sh
```

## Вход в веб-интерфейс

Открыть в браузере:

```text
https://SERVER_IP
```

После первого входа администратор должен сменить стандартный пароль и создать пользователей с нужными ролями.

## Роли пользователей

- `admin` — настройки, пользователи, разметка, обучение, акты, аналитика.
- `operator` — работа с актами и корректировка.
- `manager` — просмотр аналитики.

## API обработки акта

Доступны две версии: прежний синхронный `POST /process-act` для одной лицевой стороны и `/v2/process-act`
для многостраничных актов, очереди, опроса результата и webhook. Полный контракт и переменные окружения v2 —
[stroybat_api_contract_v2.md](stroybat_api_contract_v2.md). Ниже описан прежний endpoint.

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

Поле `stroybat_data` зарезервировано для будущей полноценной сверки с эталонными данными Стройбата. Сейчас backend принимает и сохраняет это поле в истории акта, но строгую бизнес-сверку по нему пока не выполняет, потому что финальная структура данных должна быть согласована отдельно.

Основные статусы ответа:

- `200` — акт принят.
- `202` — акт требует ручной проверки.
- `422` — акт отклонён, нужны исправления.
- `401` — неверный или отсутствующий API-ключ.
- `413` — файл слишком большой.
- `415` — файл не является допустимым изображением.
- `500` — ошибка backend или нейросети.

## Работа с актами

Оператор открывает раздел актов, выбирает акт, сверяет фото и распознанные поля, исправляет ошибки и нажимает принятие или отклонение. Подтверждённые оператором данные могут использоваться для обучения.

## Разметка и дообучение

Основной процесс:

1. Фото для обучения находятся в `stage1_demo/acts_train`.
2. Разметка находится в `stage1_demo/labels`.
3. Оператор проверяет и финализирует разметку в интерфейсе.
4. Датасет собирается в `stage1_demo/dataset`.
5. Обучение запускается из веб-интерфейса или скриптом.
6. После успешного обучения модель или адаптер подключается к vLLM.

Важно: на одной видеокарте vLLM и обучение могут не помещаться одновременно. Система останавливает vLLM перед обучением и запускает обратно после завершения.

## Логи

Backend:

```bash
docker compose logs -f api
```

Нейросеть:

```bash
docker compose logs -f vllm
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
docker compose --profile gpu up -d
```

## Обновление проекта

1. Остановить систему или убедиться, что нет обработки важных актов.
2. Обновить файлы проекта способом, принятым у заказчика.
3. Пересобрать изменённые образы.
4. Запустить контейнеры.
5. Проверить `/health`, сайт, загрузку акта и логи.

Команды:

```bash
docker compose build api frontend vllm
docker compose --profile gpu up -d
curl -k https://localhost/health
```

## Бэкап

Бэкап PostgreSQL:

```bash
docker compose exec db pg_dump -U acts acts > backup_acts.sql
```

Бэкап фотографий:

```bash
tar -czf static_acts_backup.tar.gz static/acts
```

Бэкап разметки и датасета:

```bash
tar -czf labels_dataset_backup.tar.gz stage1_demo/labels stage1_demo/dataset
```

Бэкап модели:

```bash
tar -czf model_backup.tar.gz models
```

## Восстановление БД

```bash
docker compose exec -T db psql -U acts acts < backup_acts.sql
```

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

Если нейросеть падает или отвечает 500:

```bash
nvidia-smi
docker compose logs vllm
```

Если нет GPU в контейнерах:

```bash
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```
