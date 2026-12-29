import asyncio
import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("act_processor")

app = FastAPI(title="Act Processor API")

# CORS: явный список источников (wildcard + credentials — невалидная и небезопасная комбинация)
_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or ["https://localhost", "https://127.0.0.1", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from services import audit_service

from router_stroybat import router as stroybat_router
from router_stroybat_v2 import router as stroybat_v2_router
from router_auth import router as auth_router
from router_acts import router as acts_router
from router_analytics import router as analytics_router
from router_finetuning import router as finetuning_router
from router_labeling import router as labeling_router
from router_settings import router as settings_router
from router_users import router as users_router
from router_audit import router as audit_router

app.include_router(stroybat_router)
app.include_router(stroybat_v2_router)
app.include_router(auth_router)
app.include_router(acts_router)
app.include_router(analytics_router)
app.include_router(finetuning_router)
app.include_router(labeling_router)
app.include_router(settings_router)
app.include_router(users_router)
app.include_router(audit_router)

# Фото актов содержат персональные данные — отдаём их только через
# авторизованные роуты (/acts/images/...), публичный static-mount не нужен.
STATIC_DIR = os.getenv("STATIC_DIR", "/app/static/acts")
try:
    os.makedirs(STATIC_DIR, exist_ok=True)
except OSError:
    pass  # понятная ошибка выдаётся при старте (check_writable_dirs)

from database import get_pool


@app.middleware("http")
async def audit_middleware(request, call_next):
    """Журнал действий: что и кем сделано, без тел запросов."""
    response = await call_next(request)
    try:
        path = request.url.path
        if audit_service.should_audit(request.method, path, response.status_code):
            route = request.scope.get("route")
            entry = audit_service.build_entry(
                request.method, path, getattr(route, "path", None), request.scope.get("path_params"),
                dict(request.query_params), response.status_code, getattr(request.state, "user", None),
                request.client.host if request.client else None,
                getattr(request.state, "audit_username", None),
            )
            asyncio.create_task(audit_service.write(entry))
    except Exception as exc:  # журнал не должен ломать ответ
        logger.warning("Audit middleware: %s", exc)
    return response


@app.on_event("startup")
async def check_writable_dirs():
    """Контейнер работает не от root: рабочие каталоги должны принадлежать uid 10001 (scripts/prepare_dirs.sh)."""
    if not os.access(STATIC_DIR, os.W_OK):
        raise RuntimeError(f"Нет прав на запись в {STATIC_DIR}: выполните scripts/prepare_dirs.sh на сервере")
    for name in ("CONFIG_DIR", "LABELS_DIR", "DATASET_DIR", "MODELS_DIR"):
        path = os.getenv(name)
        if path and os.path.isdir(path) and not os.access(path, os.W_OK):
            logger.warning("Каталог %s (%s) недоступен на запись для пользователя api", path, name)


@app.on_event("startup")
async def start_retention_job():
    """Очистка по сроку хранения раз в 6 часов; пока сроки не заданы, ничего не удаляется."""
    from services import retention_service

    async def _loop():
        while True:
            try:
                await retention_service.run_once()
            except Exception as exc:
                logger.warning("Retention job error: %s", exc)
            await asyncio.sleep(6 * 3600)

    asyncio.create_task(_loop())


@app.on_event("startup")
async def start_training_scheduler():
    """Фоновая проверка расписания авто-обучения в прежнем GPU-контуре."""
    import asyncio
    from services import training_service

    if not training_service.training_enabled():
        logger.info("Training scheduler disabled")
        return

    async def _loop():
        while True:
            await asyncio.sleep(60)
            try:
                await training_service.scheduled_check()
                # финализируем обучение и возвращаем vLLM, даже если фронтенд не поллит
                await training_service.manager.finalize_if_done()
            except Exception as exc:
                logger.warning("Training scheduler error: %s", exc)

    task = asyncio.create_task(_loop())
    task.add_done_callback(lambda t: logger.error("Training scheduler died: %s", t.exception()))
    logger.info("Training scheduler started")


_v2_stop = asyncio.Event()
_v2_worker: asyncio.Task | None = None


@app.on_event("startup")
async def start_v2_worker():
    global _v2_worker
    from services import act_v2_service

    _v2_stop.clear()
    _v2_worker = asyncio.create_task(act_v2_service.run_worker(_v2_stop))

    def worker_done(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error("V2 worker died: %s", error)

    _v2_worker.add_done_callback(worker_done)
    logger.info("V2 worker started")


@app.on_event("shutdown")
async def stop_v2_worker():
    if _v2_worker is not None:
        _v2_stop.set()
        await _v2_worker


@app.on_event("startup")
async def ensure_admin_user():
    """Создаём первого администратора, если пользователей ещё нет.

    Логин/пароль берутся из ADMIN_USERNAME / ADMIN_PASSWORD. Если пароль не задан —
    генерируем случайный и один раз пишем его в лог (сменить после входа).
    """
    import asyncio
    import secrets
    from utils.auth import hash_password, verify_password

    try:
        pool = await get_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            has_users = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM users)")
            if not has_users:
                username = os.getenv("ADMIN_USERNAME", "").strip() or "admin"
                password = os.getenv("ADMIN_PASSWORD", "")
                generated = not password
                if generated:
                    password = secrets.token_urlsafe(12)
                elif len(password) < 8:
                    logger.error("ADMIN_PASSWORD короче 8 символов — администратор не создан")
                    return
                password_hash = await asyncio.to_thread(hash_password, password)
                created = await conn.fetchval(
                    "INSERT INTO users (username, password_hash, role) "
                    "SELECT $1, $2, 'admin' WHERE NOT EXISTS (SELECT 1 FROM users) "
                    "RETURNING id",
                    username,
                    password_hash,
                )
                if created and generated:
                    logger.warning(
                        "Создан администратор «%s» со случайным паролем: %s — смените его после входа "
                        "(или задайте ADMIN_PASSWORD в .env до первого запуска)",
                        username,
                        password,
                    )
                elif created:
                    logger.info("Создан администратор «%s» из ADMIN_USERNAME/ADMIN_PASSWORD", username)
                return

            # старые установки: админ мог остаться с паролем admin из прежнего init.sql
            row = await conn.fetchrow("SELECT password_hash FROM users WHERE username = 'admin'")
        if row and await asyncio.to_thread(verify_password, "admin", row["password_hash"]):
            logger.warning("!!! У пользователя admin стандартный пароль «admin» — смените его в кабинете (Пользователи) !!!")
    except Exception as exc:
        logger.warning("Admin bootstrap skipped: %s", exc)


@app.get("/health")
async def health():
    pool = await get_pool()
    db_ok = False
    if pool is not None:
        try:
            async def _ping():
                async with pool.acquire() as conn:
                    await conn.fetchval("SELECT 1")
            await asyncio.wait_for(_ping(), timeout=3)
            db_ok = True
        except Exception:
            db_ok = False
    status = {"status": "OK" if db_ok else "DEGRADED", "db": "connected" if db_ok else "unavailable"}
    logger.debug("Health check: %s", status)
    return status
