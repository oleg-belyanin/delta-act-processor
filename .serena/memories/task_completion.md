# Task completion

- Backend-изменения: `python -m pytest docker/api/tests/ -q` (линтера/форматтера/type-checker в проекте нет)
- Изменение схемы БД: добавлена запись в `MIGRATIONS` (`docker/api/database.py`) и отражено в `docker/db/init.sql`
- Frontend-изменения: `cd frontend && npm run build` должен проходить (тестов нет)
- Изменения API-контракта `/process-act`: обновить `docs/stroybat_api_contract.md`
- Не оставлять временные файлы вне `.serena/claude_tmp/`
