# 4.018 · Локальная проверка шага 1

30.12.2026, Codex. Начало в 04:48:54 МСК. Оценка до начала работы менее 250 тысяч токенов. Исходная main `42db60b88d5a0bbf3485650b851f66db2df61396`, дерево при старте чистое. Прогон с изменениями плана, тестов и этого протокола. Ubuntu 22.04 x86_64, Bash 5.1.16, Python 3.12.7. [Инструкция](../admin-first-start.md) совпала с копией для GitHub `31a4fe029db6c0abf3a323a398edcf5d3eb0c1c9`. SHA-256 файла `f9a8d31c5fc1f96c6a5b8f46257fe2adc764afc654872653530e7a8469c15a1f`.

## Проверки вне контура

```bash
cmp docs/admin-first-start.md dist/github-4017-compat/docs/admin-first-start.md
.venv/bin/python -m pytest docker/api/tests/test_admin_first_start.py docker/api/tests/test_first_release_compat.py docker/api/tests/test_plan_process.py -q --tb=short
git diff --check
```

Команды завершились с кодом 0, прошли 75 тестов. [Проверки Git Bash](../../docker/api/tests/test_admin_first_start.py) охватывают ошибки получения вложений, SHA-1, SHA-256 и отказ доступа. Удалённая часть шага 1 исполнена локально в Bash с имитацией команд ВМ. При отказах на `sudo -v`, запуске Compose через sudo и запуске системного Python получен код 1 без PREFLIGHT_OK. При разрешённых вызовах код 0. [Профиль ВМ](../../docker/api/tests/test_first_release_compat.py) проверен отдельно на синтетических значениях.

Дополнительно выполнен блок Bash шага 1 с BROWSER_RELEASE_OK на локальной паре вложений [выпуска v2026.12.29.2](github-release-2026-12-29.md). Перед блоком заданы следующие переменные и функции в отдельной оболочке из корня проекта.

```bash
ocr_release_dir="$PWD/dist"
ocr_release_rev=f7a4de58d29ab39cdb885daf6d1ec003ea2963a6
ssh() { echo STOP_BEFORE_SSH; return 73; }
scp() { exit 99; }
git() { exit 98; }
curl() { exit 97; }
```

Получены OK для архива, BROWSER_RELEASE_OK и STOP_BEFORE_SSH. Ожидаемый код блока 73, код проверяющего сценария 0. Вызовов сети и переноса не было.

## Условие закрытия

Проверка с Windows VDI и права на целевой ВМ подтверждаются отдельно внутри контура. Шаг 1 должен завершиться без ошибок со всеми ожидаемыми статусами вплоть до PREFLIGHT_OK. До подтверждения результата карточка остаётся в работе. Шаг 2 относится к 4.012. Вывод и снимки экрана стенда остаются внутри контура.
