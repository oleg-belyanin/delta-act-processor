# Чек-лист перед передачей на аудит и деплой

Основание: пояснительная записка по SAST/SCA от 24.09.2026 (Gitleaks, Trivy, Dependency Track, Bearer, Semgrep).
Описание системы для ИБ: [security_overview.md](security_overview.md).

Отметка `[x]` — выполнено и проверено, `[ ]` — осталось сделать (на сервере или на стороне заказчика).

- [ ] Закрыть замечания по странице «Обучение модели», сборке образов и интерфейсу по ролям (16.10.2026) — см. [known_issues.md → «Исправить перед деплоем»](known_issues.md).

## 1. Сборка и проверка образов

Образы собираются под linux/amd64. Основной runtime — CPU-only с инференсом через LLM-шлюз; реальный шлюз проверяется отдельными стендовыми карточками.

```bash
sudo scripts/prepare_dirs.sh            # на Linux: каталоги данных принадлежат uid 10001 (контейнеры не от root)
docker compose -f docker-compose.yml -f docker-compose.prod.yml build api frontend nginx
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
curl -k https://localhost/health
python scripts/e2e_test.py   # нужны ADMIN_PASSWORD и API_KEY в окружении
```

- [x] `frontend` и `nginx` собираются на `nginx:1.30-alpine`, работают от пользователя nginx; HTTP перенаправляет на HTTPS, самоподписанный сертификат создаётся при первом запуске.
- [x] `api` собирается с `pillow==13.0.0`, `python-multipart==0.0.31`, `fastapi==0.142.2`, `starlette==1.7.0`, `PyJWT==2.15.1` (python-jose заменён: CVE без исправления), работает от uid 10001.
- [x] Юнит-тесты бэкенда (`pytest docker/api/tests`) и сборка frontend проходят.
- [ ] На GPU-сервере: сборка `vllm`, `scripts/check_gpu_runtime.sh`, `scripts/e2e_test.py`, загрузка тестового акта через `/process-act` с реальным фото, проверка, что vLLM от uid 10001 читает веса модели и пишет кэш в `vllm_cache`.
- [ ] На GPU-сервере: `form13_example.local.json` лежит в `stage1_demo/prompts` (иначе в промпте вымышленный пример, а модель обучалась с другим; в логе api будет предупреждение).

## 2. Секреты и пароли

- [x] Значений по умолчанию для `JWT_SECRET_KEY` и `POSTGRES_PASSWORD` в коде и compose нет: без них стенд не стартует.
- [ ] Заполнить `.env` по `.env.example` значениями из `python scripts/generate_secrets.py` (`POSTGRES_PASSWORD`, `JWT_SECRET_KEY`, `API_KEY`, `ADMIN_PASSWORD`).
- [ ] `ADMIN_PASSWORD` задать до первого запуска: админ создаётся только на пустой таблице `users`. Если не задать, пароль будет случайным и выведется в лог: `docker compose logs api | grep администратор`.
- [ ] На уже работающих стендах: сменить пароль `admin` (и `user`), если он остался `admin`.
- [x] `.env` не коммитится (`.gitignore`).

## 3. Архив для аудита и эксплуатационный выпуск

Решение: передаём **без истории git**. История содержит прежние версии отчётов с ФИО и хэш старого пароля `admin`.

- [x] Внутренние отчёты замеров, `docs/*.xlsx`, `*.docx` и файлы Office исключены из репозитория (`.gitignore`, папка `reports/`).
- [x] Реальные данные (ФИО, адреса, номера актов) убраны из тестов, документации, заглушки и промпта. Пример в промпте записан плейсхолдерами; реальные значения лежат в `stage1_demo/prompts/form13_example.local.json` (вне git, `*.local.json` в `.gitignore`) и передаются на сервер отдельно от архива вместе с весами модели.
- [ ] Для эксплуатационной поставки собрать выпуск по [инструкции](release.md): `python scripts/build_release.py --version <vYYYY.MM.DD.N>`. Сценарий использует явный allowlist вместо копирования всей рабочей папки, сохраняет commit и хеш дерева, выполняет `check_no_pii.py` на распакованном снапшоте и Gitleaks, создаёт SBOM/Trivy и SHA256SUMS.
- [ ] Проверить выпуск: `python scripts/verify_release.py <архив-выпуска.tar.gz>`; код возврата 0. Отдельный аудит только закоммиченного HEAD при необходимости выполняется прежним `git archive`, но не заменяет проверенный офлайн-выпуск.
- [ ] На стенде, откуда снят дамп `backups/backup_acts.sql`: сменить пароли `admin` и `user`; сам файл хранить вне репозитория и вне архивов.

## 4. Самопроверка сканерами

- [x] Gitleaks по содержимому архива: утечек нет (`.gitleaks.toml`: исключена только заглушка `YOUR_API_KEY` из примеров).
- [x] Trivy по зависимостям и образам `frontend`, `api`, `nginx`, `postgres`, `docker-socket-proxy`, `vllm`: результаты и остаточные находки в разделе 7 `security_overview.md`.
- [ ] Повторить на сервере перед передачей (базы уязвимостей обновляются):

```bash
gitleaks detect --source . --no-git
trivy fs --scanners vuln,secret --severity HIGH,CRITICAL .
trivy image --severity HIGH,CRITICAL --ignore-unfixed <образ>
```

## 5. Известные остаточные вопросы

- [ ] `npm audit`: vite 5.x / esbuild (уязвимость dev-сервера). В итоговый образ не попадает, закрывается обновлением до vite 8 (мажорное обновление, проверять сборку).
- [ ] Предупреждение `error reading bcrypt version` в логах API: безвредное, связано с passlib 1.7.4 и bcrypt 4.x.
- [ ] Положить сертификат предприятия в `docker/nginx/certs` (`HTTPS_SETUP.md`); до этого работает самоподписанный, который нужно добавить в доверенные у Стройбата.
- [ ] Согласовать с владельцем и ИБ сроки хранения и задать `RETENTION_PHOTO_DAYS`, `RETENTION_V1_RECORD_DAYS`, `RETENTION_V2_RECORD_DAYS`, `RETENTION_V2_REVISION_DAYS`, `RETENTION_WEBHOOK_DAYS`, `RETENTION_AUDIT_DAYS` в `.env` (по умолчанию 0, ничего не удаляется); настроить `BACKUP_RETENTION_COUNT` и внешнее хранилище по [регламенту](backup_restore.md).
- [ ] Решить, куда отправлять журнал действий (JSON-строки логгера `audit` в stdout контейнера api).

## 6. Что сообщить аудиторам

Устранено: хардкод секретов (CWE-798), pillow 11.1.0 → 13.0.0, python-multipart 0.0.20 → 0.0.31, react-router 6.30.6 → 7.18.4, python-jose → PyJWT, fastapi/starlette до актуальных версий, docker CLI 27.3.1 → 29.8.2, базовые образы nginx и пакеты Alpine; удалены внешние подключения (OpenRouter, Telegram, смена адреса нейросети из интерфейса).
Добавлено: HTTPS всегда, контейнеры не от root, журнал действий пользователей, автоудаление по сроку хранения (выключено по умолчанию), обновление пакетов ОС и библиотек в образе vLLM, сверка с заявкой описана в разделе 5а.
Остаточные риски: раздел 8 `security_overview.md`.
