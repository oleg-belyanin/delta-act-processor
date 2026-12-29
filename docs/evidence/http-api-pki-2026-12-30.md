# 4.020 · HTTP API вместе с HTTPS и локальная проверка этапов 0.4–0.5

30.12.2026, Codex. Исходная main `5172b6a3f3b59047702df1b57fa8a9d2a37bca46`, публичная main `3eef47b93aba5f0d357398024fca33aab1888905`. На старте дерево чистое, проверены текущие изменения до коммита. Объём оценён менее чем в 250 тысяч токенов. Проверка 4.020 с 02:13:28 до 02:28:32 МСК, активное время 15 мин. Ubuntu 22.04.5 x86_64, Python 3.12.7, Bash 5.1.16, Docker 29.6.1, Compose 5.3.1.

## Что проверено

[Новая конфигурация nginx](../../docker/nginx/http-api.conf) и [базовый Compose](../../docker-compose.yml) проверены вместе с изменённым описанием адреса [OpenAPI](../../docker/api/openapi_v2.py). Временные linux/amd64-образы собраны без сети добавлением только изменённых файлов к локальным образам [выпуска 4.011](github-release-2026-12-29.md). Для совместимости с исходными образами отдельно проверено [дополнение](../../docker-compose.http.yml) из блока шага 3 [инструкции](../admin-first-start.md). Тег, архив и образы выпуска не заменялись.

| Проверка | Exit | Результат |
| --- | --- | --- |
| `docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.dev.yml config -q` и аналогично с `docker-compose.prod.yml` | 0 | Синтетическая конфигурация. Для prod с дополнительным `-f docker-compose.release.yml config --format json` проверены привязки loopback и IP стенда. Порты опубликованы только у nginx, авторизация включена, адрес шлюза остался HTTPS |
| `.venv/bin/python -u scripts/check_http_api.py` | 1, затем 0 | В первом прогоне для v1 отправлялась пустая форма. Исправлена тестовая отправка обязательных полей. [Повтор](../../scripts/check_http_api.py) подтвердил nginx -t, 106 проверок HTTPS с изолированным PostgreSQL, фронтендом и HTTPS-имитатором, включая перезапуск, webhook и авторизацию. HTTP проверен отдельно |
| HTTP на текущем коде и образах 4.011 | 0 | 200 на health, HTML, JS, JSON. Отказ 401 без Bearer и при неверном ключе. Вход операторов, UI и лишние пути дают 404. Успешные синтетические POST v1, POST v2 с wait=false и опрос до COMPLETED для двух страниц через HTTPS-имитатор |
| Переход на сертификат и откат в том же прогоне | 0 | На 4.011 HTTP работал до установки доверенной пары и после замены временного сертификата тестовым. Удаление дополнения и пересоздание nginx закрыли порт HTTP API, сохранив HTTPS и 308. Временные проекты, тома и тестовые образы очищены |
| `.venv/bin/python -m pytest docker/api/tests/ -q --tb=short -rs` в песочнице | 2 | Предварительный прогон остановлен на ожидании после 64 тестов. Выполнен полный повтор с БД вне песочницы |
| `.venv/bin/python -m pytest docker/api/tests/ -q --tb=no --disable-warnings` с ACT_TEST_DATABASE_URL и ACT_TEST_POSTGRES_CONTAINER | 0 | 504 passed с отдельным PostgreSQL на loopback. После добавления сценариев шага 4.А повтор дал 509 passed без пропусков, 15 предупреждений |
| `git diff --check` и проверка относительных ссылок изменённых документов | 0 | Ошибок нет |

SHA-256 конфигурации HTTP `30d00631d1dd93d962e8f135d4ff668f577a52763cedefba81624ae3cf845936`, дополнения Compose `d00c2316cb9117ff8492c74e4db1d565942443aa803b2766bd528a9d2460fd96`.

## Граница подтверждения

[Тесты инструкции](../../docker/api/tests/test_admin_pki.py) проверяют фильтрацию вывода Git Bash, отсутствие инструментов, ошибки SSH, возврат кода проверки сертификата, два независимых источника доверия и идентичность встроенной конфигурации. Хранилища и Active Directory проверялись на имитаторах. Основания для диагностики — [провайдер сертификатов Windows](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/about/about_certificate_provider?view=powershell-5.1), [certutil](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/certutil), [ssl](https://docs.python.org/3/library/ssl.html) и [ошибки проверки цепочки OpenSSL](https://docs.openssl.org/3.0/man3/X509_STORE_CTX_get_error/).

Это проверка реализации 4.020 и предварительная проверка команд 4.015. Реальная Windows VDI, получение сертификата 4.019, сеть, права, совместимость Docker на целевой ВМ, маршрут LiteLLM и приёмка 4.012–4.013 остаются отдельными проверками. Стендовые результаты не включены.
