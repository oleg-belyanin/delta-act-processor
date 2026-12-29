# Резервные копии, восстановление и retention — 2026-12-19

- Карточка: 4.003.
- Взято в работу: 2026-12-19T16:32:40+03:00.
- Завершено: 2026-12-19T17:42:43+03:00.
- Время работы: 1h10m.
- Тип: закрывающий для контуров `Локально` и `Docker`; целевой сервер, реальный шлюз и промышленная политика хранения не входят в этот gate.
- Код: `b73403df48518c0e8c81499ea2107969985b4919`, ветка `main`; рабочее дерево содержит изменения 4.003 и предшествующие незакоммиченные результаты карточек этапов 1–4.
- Среда: Ubuntu 22.04.5 LTS, x86_64; Python 3.12.7; Docker 29.6.1; Compose 5.3.1; OpenSSL 3.0.2; PostgreSQL 18.6.
- Данные: только синтетические секреты, CA/TLS, изображения, заявки и записи. Секреты, содержимое актов, распознанные поля и эталоны заявок в evidence не включены.

## 1. Реализация

- [release_backup.py](../../scripts/release_backup.py) — команды `backup`, `verify`, `restore`, `install-schedule`; блокировка параллельного запуска, custom-format `pg_dump`, копирование `.env`/конфигурации/TLS/фото/разметки/датасетов, точный SHA256SUMS, атомарная публикация и ротация `daily-*`.
- Восстановление требует пустой target, повторно проверяет дамп, восстанавливает новую БД через `pg_restore --exit-on-error`, синхронизирует пароль роли без argv и заменяет файлы через одноразовый контейнер с read-only монтированием копии. Завершается строгой HTTPS health-проверкой и возвращает RTO/RPO.
- [retention_service.py](../../docker/api/services/retention_service.py) и [database.py](../../docker/api/database.py) — независимые сроки фото, v1, v2, ревизий, webhook и аудита по исходным датам. Прежний `RETENTION_RECORD_DAYS` сохранён как общий fallback v1/v2.
- Обезличенное задание v2 получает истёкший срок; GET и повторный POST возвращают `410 RESULT_EXPIRED`, модель не вызывается. Активные задания QUEUED/PROCESSING не удаляются.
- [test_backup_restore.py](../../scripts/test_backup_restore.py) и [e2e_v2_lifecycle_stack.yml](../../scripts/e2e_v2_lifecycle_stack.yml) — приёмка на постоянных bind-монтированиях `shared`, двух временных Compose-проектах и HTTPS-имитаторе модели.
- [backup_restore.md](../backup_restore.md) — операторский регламент. Актуализированы архитектура, DR, установка, поставка, техническая инструкция, ИБ и навигация.

## 2. Проверяемый выпуск

| Объект | Идентификатор |
| --- | --- |
| Версия | `v2026.12.19.4` |
| Commit / ветка | `b73403df48518c0e8c81499ea2107969985b4919`, `main`, worktree dirty |
| Tree SHA-256 | `fb3150f0d3872903d3015f9d32e95b0a9b1b47ab2d3d2fc0083f792264aeca30` |
| SHA-256 исходников | `6918925cb5fcc71799b16936a9b83c961131f34629d9f6c3792a1cf8bc7e399e` |
| Архив | `dist/act-processor-v2026.12.19.4.tar.gz`, 383944901 байт |
| SHA-256 архива | `d2aaf81ce21f5f91e86b2c7c6514325975967cd27f25a923629eaf1a3fc7524a` |
| API Image ID / Buildx digest | `sha256:aebceede1006dead1ea34d6cf22340c4d9fc0253eddc2a51891ec2eb5f5e577a` |
| Frontend Image ID / Buildx digest | `sha256:e491270880999678fcdb62ace3b5f688b6f529dcd773a674a31d8fb77e510955` |
| nginx Image ID / Buildx digest | `sha256:2ba3dcc81dbc868aea1465e1349c626ed3b85170508413b0a17d82258a711a79` |
| PostgreSQL Image ID | `sha256:8bca9649e52d948114ccc8164b55b7ab26b64e729893e420114bb5c87bf7c7cc` |
| PostgreSQL registry digest | `sha256:e3d24f6906d0760bf4da0dae872415391ededefad23fd471c47dc53b0ddf3c42` |

