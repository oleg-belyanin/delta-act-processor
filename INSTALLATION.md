# Установка

Актуальная инструкция для установки и запуска находится в `docs/technical_manual.md`.

Краткий порядок:

1. Подготовить Linux-сервер с NVIDIA GPU, Docker и NVIDIA Container Toolkit.
2. Поместить файлы проекта и модель в нужные папки.
3. Создать `.env` по примеру `.env.example`.
4. Сгенерировать секреты командой `python scripts/generate_secrets.py` и перенести значения в `.env` (включая `ADMIN_PASSWORD` — пароль первого администратора, применяется только при первом запуске на пустой базе).
5. Собрать образы: `docker compose build api frontend vllm`.
6. Запустить: `docker compose --profile gpu up -d`.
7. Открыть интерфейс: `https://SERVER_IP`.

После первого входа обязательно смените стандартный пароль администратора.
