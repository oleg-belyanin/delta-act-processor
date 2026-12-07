# Conventions

- Комментарии, docstrings, сообщения об ошибках, UI-тексты, docs — на русском
- Python: type hints в стиле 3.10+ (`X | None`, `list[str]`), модульные константы UPPER_CASE из `os.getenv(...)` с дефолтами; приватные хелперы с `_`-префиксом; логгеры `logging.getLogger("act_processor.<area>")`
- JSON для хранения/датасета: `json.dumps(..., ensure_ascii=False)`
- Роутеры — `router = APIRouter()` на модуль; бизнес-логика в `services/`, SQL только в `database.py` (сырые запросы asyncpg)
- Схема БД меняется только добавлением идемпотентной записи в `MIGRATIONS` (плюс `init.sql` для новых установок)
- Безопасность уже учтена и не должна регрессировать: проверка API-ключа (точный `Bearer`), валидация `request_id` regex против path traversal, лимит пикселей PIL, явный CORS-список
- Frontend: функциональные компоненты + хуки, Tailwind-классы, весь fetch через `src/api/client.js`
