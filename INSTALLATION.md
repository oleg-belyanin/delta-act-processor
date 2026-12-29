# Установка

Для первичного стенда используйте [единый порядок для Windows VDI и Git Bash](docs/admin-first-start.md). Архив GitHub Release переносится по SSH на Linux ВМ. DNS для имени OCR на VDI при первом запуске необязателен. Для SSH и SCP закреплён IP, для HTTPS применяются `curl --resolve` и браузер по имени или IP с проверкой TLS. До приёмки TLS на ВМ доступен HTTP API на 10.77.95.68:18080 для доверенных адресов и синтетических данных. На самой ВМ имя OCR должно разрешаться. Документацию проверяют до выдачи ключа модели, процессор запускают с явным `LLM_GATEWAY_MODEL=qwen3.8`. После приёмки LoRA целевым станет `qwen3.8-ocr`.

Штатная эксплуатация описана в [технической инструкции](docs/technical_manual.md).

Целевая установка выполняется из идентифицированного AMD64-выпуска с готовыми образами, манифестом, SBOM и контрольными суммами. Сборка и загрузка зависимостей на сервере не нужны: см. [офлайн-поставку](docs/release.md) и [регламент установки, обновления и отката](docs/lifecycle.md). После установки настраиваются [ежедневное резервное копирование и сроки хранения](docs/backup_restore.md).

Краткий порядок ручной сборки основного CPU-only runtime для разработки:

1. Подготовить Linux-сервер с Docker и Docker Compose; локальные GPU и NVIDIA Container Toolkit не требуются.
2. Поместить файлы проекта в нужную папку и обеспечить HTTPS-доступ к `llmgate.delta.local:8443`.
3. Создать `.env` по примеру `.env.example`.
4. Сгенерировать секреты командой `python scripts/generate_secrets.py` и перенести значения в `.env` (включая `ADMIN_PASSWORD` — пароль первого администратора, применяется только при первом запуске на пустой базе). Отдельно задать выданный владельцем платформы `LLM_GATEWAY_API_KEY`.
5. Собрать образы: `docker compose -f docker-compose.yml -f docker-compose.prod.yml build api frontend nginx`.
6. Запустить: `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`.
7. Проверить `/health` и открыть интерфейс: `https://SERVER_IP`.

Прежний GPU-стенд сохранён в отдельном контуре: `docker compose -f docker-compose.yml -f docker-compose.legacy-gpu.yml --profile legacy-gpu up -d`. Для него по-прежнему нужны NVIDIA GPU, Container Toolkit и локальные веса Qwen3-VL.

После первого входа обязательно смените стандартный пароль администратора.