Выпуск содержит четыре AMD64-образа, SHA256SUMS, CycloneDX SBOM и отчёты. Gitleaks 8.30.1 — 0 находок. Trivy 0.69.3 зафиксировал 51 HIGH/CRITICAL в API, 0 в frontend/nginx и 174 в PostgreSQL; полные отчёты находятся в выпуске и не заменяют отдельную ИБ-приёмку.

## 3. Закрывающий сценарий

```bash
.venv/bin/python scripts/test_backup_restore.py \
  --bundle dist/act-processor-v2026.12.19.4.tar.gz
```

Exit status: 0. Получено `result=OK`, **36 checks**, **11 проверенных файлов** в последней копии.

| Проверка | Фактический результат |
| --- | --- |
| Ежедневные копии | Два реальных custom-format `pg_dump` прочитаны `pg_restore --list`; состав и SHA-256 всех файлов подтверждены. |
| Ротация | При `--keep 1` прежняя ежедневная копия удалена только после успешной проверки новой. |
| Целостность | Изменённая копия отклонена `verify` с ненулевым exit status. |
| Расписание | Сгенерированы oneshot service и persistent daily timer на 02:30; системный systemd на рабочей машине не изменялся. |
| Пустой стек | Исходный проект остановлен, выпуск загружен без build/pull, новый target восстановлен в отдельном Compose-проекте. |
| Восстановление | БД, страницы, ревизии, файлы, разметка, датасеты, конфигурация, TLS и секреты совпали с исходными хешами/значениями; вход администратора и HTTPS health успешны. |
| Повтор | Сохранённое задание вернуло COMPLETED/ACCEPTED; идемпотентный POST не увеличил счётчик вызовов модели. |
| Retention | Состаренные фото, v1, v2, ревизии, webhook и аудит удалены/обезличены; свежие ревизии сохранены. Повтор очищенного v2 вернул 410 без OCR. |
| RTO | **184.372 с** от начала `restore` до healthy, включая проверку/загрузку образов и два запуска стека. |
| RPO | **200.348 с** между началом выбранного backup и завершением восстановления в этом прогоне. |

После сценария контейнеры, сети и тома обоих одноразовых проектов удалены. Промежуточный выпуск и его теги удалены; финальный выпуск сохранён.

## 4. Дополнительные прогоны

| Команда | Exit status | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/ -q` | 0 | **428 passed, 12 skipped**; пропущены прежние PostgreSQL host-DSN тесты, реальные операции БД закрыты E2E. |
| `.venv/bin/python -m pytest docker/api/tests/test_release_backup.py docker/api/tests/test_audit_retention.py docker/api/tests/test_plan_process.py -q` | 0 | **28 passed**. |
| `.venv/bin/python -m pytest docker/api/tests/test_plan_process.py -q` | 0 | **13 passed**, включая финальный статус, поля времени, ссылки и evidence 4.003. |
| `.venv/bin/python scripts/build_release.py --version v2026.12.19.4` | 0 | Сборка, Gitleaks, SBOM/Trivy, манифест и архив завершены. |
| `sha256sum -c act-processor-v2026.12.19.4.tar.gz.sha256` | 0 | Внешний SHA-256 совпал. |
| `docker compose ... config --quiet` | 0 | production, dev и lifecycle/E2E конфигурации с синтетическими значениями валидны; legacy fallback проверен. |
| `.venv/bin/python scripts/check_no_pii.py --dir scripts` | 0 | 69 значений, 0 найденных строк; release-проверка снапшота также успешна. |
| `git diff --check` | 0 | Ошибок нет; предшествующее CRLF-предупреждение относится к `router_acts.py`. |

Прямой host-запуск `npm run build` использовал системный Node.js 12.22.9 и остановился на неподдерживаемом синтаксисе Vite. Закреплённый release-этап Node.js 22 (`node:22-alpine`) успешно выполнен в Docker; frontend-код карточкой не изменялся.

## 5. Внешние ограничения

Владелец и ИБ должны утвердить конкретные промышленные сроки каждого типа данных, срок резервных копий, внешнее защищённое хранилище и допустимые RTO/RPO. До этого активная очистка по умолчанию выключена, а приведённые RTO/RPO являются только измерениями синтетического Docker-прогона. Целевой сервер и реальная LLM/Стройбат-интеграция проверяются последующими стендовыми карточками.
