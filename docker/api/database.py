import json
import logging
import os
import asyncio
import time
import uuid
from datetime import datetime, timezone

import asyncpg

logger = logging.getLogger("act_processor.db")
# Без захардкоженного пароля: если DATABASE_URL не задан — БД просто недоступна
DATABASE_URL = os.getenv("DATABASE_URL", "")
_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()
_db_down_until = 0.0  # fail fast, чтобы не дудосить упавшую БД
_schema_checked = False


class QueueFullError(RuntimeError):
    pass


class JobAttemptLost(RuntimeError):
    pass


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
    (
        "0005_act_api_v2",
        """
        CREATE TABLE IF NOT EXISTS act_jobs (
            request_id          VARCHAR(100) PRIMARY KEY,
            act_id              INTEGER REFERENCES acts(id),
            document_hash       CHAR(64) NOT NULL,
            reference_hash      CHAR(64),
            request_data        JSONB NOT NULL,
            job_status          VARCHAR(20) NOT NULL,
            verification_status VARCHAR(30),
            result              JSONB,
            verification        JSONB,
            error               JSONB,
            retry_count         INTEGER NOT NULL DEFAULT 0,
            created_at          TIMESTAMP NOT NULL DEFAULT NOW(),
            updated_at          TIMESTAMP NOT NULL DEFAULT NOW(),
            started_at          TIMESTAMP,
            completed_at        TIMESTAMP,
            expires_at          TIMESTAMP NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_act_jobs_queue ON act_jobs(job_status, created_at);
        CREATE INDEX IF NOT EXISTS idx_act_jobs_act ON act_jobs(act_id);

        CREATE TABLE IF NOT EXISTS act_pages (
            id                  BIGSERIAL PRIMARY KEY,
            request_id          VARCHAR(100) NOT NULL REFERENCES act_jobs(request_id) ON DELETE CASCADE,
            page_number         INTEGER NOT NULL,
            side                VARCHAR(20) NOT NULL,
            file_key            VARCHAR(100) NOT NULL,
            sha256              CHAR(64) NOT NULL,
            image_path          VARCHAR(500) NOT NULL,
            status              VARCHAR(20) NOT NULL DEFAULT 'UPLOADED',
            recognized_data     JSONB,
            hinted_data         JSONB,
            confidence          DOUBLE PRECISION,
            created_at          TIMESTAMP NOT NULL DEFAULT NOW(),
            UNIQUE(request_id, page_number),
            UNIQUE(request_id, file_key)
        );
        CREATE INDEX IF NOT EXISTS idx_act_pages_request ON act_pages(request_id, page_number);

        CREATE TABLE IF NOT EXISTS act_result_revisions (
            id                  BIGSERIAL PRIMARY KEY,
            request_id          VARCHAR(100) NOT NULL REFERENCES act_jobs(request_id) ON DELETE CASCADE,
            reference_hash      CHAR(64),
            result              JSONB NOT NULL,
            created_at          TIMESTAMP NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS idx_act_result_revisions_request ON act_result_revisions(request_id, id);

        CREATE TABLE IF NOT EXISTS webhook_events (
            id                  BIGSERIAL PRIMARY KEY,
            event_id            VARCHAR(36) NOT NULL UNIQUE,
            request_id          VARCHAR(100) NOT NULL,
            event_type          VARCHAR(50) NOT NULL,
            occurred_at         TIMESTAMP NOT NULL DEFAULT NOW(),
            payload             JSONB NOT NULL,
            status              VARCHAR(20) NOT NULL DEFAULT 'PENDING',
            attempts            INTEGER NOT NULL DEFAULT 0,
            next_attempt_at     TIMESTAMP NOT NULL DEFAULT NOW(),
            delivered_at        TIMESTAMP,
            last_error          TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_webhook_events_queue ON webhook_events(status, next_attempt_at);
        """,
    ),
    (
        "0006_act_api_v2_contract",
        """
        ALTER TABLE acts ADD COLUMN IF NOT EXISTS task_type INTEGER;
        ALTER TABLE acts ADD CONSTRAINT acts_task_type_check CHECK (task_type BETWEEN 1 AND 4) NOT VALID;

        ALTER TABLE act_jobs ADD COLUMN IF NOT EXISTS engineer_id VARCHAR(100);
        ALTER TABLE act_jobs ADD COLUMN IF NOT EXISTS act_number TEXT;
        ALTER TABLE act_jobs ADD COLUMN IF NOT EXISTS task_type INTEGER;
        ALTER TABLE act_jobs ADD COLUMN IF NOT EXISTS act_type VARCHAR(50);
        ALTER TABLE act_jobs ADD COLUMN IF NOT EXISTS replaces_request_id VARCHAR(100);
        ALTER TABLE act_jobs ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;

        UPDATE act_jobs
        SET engineer_id = COALESCE(engineer_id, request_data->>'engineer_id'),
            act_number = COALESCE(act_number, request_data->>'act_number'),
            task_type = COALESCE(task_type,
                CASE WHEN request_data->>'task_type' ~ '^[1-4]$'
                     THEN (request_data->>'task_type')::INTEGER END),
            act_type = COALESCE(act_type, request_data->>'act_type', 'service_order'),
            replaces_request_id = COALESCE(replaces_request_id, request_data->>'replaces_request_id'),
            attempt_count = CASE WHEN job_status = 'QUEUED' THEN retry_count ELSE retry_count + 1 END;
        UPDATE act_jobs j
        SET replaces_request_id = NULL
        WHERE replaces_request_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM act_jobs previous WHERE previous.request_id = j.replaces_request_id);
        ALTER TABLE act_jobs ADD CONSTRAINT act_jobs_task_type_check CHECK (task_type BETWEEN 1 AND 4) NOT VALID;
        ALTER TABLE act_jobs ADD CONSTRAINT act_jobs_replaces_request_fk
            FOREIGN KEY (replaces_request_id) REFERENCES act_jobs(request_id);
        CREATE INDEX IF NOT EXISTS idx_act_jobs_replaces ON act_jobs(replaces_request_id);

        ALTER TABLE act_pages ALTER COLUMN side DROP NOT NULL;
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS source_photo_id VARCHAR(100);
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS replaces_photo_id VARCHAR(100);
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS replaces_page_id BIGINT;
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS document_type TEXT;
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS document_subtype TEXT;
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS detected_side VARCHAR(20);
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS side_source VARCHAR(20);
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS required BOOLEAN;
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE act_pages ADD COLUMN IF NOT EXISTS processed_at TIMESTAMP;

        WITH metadata AS (
            SELECT p.id, item
            FROM act_pages p
            JOIN act_jobs j ON j.request_id = p.request_id
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(j.request_data->'pages') = 'array'
                     THEN j.request_data->'pages' ELSE '[]'::jsonb END
            ) AS item
            WHERE item->>'file_key' = p.file_key
        )
        UPDATE act_pages p
        SET source_photo_id = COALESCE(p.source_photo_id, metadata.item->>'source_photo_id', 'legacy-' || p.id),
            replaces_photo_id = COALESCE(p.replaces_photo_id, metadata.item->>'replaces_photo_id'),
            document_type = COALESCE(p.document_type, metadata.item->>'document_type', 'unknown'),
            document_subtype = COALESCE(p.document_subtype, metadata.item->>'document_subtype', 'unknown'),
            required = COALESCE(p.required,
                CASE WHEN metadata.item ? 'required' AND metadata.item->>'required' IS NOT NULL
                     THEN (metadata.item->>'required')::BOOLEAN END)
        FROM metadata
        WHERE metadata.id = p.id;
        UPDATE act_pages
        SET source_photo_id = COALESCE(source_photo_id, 'legacy-' || id),
            document_type = COALESCE(document_type, 'unknown'),
            document_subtype = COALESCE(document_subtype, 'unknown'),
            detected_side = COALESCE(detected_side, side),
            side_source = COALESCE(side_source, CASE WHEN side IS NULL THEN 'unknown' ELSE 'client' END);
        ALTER TABLE act_pages ALTER COLUMN source_photo_id SET NOT NULL;
        ALTER TABLE act_pages ALTER COLUMN document_type SET NOT NULL;
        ALTER TABLE act_pages ALTER COLUMN document_subtype SET NOT NULL;
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_page_number_check CHECK (page_number > 0) NOT VALID;
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_side_check
            CHECK (side IS NULL OR side IN ('front', 'back', 'continuation')) NOT VALID;
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_detected_side_check
            CHECK (detected_side IS NULL OR detected_side IN ('front', 'back', 'continuation')) NOT VALID;
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_side_source_check
            CHECK (side_source IN ('client', 'heading', 'unknown')) NOT VALID;
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_source_unique UNIQUE(request_id, source_photo_id);
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_content_unique UNIQUE(request_id, sha256);
        ALTER TABLE act_pages ADD CONSTRAINT act_pages_replaces_page_fk
            FOREIGN KEY (replaces_page_id) REFERENCES act_pages(id);

        CREATE TABLE IF NOT EXISTS act_page_attempts (
            id                  BIGSERIAL PRIMARY KEY,
            page_id             BIGINT NOT NULL REFERENCES act_pages(id) ON DELETE CASCADE,
            attempt_number      INTEGER NOT NULL CHECK (attempt_number > 0),
            status              VARCHAR(20) NOT NULL CHECK (status IN ('PROCESSED', 'FAILED')),
            recognized_data     JSONB,
            hinted_data         JSONB,
            confidence          DOUBLE PRECISION,
            error               JSONB,
            started_at          TIMESTAMP NOT NULL DEFAULT NOW(),
            completed_at        TIMESTAMP NOT NULL DEFAULT NOW(),
            UNIQUE(page_id, attempt_number)
        );
        CREATE INDEX IF NOT EXISTS idx_act_page_attempts_page ON act_page_attempts(page_id, attempt_number);

        ALTER TABLE act_result_revisions ADD COLUMN IF NOT EXISTS act_id INTEGER;
        ALTER TABLE act_result_revisions ADD COLUMN IF NOT EXISTS job_attempt INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE act_result_revisions ADD COLUMN IF NOT EXISTS document_hash CHAR(64);
        ALTER TABLE act_result_revisions ADD COLUMN IF NOT EXISTS revision_kind VARCHAR(20) NOT NULL DEFAULT 'automatic';
        ALTER TABLE act_result_revisions ADD COLUMN IF NOT EXISTS revision_number INTEGER;
        WITH numbered AS (
            SELECT id, ROW_NUMBER() OVER (PARTITION BY request_id ORDER BY id) AS number
            FROM act_result_revisions
        )
        UPDATE act_result_revisions revision
        SET revision_number = numbered.number
        FROM numbered
        WHERE numbered.id = revision.id;
        UPDATE act_result_revisions revision
        SET act_id = job.act_id,
            job_attempt = job.attempt_count,
            document_hash = job.document_hash
        FROM act_jobs job
        WHERE job.request_id = revision.request_id;
        ALTER TABLE act_result_revisions ALTER COLUMN revision_number SET NOT NULL;
        ALTER TABLE act_result_revisions ALTER COLUMN document_hash SET NOT NULL;
        ALTER TABLE act_result_revisions ADD CONSTRAINT act_result_revisions_act_fk
            FOREIGN KEY (act_id) REFERENCES acts(id);
        ALTER TABLE act_result_revisions ADD CONSTRAINT act_result_revisions_number_unique
            UNIQUE(request_id, revision_number);
        ALTER TABLE act_result_revisions ADD CONSTRAINT act_result_revisions_kind_check
            CHECK (revision_kind IN ('automatic', 'reverify', 'review')) NOT VALID;
        CREATE INDEX IF NOT EXISTS idx_act_result_revisions_act ON act_result_revisions(act_id);
        """,
    ),
    (
        "0007_act_api_v2_result_ttl_months",
        """
        ALTER TABLE act_jobs ALTER COLUMN expires_at DROP NOT NULL;
        UPDATE act_jobs
        SET expires_at = CASE WHEN completed_at IS NULL THEN NULL
                              ELSE completed_at + INTERVAL '3 months' END;
        """,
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

async def anonymize_v1_acts_older_than(days: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        async with conn.transaction():
            ids = [r["id"] for r in await conn.fetch(
                """
                SELECT id FROM acts a
                WHERE anonymized_at IS NULL AND created_at < NOW() - make_interval(days => $1)
                  AND NOT EXISTS (SELECT 1 FROM act_jobs j WHERE j.act_id = a.id)
                """,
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


async def anonymize_v2_jobs_older_than(days: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                """
                SELECT request_id, act_id FROM act_jobs
                WHERE job_status IN ('COMPLETED', 'FAILED')
                  AND COALESCE(completed_at, created_at) < NOW() - make_interval(days => $1)
                  AND (result IS NOT NULL OR verification IS NOT NULL OR error IS NOT NULL
                       OR request_data <> '{}'::jsonb)
                """,
                days,
            )
            request_ids = [row["request_id"] for row in rows]
            if not request_ids:
                return 0
            act_ids = [row["act_id"] for row in rows if row["act_id"] is not None]
            page_ids = [row["id"] for row in await conn.fetch(
                "SELECT id FROM act_pages WHERE request_id = ANY($1::varchar[])", request_ids
            )]
            if page_ids:
                await conn.execute("DELETE FROM act_page_attempts WHERE page_id = ANY($1::bigint[])", page_ids)
                await conn.execute(
                    """
                    UPDATE act_pages SET recognized_data = NULL, hinted_data = NULL, image_path = ''
                    WHERE id = ANY($1::bigint[])
                    """,
                    page_ids,
                )
            await conn.execute("DELETE FROM act_result_revisions WHERE request_id = ANY($1::varchar[])", request_ids)
            if act_ids:
                await conn.execute("DELETE FROM finetuning_dataset WHERE act_id = ANY($1::int[])", act_ids)
                await conn.execute(
                    """
                    UPDATE acts SET recognized_data = NULL, stroybat_data = NULL, validation_result = NULL,
                                    operator_corrections = NULL, rejection_reasons = NULL, error_detail = NULL,
                                    image_path = '', anonymized_at = NOW()
                    WHERE id = ANY($1::int[])
                    """,
                    act_ids,
                )
            await conn.execute(
                """
                UPDATE act_jobs
                SET request_data = '{}'::jsonb, result = NULL, verification = NULL, error = NULL,
                    engineer_id = NULL, act_number = NULL, expires_at = NOW(), updated_at = NOW()
                WHERE request_id = ANY($1::varchar[])
                """,
                request_ids,
            )
    return len(request_ids)


async def delete_v2_revisions_older_than(days: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM act_result_revisions WHERE created_at < NOW() - make_interval(days => $1)", days
        )
    return int(result.split()[-1])


async def delete_webhook_events_older_than(days: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM webhook_events WHERE occurred_at < NOW() - make_interval(days => $1)", days
        )
    return int(result.split()[-1])


async def delete_audit_older_than(days: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        result = await conn.execute("DELETE FROM audit_log WHERE ts < NOW() - make_interval(days => $1)", days)
    return int(result.split()[-1])


# ── API v2: задания, страницы и доставка событий ─────────────────────


def _decode_v2_job(row) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    for key in ("request_data", "result", "verification", "error"):
        data[key] = _decode_json(data.get(key))
    return data


def _decode_v2_page(row) -> dict:
    data = dict(row)
    for key in ("recognized_data", "hinted_data"):
        data[key] = _decode_json(data.get(key))
    return data


async def create_v2_job(job: dict, pages: list[dict], queue_limit: int | None = None) -> bool:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        async with conn.transaction():
            if queue_limit is not None:
                await conn.execute("SELECT pg_advisory_xact_lock(207202607)")
                if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM act_jobs WHERE request_id = $1)", job["request_id"]):
                    return False
                active = await conn.fetchval(
                    "SELECT COUNT(*) FROM act_jobs WHERE job_status IN ('QUEUED', 'PROCESSING')"
                )
                if active >= queue_limit:
                    raise QueueFullError("V2 queue is full")
            row = await conn.fetchrow(
                """
                INSERT INTO act_jobs (
                    request_id, document_hash, reference_hash, request_data, engineer_id, act_number,
                    task_type, act_type, replaces_request_id, job_status, expires_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'QUEUED', NULL)
                ON CONFLICT (request_id) DO NOTHING
                RETURNING request_id
                """,
                job["request_id"], job["document_hash"], job.get("reference_hash"), _json(job["request_data"]),
                job["request_data"].get("engineer_id"), job["request_data"].get("act_number"),
                job["request_data"].get("task_type"), job["request_data"].get("act_type"),
                job["request_data"].get("replaces_request_id"),
            )
            if row is None:
                return False
            for page in pages:
                await conn.execute(
                    """
                    INSERT INTO act_pages (
                        request_id, page_number, side, file_key, sha256, image_path, source_photo_id,
                        replaces_photo_id, replaces_page_id, document_type, document_subtype,
                        detected_side, side_source, required
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
                    """,
                    job["request_id"], page["number"], page["side"], page["file_key"], page["sha256"],
                    page["image_path"], page["source_photo_id"], page.get("replaces_photo_id"),
                    page.get("replaces_page_id"), page["document_type"], page["document_subtype"],
                    page.get("detected_side", page["side"]),
                    page.get("side_source") or ("client" if page["side"] else "unknown"), page.get("required"),
                )
    return True


async def count_v2_queued() -> int:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        return int(await conn.fetchval("SELECT COUNT(*) FROM act_jobs WHERE job_status IN ('QUEUED', 'PROCESSING')"))


async def get_v2_job(request_id: str) -> dict | None:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        return _decode_v2_job(await conn.fetchrow("SELECT * FROM act_jobs WHERE request_id = $1", request_id))


async def get_v2_pages(request_id: str) -> list[dict]:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM act_pages WHERE request_id = $1 ORDER BY page_number", request_id)
    return [_decode_v2_page(row) for row in rows]


async def claim_v2_job(request_id: str | None = None) -> dict | None:
    pool = await get_pool()
    if pool is None:
        return None
    async with pool.acquire() as conn:
        async with conn.transaction():
            if request_id is not None:
                selected = await conn.fetchrow(
                    "SELECT request_id FROM act_jobs WHERE request_id = $1 AND job_status = 'QUEUED' FOR UPDATE",
                    request_id,
                )
            else:
                selected = await conn.fetchrow(
                    """
                    SELECT request_id FROM act_jobs WHERE job_status = 'QUEUED'
                    ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
                    """
                )
            if selected is None:
                return None
            row = await conn.fetchrow(
                """
                UPDATE act_jobs
                SET job_status = 'PROCESSING', started_at = COALESCE(started_at, NOW()),
                    updated_at = NOW(), error = NULL, attempt_count = attempt_count + 1
                WHERE request_id = $1
                RETURNING *
                """,
                selected["request_id"],
            )
    return _decode_v2_job(row)


async def save_v2_page_reading(request_id: str, page_number: int, recognized: dict, hinted: dict | None,
                               confidence: float, detected_side: str | None = None,
                               side_source: str | None = None, expected_attempt: int | None = None) -> None:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE act_pages
                SET recognized_data = $3, hinted_data = $4, confidence = $5, status = 'PROCESSED',
                    detected_side = COALESCE($6, detected_side), side_source = COALESCE($7, side_source),
                    attempt_count = act_jobs.attempt_count, processed_at = NOW()
                FROM act_jobs
                WHERE act_pages.request_id = $1 AND act_pages.page_number = $2
                  AND act_jobs.request_id = act_pages.request_id
                  AND act_jobs.job_status = 'PROCESSING'
                  AND ($8::int IS NULL OR act_jobs.attempt_count = $8)
                RETURNING act_pages.id, act_jobs.attempt_count
                """,
                request_id, page_number, _json(recognized), _json(hinted), confidence,
                detected_side, side_source, expected_attempt,
            )
            if row is None:
                if expected_attempt is not None:
                    raise JobAttemptLost("V2 job attempt is no longer active")
                raise RuntimeError("V2 page not found")
            await conn.execute(
                "UPDATE act_jobs SET updated_at = NOW() WHERE request_id = $1", request_id
            )
            await conn.execute(
                """
                INSERT INTO act_page_attempts (
                    page_id, attempt_number, status, recognized_data, hinted_data, confidence, completed_at
                )
                VALUES ($1, $2, 'PROCESSED', $3, $4, $5, NOW())
                ON CONFLICT (page_id, attempt_number) DO UPDATE SET
                    status = 'PROCESSED', recognized_data = EXCLUDED.recognized_data,
                    hinted_data = EXCLUDED.hinted_data, confidence = EXCLUDED.confidence,
                    completed_at = NOW()
                """,
                row["id"], row["attempt_count"], _json(recognized), _json(hinted), confidence,
            )


async def update_v2_reference(request_id: str, stroybat_data: dict | None, reference_hash: str | None) -> None:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE act_jobs
            SET reference_hash = $2,
                request_data = jsonb_set(request_data, '{stroybat_data}', $3, true),
                updated_at = NOW()
            WHERE request_id = $1
            """,
            request_id, reference_hash, _json(stroybat_data) or "null",
        )


async def requeue_v2_job(request_id: str, queue_limit: int | None = None) -> bool:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        async with conn.transaction():
            status = await conn.fetchval("SELECT job_status FROM act_jobs WHERE request_id = $1 FOR UPDATE", request_id)
            if status != "FAILED":
                return False
            if queue_limit is not None:
                await conn.execute("SELECT pg_advisory_xact_lock(207202607)")
                active = await conn.fetchval(
                    "SELECT COUNT(*) FROM act_jobs WHERE job_status IN ('QUEUED', 'PROCESSING')"
                )
                if active >= queue_limit:
                    raise QueueFullError("V2 queue is full")
            row = await conn.fetchrow(
                """
                UPDATE act_jobs
                SET job_status = 'QUEUED', error = NULL, completed_at = NULL, expires_at = NULL,
                    retry_count = retry_count + 1, updated_at = NOW()
                WHERE request_id = $1 AND job_status = 'FAILED'
                RETURNING request_id
                """,
                request_id,
            )
            return row is not None


async def release_v2_job(request_id: str, expected_attempt: int) -> bool:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE act_jobs
            SET job_status = 'QUEUED', error = NULL, completed_at = NULL, expires_at = NULL,
                retry_count = retry_count + 1, updated_at = NOW()
            WHERE request_id = $1 AND job_status = 'PROCESSING' AND attempt_count = $2
            RETURNING request_id
            """,
            request_id, expected_attempt,
        )
        return row is not None


async def _insert_webhook_event(conn, request_id: str, event_type: str, result: dict | None) -> None:
    event_id = str(uuid.uuid4())
    verification_status = (result or {}).get("verification_status")
    payload = {
        "event_id": event_id,
        "event_type": event_type,
        "request_id": request_id,
        "status_url": f"/v2/process-act/{request_id}",
        "job_status": "FAILED" if event_type == "job.failed" else "COMPLETED",
        "verification_status": verification_status,
    }
    await conn.execute(
        """
        INSERT INTO webhook_events (event_id, request_id, event_type, payload)
        VALUES ($1, $2, $3, $4)
        """,
        event_id, request_id, event_type, _json(payload),
    )


async def complete_v2_job(request_id: str, result: dict, verification: dict | None,
                          revision_kind: str = "automatic", result_ttl_months: int = 3,
                          expected_attempt: int | None = None) -> bool:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        async with conn.transaction():
            job = await conn.fetchrow("SELECT * FROM act_jobs WHERE request_id = $1 FOR UPDATE", request_id)
            if job is None:
                raise RuntimeError("V2 job not found")
            if revision_kind == "automatic" and (
                    job["job_status"] != "PROCESSING"
                    or expected_attempt is not None and job["attempt_count"] != expected_attempt
            ):
                return False
            request_data = _decode_json(job["request_data"])
            front = await conn.fetchrow(
                "SELECT image_path FROM act_pages WHERE request_id = $1 ORDER BY page_number LIMIT 1", request_id
            )
            recognized = result.get("recognized_data")
            await conn.execute(
                """
                INSERT INTO acts (request_id, image_path, act_type, act_number, status, recognized_data,
                                  stroybat_data, validation_result, rejection_reasons, confidence_score,
                                  engineer_id, task_type, processed_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, NOW())
                ON CONFLICT (request_id) DO UPDATE SET
                    image_path = EXCLUDED.image_path,
                    act_type = EXCLUDED.act_type,
                    act_number = EXCLUDED.act_number,
                    status = EXCLUDED.status,
                    recognized_data = EXCLUDED.recognized_data,
                    stroybat_data = EXCLUDED.stroybat_data,
                    validation_result = EXCLUDED.validation_result,
                    rejection_reasons = EXCLUDED.rejection_reasons,
                    confidence_score = EXCLUDED.confidence_score,
                    engineer_id = EXCLUDED.engineer_id,
                    task_type = EXCLUDED.task_type,
                    processed_at = NOW()
                """,
                request_id, front["image_path"], request_data.get("act_type"), request_data.get("act_number"),
                result["verification_status"], _json(recognized), _json(request_data.get("stroybat_data")),
                _json({**result, "verification": verification}), _json(result.get("rejection_reasons") or []),
                result.get("confidence"), request_data.get("engineer_id"), request_data.get("task_type"),
            )
            act_id = await conn.fetchval("SELECT id FROM acts WHERE request_id = $1", request_id)
            await conn.execute(
                """
                UPDATE act_jobs
                SET act_id = $2, job_status = 'COMPLETED', verification_status = $3,
                    result = $4, verification = $5, error = NULL, completed_at = NOW(),
                    expires_at = NOW() + make_interval(months => $6::int), updated_at = NOW()
                WHERE request_id = $1
                """,
                request_id, act_id, result["verification_status"], _json(result), _json(verification),
                result_ttl_months,
            )
            await conn.execute(
                """
                INSERT INTO act_result_revisions (
                    request_id, reference_hash, result, act_id, job_attempt, document_hash,
                    revision_kind, revision_number
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, COALESCE((
                    SELECT MAX(revision_number) + 1 FROM act_result_revisions WHERE request_id = $1::VARCHAR
                ), 1))
                """,
                request_id, job["reference_hash"], _json(result), act_id, job.get("attempt_count", 0),
                job["document_hash"], revision_kind,
            )
            await _insert_webhook_event(conn, request_id, "job.completed", result)
            return True


async def fail_v2_job(request_id: str, error: dict, expected_attempt: int | None = None) -> bool:
    pool = await get_pool()
    if pool is None:
        raise RuntimeError("DB unavailable")
    async with pool.acquire() as conn:
        async with conn.transaction():
            attempt = await conn.fetchval(
                """
                UPDATE act_jobs
                SET job_status = 'FAILED', error = $2, completed_at = NOW(), updated_at = NOW()
                WHERE request_id = $1 AND job_status = 'PROCESSING'
                  AND ($3::int IS NULL OR attempt_count = $3)
                RETURNING attempt_count
                """,
                request_id, _json(error), expected_attempt,
            )
            if attempt is None:
                return False
            if error.get("page_number") is not None:
                await conn.execute(
                    """
                    INSERT INTO act_page_attempts (page_id, attempt_number, status, error, completed_at)
                    SELECT id, $2, 'FAILED', $3, NOW() FROM act_pages
                    WHERE request_id = $1 AND page_number = $4
                    ON CONFLICT (page_id, attempt_number) DO NOTHING
                    """,
                    request_id, attempt, _json(error), error["page_number"],
                )
                await conn.execute(
                    """
                    UPDATE act_pages SET attempt_count = GREATEST(attempt_count, $3)
                    WHERE request_id = $1 AND page_number = $2
                    """,
                    request_id, error["page_number"], attempt,
                )
            await _insert_webhook_event(conn, request_id, "job.failed", {"job_status": "FAILED"})
            return True


async def requeue_stale_v2_jobs(stale_seconds: int) -> int:
    pool = await get_pool()
    if pool is None:
        return 0
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE act_jobs
            SET job_status = 'QUEUED', updated_at = NOW(), retry_count = retry_count + 1
            WHERE job_status = 'PROCESSING' AND updated_at < NOW() - make_interval(secs => $1)
            """,
            stale_seconds,
        )
    return int(result.split()[-1])


async def get_pending_webhook_events(limit: int = 20) -> list[dict]:
    pool = await get_pool()
    if pool is None:
        return []
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM webhook_events
            WHERE status = 'PENDING' AND next_attempt_at <= NOW()
            ORDER BY id LIMIT $1
            """,
            limit,
        )
    return [{**dict(row), "payload": _decode_json(row["payload"])} for row in rows]


async def mark_webhook_delivered(event_id: str) -> None:
    pool = await get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE webhook_events SET status = 'DELIVERED', delivered_at = NOW(), last_error = NULL WHERE event_id = $1",
            event_id,
        )


async def disable_pending_webhooks() -> None:
    pool = await get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute("UPDATE webhook_events SET status = 'DISABLED' WHERE status = 'PENDING'")


async def mark_webhook_retry(event_id: str, attempts: int, error: str, max_attempts: int = 8) -> None:
    pool = await get_pool()
    if pool is None:
        return
    delay = min(2 ** max(0, attempts - 1), 300)
    status = "FAILED" if attempts >= max_attempts else "PENDING"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE webhook_events
            SET status = $2, attempts = $3, next_attempt_at = NOW() + make_interval(secs => $4),
                last_error = $5
            WHERE event_id = $1
            """,
            event_id, status, attempts, delay, error[:2000],
        )


async def complete_v2_review(conn, act_id: int, status: str, corrections: dict,
                             result_ttl_months: int | None = None) -> bool | None:
    job = await conn.fetchrow("SELECT * FROM act_jobs WHERE act_id = $1 FOR UPDATE", act_id)
    if job is None:
        return None
    result = _decode_json(job["result"]) or {}
    if result.get("review_status"):
        return False
    if result_ttl_months is None:
        result_ttl_months = int(os.getenv("API_V2_RESULT_TTL_MONTHS", "3"))
    result["recognized_data"] = {**(result.get("recognized_data") or {}), **corrections}
    result["verification_status"] = status
    result["review_status"] = "APPROVED" if status == "ACCEPTED" else "REJECTED"
    result["reviewed_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    result["message"] = "Акт принят оператором" if status == "ACCEPTED" else "Акт отклонён оператором"
    await conn.execute(
        """
        UPDATE act_jobs
        SET verification_status = $2, result = $3, completed_at = NOW(),
            expires_at = NOW() + make_interval(months => $4::int), updated_at = NOW()
        WHERE request_id = $1
        """,
        job["request_id"], status, _json(result), result_ttl_months,
    )
    await conn.execute(
        """
        INSERT INTO act_result_revisions (
            request_id, reference_hash, result, act_id, job_attempt, document_hash,
            revision_kind, revision_number
        )
        VALUES ($1, $2, $3, $4, $5, $6, 'review', COALESCE((
            SELECT MAX(revision_number) + 1 FROM act_result_revisions WHERE request_id = $1::VARCHAR
        ), 1))
        """,
        job["request_id"], job["reference_hash"], _json(result), act_id, job.get("attempt_count", 0),
        job.get("document_hash"),
    )
    await _insert_webhook_event(conn, job["request_id"], "verification.completed", result)
    return True
