# Повторяемый AMD64-выпуск и офлайн-артефакты — 2026-12-18

- Карточка: 4.001.
- Взято в работу: 2026-12-18T22:39:40+03:00.
- Завершено: 2026-12-18T23:39:38+03:00.
- Время работы: 1h (оценочно).
- Тип: закрывающий для контуров `Локально` и `Docker`; реальный шлюз, модель, Стройбат и целевой сервер не входят в gate.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения 4.001 и предшествующие незакоммиченные результаты карточек этапов 1–3. Точный снапшот дополнительно идентифицирован tree hash и архивом исходников.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7; Docker 29.6.1; Compose 5.3.1; Buildx 0.35.0; OpenSSL 3.0.2; Node.js 22.24.0 в сборочном контейнере.
- Секреты и данные: только синтетические ключи, CA, сертификаты и изображения; Compose использовал `--env-file /dev/null`; реальные `.env`, фотографии, разметка и БД не читались для запуска. `check_no_pii.py` использовал локальные значения только для сравнения без их вывода.

## 1. Реализация

- [release_lib.py](../../scripts/release_lib.py) — неизменяемый формат `VERSION`, allowlist исходников, нормализованный tar.gz, tree hash, безопасная распаковка и SHA256SUMS.
- [build_release.py](../../scripts/build_release.py) — AMD64 Buildx-сборка `api`, `frontend`, `nginx`, закрепление PostgreSQL, Docker-архивы, манифест, Syft CycloneDX, Trivy, Gitleaks и атомарный повтор.
- [docker-compose.release.yml](../../docker-compose.release.yml) — четыре версионных образа и `pull_policy: never`.
- [verify_release.py](../../scripts/verify_release.py) — чистая распаковка, проверка хешей/SBOM/отчётов, `docker load`, изолированный HTTPS-стек без build/pull и полный E2E.
- [release.md](../release.md) — сборка, восстановление, проверка и запуск без внешней сети. Обновлены README, INSTALLATION, техническая инструкция, карта документов, чек-лист аудита и описание ИБ.
- [test_release.py](../../docker/api/tests/test_release.py) — 8 тестов формата версии, запретов секретов/данных/весов, воспроизводимости, повреждения хешей, symlink, имени checksum и прав TLS-фикстур.

## 2. Идентификаторы выпуска

Финальный `VERSION`: `v2026.12.18.2`.

| Объект | Идентификатор |
| --- | --- |
| Архив выпуска | `dist/act-processor-v2026.12.18.2.tar.gz`, 383866049 байт |
| SHA-256 архива выпуска | `844628c794c8005f5c4a43d9f8341a58b062a94ce6e174cb8252e694d3716183` |
| Tree SHA-256 | `d92cc0caff4152aa4ee305af02fdb40f631f692e5346fc01796555f209142a97` |
| SHA-256 архива исходников | `12be19557c0d3ee23b308b5dc8ed1c5e278bb9a1ef2ebbd1b385ebcfec7e16da` |
| `act-processor-api:v2026.12.18.2` | Image ID / Buildx digest `sha256:c24c74a09a4307195225252f5468a9a899d0b21d4488ae7f56c1c7b740e64989` |
| `act-processor-frontend:v2026.12.18.2` | Image ID / Buildx digest `sha256:e491270880999678fcdb62ace3b5f688b6f529dcd773a674a31d8fb77e510955` |
| `act-processor-nginx:v2026.12.18.2` | Image ID / Buildx digest `sha256:2ba3dcc81dbc868aea1465e1349c626ed3b85170508413b0a17d82258a711a79` |
| `act-processor-postgres:v2026.12.18.2` | Image ID `sha256:8bca9649e52d948114ccc8164b55b7ab26b64e729893e420114bb5c87bf7c7cc`; registry digest `sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42` |
| Syft | `anchore/syft:v1.38.0`, digest `sha256:825cad3a952c87676a6d07e9a3bb05ac9c401d598360070e970aa46d54c1727e` |
| Trivy | `aquasec/trivy:0.69.3`, digest `sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c` |
| Gitleaks | `zricethezav/gitleaks:v8.30.1`, digest `sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f` |

`manifest.json` содержит полный commit SHA, признак dirty-дерева, tree/source SHA-256, платформу, ссылки, архивы и их SHA-256, Image ID/digest, зависимости и версии инструментов. Все четыре SBOM CycloneDX и пять JSON-отчётов разобраны успешно.

