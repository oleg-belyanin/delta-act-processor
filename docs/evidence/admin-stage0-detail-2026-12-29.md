# 4.015 · Локальная проверка этапа 0.1

Промежуточный прогон 29.12.2026 с 21:33:20 по 21:36:40 МСК, Codex. Активное время около 3 минут, оценка до начала работы менее 250 тысяч токенов. Исходная локальная main `edf0ddbad4dfcb67c082c4e87143566688f48265`, публичная main `fb38faf865a9b2d46c833d8d59b91d8040bb523c`, дерево при старте чистое. Ubuntu 22.04.5 x86_64, Bash 5.1.16, Python 3.12.7. Проверялся блок из [инструкции](../admin-first-start.md).

| Проверка | Exit | Результат |
| --- | --- | --- |
| `.venv/bin/python -m pytest docker/api/tests/test_admin_{ssh,stage0,stage0_detail,first_start}.py docker/api/tests/test_plan_process.py -q --tb=short` | 0 | 50 passed. [Тесты этапа 0.1](../../docker/api/tests/test_admin_stage0_detail.py) проверяют единый блок, обе оболочки Bash, фильтрацию вывода, LF и CRLF, неожиданный ответ HTTP 200, таймаут, обрыв SSH, недоступные утилиты, неактивную службу, отказ Docker и отсутствие параметра платформы |
| `DOCKER_CONFIG=/proc docker --host unix:///var/run/docker.sock version --format 'ENGINE={{.Server.Version}} API={{.Server.APIVersion}} CLIENT_API={{.Client.APIVersion}}'` | 0 | Локальный движок 29.6.1, версии API 1.55. Формат версии клиента проверен через docker --version |
| Блок 0.1 через `bash --noprofile --norc -c` с закрытым stdin, функциями отказа для SSH и PowerShell и реальным GET из GitHub | 1, затем 0 | В одном прогоне curl вернул 28. Блок вывел UNKNOWN и дошёл до конечного маркера, проверка ожидаемого успеха GET завершилась с ошибкой. Повтор без правок подтвердил HTTP 200, совпадение полного имени и SHA-256 в файле суммы и конечный маркер при отказе SSH |
| `git diff --check` | 0 | Ошибок нет |

Уточнение проверяет совместимость с [загрузчиком выпуска](../../scripts/verify_release.py) по поддержке [docker load --platform](https://docs.docker.com/reference/cli/docker/image/load/) без загрузки образов. Проверки Windows DNS и обмена с ВМ выполнялись на имитаторах. На Windows VDI и целевой ВМ блок не запускался. Результаты реального обследования остаются внутри контура. Карточка 4.015 остаётся в работе.
