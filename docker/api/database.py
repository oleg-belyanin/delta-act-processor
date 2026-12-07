import json
import logging
import os
import asyncio
import time

import asyncpg

logger = logging.getLogger("act_processor.db")
# Без захардкоженного пароля: если DATABASE_URL не задан — БД просто недоступна
DATABASE_URL = os.getenv("DATABASE_URL", "")
_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()
_db_down_until = 0.0  # fail fast, чтобы не дудосить упавшую БД
_schema_checked = False

MIGRATIONS = [
    (
        "0001_add_stroybat_data",
        "ALTER TABLE acts ADD COLUMN IF NOT EXISTS stroybat_data JSONB",
    ),
    (
        "0002_add_processing_ms",
        "ALTER TABLE acts ADD COLUMN IF NOT EXISTS processing_ms INTEGER",
    ),
    (
        "0003_audit_log",
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id          BIGSERIAL PRIMARY KEY,
            ts          TIMESTAMP NOT NULL DEFAULT NOW(),
            username    VARCHAR(100),
            role        VARCHAR(50),
            ip          VARCHAR(64),
            method      VARCHAR(10) NOT NULL,
            action      VARCHAR(200) NOT NULL,
            object_id   VARCHAR(200),
            status_code INTEGER,
            success     BOOLEAN,
            details     JSONB
        );
        CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
        CREATE INDEX IF NOT EXISTS idx_audit_username ON audit_log(username);
        """,
    ),
    (
        "0004_acts_anonymized_at",
        "ALTER TABLE acts ADD COLUMN IF NOT EXISTS anonymized_at TIMESTAMP",
    ),
]


def _json(val):
    return json.dumps(val, ensure_ascii=False) if val is not None else None


def _decode_json(val):
    if val is None or isinstance(val, (dict, list)):
        return val
    if isinstance(val, str):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val
    return val


JSON_FIELDS = {
    "recognized_data",
    "stroybat_data",
    "validation_result",
    "operator_corrections",
    "rejection_reasons",
}


def decode_record(row: dict) -> dict:
    data = dict(row)
    for key in JSON_FIELDS:
        if key in data:
            data[key] = _decode_json(data[key])
    return data


async def get_pool() -> asyncpg.Pool | None:
    global _pool, _db_down_until, _schema_checked
    if _pool is not None:
        return _pool
    if not DATABASE_URL:
        logger.error("DATABASE_URL is not set")
        return None
    if time.monotonic() < _db_down_until:
        return None  # БД недавно падала — не дудосим
    async with _pool_lock:
        if _pool is not None:
            return _pool
        for attempt in range(10):
            try:
                pool = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=1, max_size=10)
                if not _schema_checked:
                    try:
                        await _run_migrations(pool)
                    except Exception:
                        await pool.close()
                        raise
                    _schema_checked = True
                _pool = pool
                _db_down_until = 0.0
                return _pool
            except Exception as e:
                logger.warning("DB connect attempt %d/10 failed: %s", attempt + 1, e)
                if attempt < 9:
                    await asyncio.sleep(2)
        _db_down_until = time.monotonic() + 30.0
        return None


async def _run_migrations(pool: asyncpg.Pool) -> None:
    """Лёгкий мигратор для изменений схемы между версиями."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    id VARCHAR(100) PRIMARY KEY,
                    applied_at TIMESTAMP DEFAULT NOW()
                )
                """
            )
            for migration_id, sql in MIGRATIONS:
                exists = await conn.fetchval(
                    "SELECT 1 FROM schema_migrations WHERE id = $1",
                    migration_id,
                )
                if exists:
                    continue
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_migrations (id) VALUES ($1)", migration_id)
                logger.info("DB migration applied: %s", migration_id)


async def save_act(data: dict) -> None:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO acts (request_id, image_path, act_type, act_number,
                              status, recognized_data, stroybat_data,
                              validation_result, operator_corrections,
                              rejection_reasons, error_code, error_detail,
                              confidence_score, engineer_id, processing_ms, processed_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, NOW())
            ON CONFLICT (request_id) DO UPDATE SET
                status              = EXCLUDED.status,
                image_path          = EXCLUDED.image_path,
                act_type            = EXCLUDED.act_type,
                act_number          = EXCLUDED.act_number,
                engineer_id         = EXCLUDED.engineer_id,
                recognized_data    = EXCLUDED.recognized_data,
                stroybat_data      = EXCLUDED.stroybat_data,
                validation_result  = EXCLUDED.validation_result,
                rejection_reasons  = EXCLUDED.rejection_reasons,
                error_code         = EXCLUDED.error_code,
                error_detail       = EXCLUDED.error_detail,
                confidence_score   = EXCLUDED.confidence_score,
                processing_ms      = EXCLUDED.processing_ms,
                processed_at       = NOW()
            """,
            data.get("request_id"),
            data.get("image_path"),
            data.get("act_type"),
            data.get("act_number"),
            data.get("status", "PENDING_REVIEW"),
            _json(data.get("recognized_data")),
            _json(data.get("stroybat_data")),
            _json(data.get("validation_result")),
            _json(data.get("operator_corrections")),
            _json(data.get("rejection_reasons")),
            data.get("error_code"),
            data.get("error_detail"),
            data.get("confidence"),
            data.get("engineer_id"),
            data.get("processing_ms"),
        )