## 3. Закрывающие прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python scripts/build_release.py --version v2026.12.18.2` | 0 | Собраны четыре AMD64-образа, исходники, манифест, 4 SBOM, Trivy/Gitleaks и внешний tar.gz. |
| `timeout --signal=SIGTERM --kill-after=5s 2s .venv/bin/python scripts/build_release.py --version v2026.12.18.2` | 124 (ожидаемый) | После перемещения готового bundle смоделирован обрыв повторной упаковки. |
| Повтор той же команды `build_release.py` | 0 | Все четыре образа, Gitleaks, 4 SBOM и 4 Trivy-отчёта переиспользованы; bundle восстановлен. Идентификаторы образов не изменились. |
| Повтор `build_release.py --version v2026.12.18.2` после последующего изменения документации | 1 (ожидаемый) | Изменённое дерево с прежним `VERSION` отклонено до сборки. |
| `.venv/bin/python scripts/verify_release.py dist/act-processor-v2026.12.18.2.tar.gz` | 0 | Чистая распаковка, 19 SHA256SUMS, allowlist, SBOM/отчёты, четыре `docker load`, Image ID/digest/AMD64 и полный E2E успешны; `OFFLINE RELEASE VERIFIED`. |
| `docker compose ... -f docker-compose.release.yml up -d --no-build --pull never --wait` внутри верификатора | 0 | Новый изолированный проект; db/api/frontend/nginx healthy, HTTPS-имитатор работает. |
| E2E внутри верификатора | 0 | **109 checks**, 52 вызова имитатора, 10 webhook-событий; сохранены 6 заданий, 11 страниц, 9 ревизий и 11 файлов. Проверены v1/v2, авторизация, ошибки, очередь, замены, HMAC/retry, отказ шлюза/БД, перезапуск и retention. |
| `.venv/bin/python -m pytest docker/api/tests/ -q` | 0 | **415 passed, 12 skipped**; пропущены только прежние PostgreSQL-тесты без host-DSN, реальная PostgreSQL проверена сквозным E2E. Схема БД карточкой не менялась. |
| `.venv/bin/python -m pytest docker/api/tests/test_release.py docker/api/tests/test_plan_process.py -q` | 0 | **21 passed**. |
| `docker run --rm --user <uid:gid> --volume <frontend>:/app --workdir /app node:22-bookworm-slim npm run build` | 0 | Node.js 22.24.0, Vite 5.4.21, 64 modules; production build успешен. |
| `docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.release.yml config --quiet` с синтетической средой | 0 | Release-конфигурация валидна. Структурный разбор подтвердил четыре ожидаемых образа и `pull_policy=never`. |
| `.venv/bin/python -m py_compile scripts/release_lib.py scripts/build_release.py scripts/verify_release.py` | 0 | Синтаксис корректен. |
| `git diff --check` | 0 | Ошибок нет; Git сообщает о предшествующем CRLF в `router_acts.py`. |
| `sha256sum -c act-processor-v2026.12.18.2.tar.gz.sha256` | 0 | Внешний SHA-256 финального архива совпал после очистки. |

## 4. Сканирование

| Проверка | Результат |
| --- | --- |
| Gitleaks исходников | 0 находок. |
| Trivy frontend | 0 HIGH / 0 CRITICAL. |
| Trivy nginx | 0 HIGH / 0 CRITICAL. |
| Trivy api | 62 HIGH / 0 CRITICAL; 11 HIGH имеют исправление, 51 HIGH — без исправления. |
| Trivy postgres | 170 HIGH / 2 CRITICAL; 101 HIGH и 1 CRITICAL имеют исправление, 69 HIGH и 1 CRITICAL — без исправления. |

Полные отчёты и SBOM находятся внутри выпуска и хешируются. Агрегаты занесены в [security_overview.md](../security_overview.md); карточка не задавала gate «0 HIGH/CRITICAL».

## 5. Промежуточные сбои и очистка

- Предварительный `v2026.12.18.1` прошёл сборку и восстановление после прерванного повтора, но первый Compose-запуск остановился из-за выхода HTTPS-имитатора. Отдельное воспроизведение подтвердило `PermissionError`: OpenSSL создал synthetic key с режимом 600, а контейнер работает от непривилегированного пользователя. Верификатор исправлен, добавлены чтение прав и диагностические логи; после исправления предварительный E2E дал 108 checks, а финальный `v2026.12.18.2` — 109 checks.
- Локальный `npm run build` сначала не стартовал без `node_modules`; после `npm ci` системный Node.js 12 ожидаемо не поддержал Vite. Закрывающая frontend-сборка выполнена в закреплённом Node.js 22. Эти предварительные ошибки не засчитаны как успех.
- Все одноразовые контейнеры, сети и тома `act-release-*` удалены. Предварительные/release-recovery файлы и теги `v2026.12.18.1` удалены; сохранён только финальный выпуск и его загруженные образы `v2026.12.18.2`. Временная Trivy cache volume удалена. Рабочие проекты и пользовательские данные не затрагивались.
- Evidence не содержит секретов, закрытых ключей, содержимого сертификатов, фотографий, распознанных полей, эталонов заявок или пользовательских данных.
