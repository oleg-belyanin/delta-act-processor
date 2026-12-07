# Восстановление после сбоя

## Если сервер выключился или перезагрузился

1. Подключиться к серверу.
2. Перейти в папку проекта.
3. Проверить контейнеры: `docker compose ps`.
4. Запустить систему: `docker compose --profile gpu up -d`.
5. Проверить сайт и healthcheck: `curl -k https://localhost/health`.

## Если не работает сайт

1. Проверить nginx: `docker compose logs nginx`.
2. Проверить API: `docker compose logs api`.
3. Проверить состояние контейнеров: `docker compose ps`.
4. Перезапустить nginx: `docker compose restart nginx`.

## Если не работает распознавание

1. Проверить GPU: `nvidia-smi`.
2. Проверить vLLM: `docker compose logs vllm`.
3. Проверить наличие модели: `ls -la models/Qwen3-VL-8B-Instruct`.
4. Перезапустить vLLM: `docker compose restart vllm`.

## Если повреждена база данных

1. Остановить систему: `docker compose down`.
2. Запустить только БД: `docker compose up -d db`.
3. Восстановить дамп: `docker compose exec -T db psql -U acts acts < backup_acts.sql`.
4. Запустить систему: `docker compose --profile gpu up -d`.

## Что нужно регулярно копировать

- дамп PostgreSQL;
- папку `static/acts`;
- папки `stage1_demo/labels` и `stage1_demo/dataset`;
- папку `models`;
- файл `.env`;
- папку `config`.

## Минимальный набор команд для бэкапа

```bash
docker compose exec db pg_dump -U acts acts > backup_acts.sql
tar -czf static_acts_backup.tar.gz static/acts
tar -czf labels_dataset_backup.tar.gz stage1_demo/labels stage1_demo/dataset
tar -czf models_backup.tar.gz models
tar -czf config_backup.tar.gz .env config
```