async def get_acts(page: int = 1, limit: int = 20, status: str | None = None, created_from: str | None = None, created_to: str | None = None, search: str | None = None, act_type: str | None = None) -> dict:
    pool = await get_pool()
    if pool is None:
        return {"total": 0, "page": page, "limit": limit, "items": []}

    offset = (page - 1) * limit

    try:
        async with pool.acquire() as conn:
            where = ""
            conditions: list[str] = []
            params: list = []
            if status:
                conditions.append(f"status = ${len(params) + 1}")
                params.append(status)
            if act_type:
                conditions.append(f"act_type = ${len(params) + 1}")
                params.append(act_type)
            if created_from:
                conditions.append(f"created_at::date >= ${len(params) + 1}")
                params.append(created_from)
            if created_to:
                conditions.append(f"created_at::date <= ${len(params) + 1}")
                params.append(created_to)
            if search:
                like = f"%{search.strip()}%"
                base = len(params)
                conditions.append(
                    f"(request_id ILIKE ${base + 1} OR act_number ILIKE ${base + 2} "
                    f"OR engineer_id ILIKE ${base + 3} OR act_type ILIKE ${base + 4} "
                    f"OR recognized_data->>'client' ILIKE ${base + 5} "
                    f"OR recognized_data->>'act_number' ILIKE ${base + 6} "
                    f"OR recognized_data->>'address' ILIKE ${base + 7})"
                )
                params.extend([like] * 7)
            if conditions:
                where = "WHERE " + " AND ".join(conditions)

            total_row = await conn.fetchrow(
                f"SELECT COUNT(*) as cnt FROM acts {where}", *params
            )
            total = total_row["cnt"] if total_row else 0

            rows = await conn.fetch(
                f"""
                SELECT id, request_id, act_type, act_number, status,
                       confidence_score, engineer_id, created_at, rejection_reasons
                FROM acts {where}
                ORDER BY created_at DESC
                LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}
                """,
                *params,
                limit,
                offset,
            )

            items = []
            for r in rows:
                items.append({
                    "id": r["id"],
                    "request_id": r["request_id"],
                    "act_type": r["act_type"],
                    "act_number": r["act_number"],
                    "status": r["status"],
                    "confidence_score": r["confidence_score"],
                    "engineer_id": r["engineer_id"],
                    "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                    "rejection_reasons": _decode_json(r["rejection_reasons"]),
                })

            return {"total": total, "page": page, "limit": limit, "items": items}
    except Exception as e:
        logger.error("get_acts failed: %s", e)
        return {"total": 0, "page": page, "limit": limit, "items": []}


async def get_act_by_request_id(request_id: str) -> dict | None:
    """Прежняя обработка запроса с тем же request_id или None; без БД тоже None (повторная проверка не нужна)."""
    pool = await get_pool()
    if pool is None:
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM acts WHERE request_id = $1", request_id)
        return decode_record(row) if row else None


async def get_act_by_id(act_id: int) -> dict | None:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM acts WHERE id = $1", act_id)
        if row is None:
            return None
        return decode_record(row)


async def get_finetuning_samples() -> list[dict]:
    """Подтверждённые оператором акты для обучения: распознанное + правки оператора."""
    pool = await get_pool()
    if pool is None:
        return []
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT f.id, f.act_id, f.image_path, a.recognized_data, f.corrected_data
            FROM finetuning_dataset f JOIN acts a ON a.id = f.act_id
            ORDER BY f.id
            """
        )
    return [
        {
            "id": r["id"],
            "act_id": r["act_id"],
            "image_path": r["image_path"],
            "recognized": _decode_json(r["recognized_data"]) or {},
            "corrections": _decode_json(r["corrected_data"]) or {},
        }
        for r in rows
    ]


async def mark_finetuning_used(sample_ids: list[int]) -> None:
    if not sample_ids:
        return
    pool = await get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute("UPDATE finetuning_dataset SET used_for_training = TRUE WHERE id = ANY($1::int[])", sample_ids)


# ── журнал действий пользователей ────────────────────────────────────

async def insert_audit(entry: dict) -> None:
    pool = await get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO audit_log (username, role, ip, method, action, object_id, status_code, success, details)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            """,
            entry.get("username"), entry.get("role"), entry.get("ip"), entry["method"], entry["action"],
            entry.get("object_id"), entry.get("status_code"), entry.get("success"), _json(entry.get("details")),
        )


async def get_audit(page: int = 1, limit: int = 50, username: str | None = None, action: str | None = None,
                    date_from: str | None = None, date_to: str | None = None) -> dict:
    pool = await get_pool()
    if pool is None:
        return {"total": 0, "page": page, "limit": limit, "items": []}
    conditions, params = [], []

    def add(sql: str, value):
        params.append(value)
        conditions.append(sql.format(n=len(params)))

    if username:
        add("username = ${n}", username)
    if action:
        add("action ILIKE ${n}", f"%{action}%")
    if date_from:
        add("ts >= ${n}::timestamp", date_from)
    if date_to:
        add("ts < (${n}::date + 1)", date_to)
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    async with pool.acquire() as conn:
        total = await conn.fetchval(f"SELECT COUNT(*) FROM audit_log {where}", *params)
        rows = await conn.fetch(
            f"SELECT * FROM audit_log {where} ORDER BY ts DESC, id DESC LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}",
            *params, limit, (page - 1) * limit,
        )
    return {"total": total, "page": page, "limit": limit, "items": [decode_record(r) for r in rows]}


# ── срок хранения ───────────────────────────────────────────────────

async def anonymize_acts_older_than(days: int) -> int:
    """Обезличивает записи старше days дней: убирает распознанные данные, данные заявки и поправки оператора.
    Статус, код ошибки, инженер и даты остаются для статистики. Возвращает число записей."""
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        async with conn.transaction():
            ids = [r["id"] for r in await conn.fetch(
                "SELECT id FROM acts WHERE anonymized_at IS NULL AND created_at < NOW() - make_interval(days => $1)",
                days)]
            if not ids:
                return 0
            await conn.execute("DELETE FROM finetuning_dataset WHERE act_id = ANY($1::int[])", ids)
            await conn.execute(
                """
                UPDATE acts SET recognized_data = NULL, stroybat_data = NULL, validation_result = NULL,
                                operator_corrections = NULL, rejection_reasons = NULL, error_detail = NULL,
                                image_path = '', anonymized_at = NOW()
                WHERE id = ANY($1::int[])
                """,
                ids,
            )
    return len(ids)


async def delete_audit_older_than(days: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        result = await conn.execute("DELETE FROM audit_log WHERE ts < NOW() - make_interval(days => $1)", days)
    return int(result.split()[-1])
