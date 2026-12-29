import asyncio
import os
import subprocess
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

import database as db


TEST_DATABASE_URL = os.getenv("ACT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="ACT_TEST_DATABASE_URL is not configured")
INIT_SQL = Path(__file__).parents[2] / "db" / "init.sql"


def _database_url(base_url, database):
    parts = urlsplit(base_url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


@pytest.fixture
def pg_database(monkeypatch):
    name = f"act_v2_{uuid.uuid4().hex}"

    async def create():
        conn = await asyncpg.connect(TEST_DATABASE_URL)
        try:
            await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()
        conn = await asyncpg.connect(_database_url(TEST_DATABASE_URL, name))
        try:
            await conn.execute(INIT_SQL.read_text())
        finally:
            await conn.close()

    asyncio.run(create())
    url = _database_url(TEST_DATABASE_URL, name)
    monkeypatch.setattr(db, "DATABASE_URL", url)
    db._pool = None
    db._schema_checked = False

    def run(coro):
        async def wrapped():
            db._pool_lock = asyncio.Lock()
            try:
                return await coro
            finally:
                if db._pool is not None:
                    await db._pool.close()
                db._pool = None
                db._schema_checked = False

        return asyncio.run(wrapped())

    yield run

    async def drop():
        conn = await asyncpg.connect(TEST_DATABASE_URL)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await conn.close()

    asyncio.run(drop())


def _job(request_id="req-1"):
    return {
        "request_id": request_id,
        "document_hash": "d" * 64,
        "reference_hash": "r" * 64,
        "result_ttl_months": 3,
        "request_data": {
            "engineer_id": "eng-1",
            "act_number": "СЗ83-1",
            "task_type": 2,
            "act_type": "service_order",
            "replaces_request_id": None,
            "stroybat_data": {"schema": "stroybat_reference_v1"},
        },
    }


def _page(number=1, file_key=None, source_photo_id=None, sha256=None, side="front"):
    return {
        "number": number,
        "file_key": file_key or f"page_{number}",
        "source_photo_id": source_photo_id or f"photo-{number}",
        "replaces_photo_id": None,
        "document_type": "act",
        "document_subtype": "form15",
        "side": side,
        "detected_side": side,
        "side_source": "client" if side else "unknown",
        "required": None,
        "sha256": sha256 or f"{number:064d}",
        "image_path": f"/tmp/synthetic-{number}.jpg",
    }


def test_empty_database_gets_target_schema_and_idempotent_migrations(pg_database):
    async def scenario():
        pool = await db.get_pool()
        async with pool.acquire() as conn:
            columns = await conn.fetch(
                """
                SELECT table_name, column_name FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name IN ('acts', 'act_jobs', 'act_pages', 'act_result_revisions')
                """
            )
            actual = {(row["table_name"], row["column_name"]) for row in columns}
            expected = {
                ("acts", "task_type"),
                ("act_jobs", "engineer_id"), ("act_jobs", "act_number"),
                ("act_jobs", "task_type"), ("act_jobs", "replaces_request_id"),
                ("act_jobs", "attempt_count"),
                ("act_pages", "source_photo_id"), ("act_pages", "replaces_photo_id"),
                ("act_pages", "replaces_page_id"), ("act_pages", "document_type"),
                ("act_pages", "document_subtype"), ("act_pages", "detected_side"),
                ("act_pages", "side_source"), ("act_pages", "required"),
                ("act_pages", "attempt_count"),
                ("act_result_revisions", "act_id"),
                ("act_result_revisions", "job_attempt"),
                ("act_result_revisions", "document_hash"),
                ("act_result_revisions", "revision_kind"),
                ("act_result_revisions", "revision_number"),
            }
            assert expected <= actual
            assert await conn.fetchval("SELECT to_regclass('act_page_attempts') IS NOT NULL")
            constraints = {
                row["conname"] for row in await conn.fetch(
                    "SELECT conname FROM pg_constraint WHERE connamespace = 'public'::regnamespace"
                )
            }
            assert {
                "act_pages_source_unique", "act_pages_content_unique",
                "act_result_revisions_number_unique", "act_jobs_replaces_request_fk",
            } <= constraints
            nullable = await conn.fetch(
                """
                SELECT table_name, is_nullable FROM information_schema.columns
                WHERE (table_name = 'act_pages' AND column_name = 'side')
                   OR (table_name = 'act_jobs' AND column_name = 'expires_at')
                """
            )
            assert {(row["table_name"], row["is_nullable"]) for row in nullable} == {
                ("act_pages", "YES"), ("act_jobs", "YES"),
            }
        await db._run_migrations(pool)
        assert await pool.fetchval("SELECT COUNT(*) FROM schema_migrations WHERE id = '0006_act_api_v2_contract'") == 1
        assert await pool.fetchval(
            "SELECT COUNT(*) FROM schema_migrations WHERE id = '0007_act_api_v2_result_ttl_months'"
        ) == 1

    pg_database(scenario())


def test_previous_schema_is_migrated_without_losing_existing_rows(pg_database):
    async def scenario():
        conn = await asyncpg.connect(db.DATABASE_URL)
        try:
            await conn.execute(
                "CREATE TABLE schema_migrations (id VARCHAR(100) PRIMARY KEY, applied_at TIMESTAMP DEFAULT NOW())"
            )
            for migration_id, sql in db.MIGRATIONS[:5]:
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_migrations (id) VALUES ($1)", migration_id)
            request_data = {
                **_job("req-old")["request_data"],
                "pages": [{"file_key": "page_1", "source_photo_id": "photo-old",
                           "document_type": "act", "document_subtype": "form15"}],
            }
            await conn.execute(
                "INSERT INTO acts (request_id, image_path, act_number, engineer_id) VALUES ('req-old', '/tmp/old.jpg', 'СЗ83-1', 'eng-1')"
            )
            await conn.execute(
                """
                INSERT INTO act_jobs (
                    request_id, act_id, document_hash, reference_hash, request_data, job_status, completed_at, expires_at
                ) VALUES ('req-old', 1, $1, $2, $3::jsonb, 'COMPLETED', NOW(), NOW() + INTERVAL '2 days')
                """,
                "d" * 64, "r" * 64, db._json(request_data),
            )
            await conn.execute(
                """
                INSERT INTO act_pages (request_id, page_number, side, file_key, sha256, image_path, status)
                VALUES ('req-old', 1, 'front', 'page_1', $1, '/tmp/old.jpg', 'PROCESSED')
                """,
                "a" * 64,
            )
            await conn.execute(
                "INSERT INTO act_result_revisions (request_id, reference_hash, result) VALUES ('req-old', $1, '{}')",
                "r" * 64,
            )
            await conn.execute("INSERT INTO acts (request_id, image_path) VALUES ('req-legacy', '/tmp/legacy.jpg')")
            await conn.execute(
                """
                INSERT INTO act_jobs (request_id, act_id, document_hash, request_data, job_status, expires_at)
                VALUES ('req-legacy', 2, $1, '{"engineer_id":"legacy"}', 'QUEUED', NOW() + INTERVAL '2 days')
                """,
                "e" * 64,
            )
            await conn.execute(
                """
                INSERT INTO act_pages (request_id, page_number, side, file_key, sha256, image_path)
                VALUES ('req-legacy', 1, 'front', 'legacy-page', $1, '/tmp/legacy.jpg')
                """,
                "b" * 64,
            )
        finally:
            await conn.close()

        pool = await db.get_pool()
        async with pool.acquire() as conn:
            old = await conn.fetchrow("SELECT * FROM act_jobs WHERE request_id = 'req-old'")
            assert old["task_type"] == 2 and old["act_number"] == "СЗ83-1"
            assert old["attempt_count"] == 1
            assert old["expires_at"] is not None
            legacy_job = await conn.fetchrow("SELECT * FROM act_jobs WHERE request_id = 'req-legacy'")
            assert legacy_job["expires_at"] is None
            page = await conn.fetchrow("SELECT * FROM act_pages WHERE request_id = 'req-old'")
            assert page["source_photo_id"] == "photo-old"
            assert page["document_type"] == "act" and page["detected_side"] == "front"
            revision = await conn.fetchrow("SELECT * FROM act_result_revisions WHERE request_id = 'req-old'")
            assert revision["revision_number"] == 1 and revision["document_hash"] == "d" * 64
            assert revision["act_id"] == old["act_id"]
            legacy = await conn.fetchrow("SELECT * FROM act_pages WHERE request_id = 'req-legacy'")
            assert legacy["source_photo_id"] == f"legacy-{legacy['id']}"
            assert legacy["document_type"] == "unknown" and legacy["side_source"] == "client"
            assert await conn.fetchval("SELECT COUNT(*) FROM acts") == 2
            assert await conn.fetchval("SELECT COUNT(*) FROM act_jobs") == 2
            assert await conn.fetchval("SELECT COUNT(*) FROM act_pages") == 2

    pg_database(scenario())


def test_job_creation_is_atomic_and_database_enforces_unique_page_content(pg_database):
    async def scenario():
        await db.get_pool()
        assert await db.create_v2_job(_job(), [_page(1), _page(2, side="back")])
        assert not await db.create_v2_job(_job(), [_page(1), _page(2, side="back")])
        assert await db.get_v2_job("req-1") is not None
        assert len(await db.get_v2_pages("req-1")) == 2

        with pytest.raises(asyncpg.UniqueViolationError):
            await db.create_v2_job(
                _job("req-duplicate-source"),
                [_page(1), _page(2, source_photo_id="photo-1", side="back")],
            )
        with pytest.raises(asyncpg.UniqueViolationError):
            await db.create_v2_job(
                _job("req-duplicate-content"),
                [_page(1), _page(2, sha256="1".zfill(64), side="back")],
            )
        pool = await db.get_pool()
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT COUNT(*) FROM act_jobs WHERE request_id LIKE 'req-duplicate-%'") == 0
            assert await conn.fetchval("SELECT COUNT(*) FROM act_pages WHERE request_id LIKE 'req-duplicate-%'") == 0

    pg_database(scenario())


def test_two_concurrent_workers_claim_each_job_only_once(pg_database):
    async def scenario():
        await db.get_pool()
        for index in range(12):
            await db.create_v2_job(_job(f"req-{index}"), [_page()])

        async def worker():
            claimed = []
            while True:
                job = await db.claim_v2_job()
                if job is None:
                    return claimed
                claimed.append(job["request_id"])
                assert job["attempt_count"] == 1

        first, second = await asyncio.gather(worker(), worker())
        claimed = first + second
        assert len(claimed) == 12 and len(set(claimed)) == 12

        await db.create_v2_job(_job("req-specific"), [_page()])
        same = await asyncio.gather(db.claim_v2_job("req-specific"), db.claim_v2_job("req-specific"))
        assert sum(job is not None for job in same) == 1

    pg_database(scenario())


def test_replacement_preserves_previous_page_and_attempt_history(pg_database):
    async def scenario():
        await db.get_pool()
        await db.create_v2_job(_job(), [_page(1), _page(2, side="back")])
        await db.claim_v2_job("req-1")
        await db.save_v2_page_reading("req-1", 1, {"schema_version": "original-front"}, None, 0.9)
        await db.save_v2_page_reading("req-1", 2, {"schema_version": "original-back"}, None, 0.8)
        previous_pages = await db.get_v2_pages("req-1")
        replacement = _page(1, source_photo_id="photo-new", sha256="f" * 64, side="back")
        replacement.update(replaces_photo_id="photo-2", replaces_page_id=previous_pages[1]["id"])
        replacement_job = _job("req-2")
        replacement_job["request_data"]["replaces_request_id"] = "req-1"
        await db.create_v2_job(replacement_job, [replacement])
        assert (await db.get_v2_job("req-2"))["expires_at"] is None

        await db.claim_v2_job("req-2")
        await db.save_v2_page_reading(
            "req-2", 1, {"schema_version": "replacement-back"}, None, 0.95,
            detected_side="back", side_source="heading",
        )
        pool = await db.get_pool()
        async with pool.acquire() as conn:
            old_attempts = await conn.fetch(
                """
                SELECT attempt_number, recognized_data FROM act_page_attempts
                WHERE page_id = ANY($1::bigint[]) ORDER BY page_id, attempt_number
                """,
                [page["id"] for page in previous_pages],
            )
            assert [row["attempt_number"] for row in old_attempts] == [1, 1]
            assert db._decode_json(old_attempts[0]["recognized_data"]) == {"schema_version": "original-front"}
            assert db._decode_json(old_attempts[1]["recognized_data"]) == {"schema_version": "original-back"}
            new_page = await conn.fetchrow("SELECT * FROM act_pages WHERE request_id = 'req-2'")
            assert new_page["replaces_page_id"] == previous_pages[1]["id"]
            assert new_page["detected_side"] == "back" and new_page["side_source"] == "heading"
            assert await conn.fetchval(
                "SELECT recognized_data->>'schema_version' FROM act_page_attempts WHERE page_id = $1",
                new_page["id"],
            ) == "replacement-back"

    pg_database(scenario())


def test_stale_job_requeue_preserves_pages_and_attempt_history(pg_database):
    async def scenario():
        await db.get_pool()
        await db.create_v2_job(_job(), [_page()])
        claimed = await db.claim_v2_job("req-1")
        assert claimed["attempt_count"] == 1
        await db.save_v2_page_reading("req-1", 1, {"schema_version": "synthetic"}, {"schema_version": "hint"}, 0.9)
        pool = await db.get_pool()
        await pool.execute("UPDATE act_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE request_id = 'req-1'")
        assert await db.requeue_stale_v2_jobs(60) == 1
        job = await db.get_v2_job("req-1")
        assert job["job_status"] == "QUEUED" and job["retry_count"] == 1 and job["attempt_count"] == 1
        pages = await db.get_v2_pages("req-1")
        assert pages[0]["recognized_data"] == {"schema_version": "synthetic"}
        assert pages[0]["attempt_count"] == 1
        assert await pool.fetchval("SELECT COUNT(*) FROM act_page_attempts") == 1

        assert (await db.claim_v2_job("req-1"))["attempt_count"] == 2
        await db.save_v2_page_reading("req-1", 1, {"schema_version": "synthetic-2"}, None, 0.8)
        assert await pool.fetchval("SELECT COUNT(*) FROM act_page_attempts") == 2
        assert (await db.get_v2_pages("req-1"))[0]["recognized_data"] == {"schema_version": "synthetic-2"}

    pg_database(scenario())


def test_revisions_are_sequenced_and_linked_to_act_and_job_attempt(pg_database):
    async def scenario():
        await db.get_pool()
        await db.create_v2_job(_job(), [_page()])
        await db.claim_v2_job("req-1")
        result = {
            "verification_status": "ACCEPTED", "recognized_data": {"synthetic": True},
            "confidence": 0.9, "rejection_reasons": [],
        }
        await db.complete_v2_job("req-1", result, None)
        pool = await db.get_pool()
        assert await pool.fetchval(
            "SELECT expires_at = completed_at + INTERVAL '3 months' FROM act_jobs WHERE request_id = 'req-1'"
        )
        await db.update_v2_reference("req-1", {"schema": "stroybat_reference_v1", "revision": 2}, "s" * 64)
        await db.complete_v2_job("req-1", result, None, revision_kind="reverify")
        async with pool.acquire() as conn:
            async with conn.transaction():
                act_id = await conn.fetchval("SELECT act_id FROM act_jobs WHERE request_id = 'req-1'")
                assert await db.complete_v2_review(conn, act_id, "ACCEPTED", {"synthetic": True})
                assert await db.complete_v2_review(conn, act_id, "REJECTED", {"synthetic": False}) is False
            assert await conn.fetchval(
                "SELECT expires_at = completed_at + INTERVAL '3 months' FROM act_jobs WHERE request_id = 'req-1'"
            )
            revisions = await conn.fetch(
                "SELECT * FROM act_result_revisions WHERE request_id = 'req-1' ORDER BY revision_number"
            )
            assert [row["revision_number"] for row in revisions] == [1, 2, 3]
            assert [row["revision_kind"] for row in revisions] == ["automatic", "reverify", "review"]
            assert {row["act_id"] for row in revisions} == {act_id}
            assert {row["job_attempt"] for row in revisions} == {1}
            assert {row["document_hash"] for row in revisions} == {"d" * 64}
            assert await conn.fetchval("SELECT task_type FROM acts WHERE id = $1", act_id) == 2

    pg_database(scenario())


@pytest.mark.skipif(not os.getenv("ACT_TEST_POSTGRES_CONTAINER"), reason="ACT_TEST_POSTGRES_CONTAINER is not configured")
def test_pre_migration_dump_restores_previous_schema_into_empty_database(pg_database, tmp_path):
    container = os.environ["ACT_TEST_POSTGRES_CONTAINER"]

    async def scenario():
        conn = await asyncpg.connect(db.DATABASE_URL)
        try:
            await conn.execute(
                "CREATE TABLE schema_migrations (id VARCHAR(100) PRIMARY KEY, applied_at TIMESTAMP DEFAULT NOW())"
            )
            for migration_id, sql in db.MIGRATIONS[:5]:
                await conn.execute(sql)
                await conn.execute("INSERT INTO schema_migrations (id) VALUES ($1)", migration_id)
            await conn.execute("INSERT INTO acts (request_id, image_path) VALUES ('req-backup', '/tmp/backup.jpg')")
            await conn.execute(
                """
                INSERT INTO act_jobs (request_id, act_id, document_hash, request_data, job_status, expires_at)
                VALUES ('req-backup', 1, $1, '{"engineer_id":"backup"}', 'COMPLETED', NOW() + INTERVAL '2 days')
                """,
                "d" * 64,
            )
            await conn.execute(
                """
                INSERT INTO act_pages (request_id, page_number, side, file_key, sha256, image_path)
                VALUES ('req-backup', 1, 'front', 'page_1', $1, '/tmp/backup.jpg')
                """,
                "a" * 64,
            )
        finally:
            await conn.close()

        dump = tmp_path / "pre-migration.dump"
        source_name = urlsplit(db.DATABASE_URL).path.lstrip("/")
        remote_dump = f"/tmp/act-v2-{uuid.uuid4().hex}.dump"
        internal_url = f"postgresql://postgres@127.0.0.1:5432/{source_name}"
        await asyncio.to_thread(
            subprocess.run,
            ["docker", "exec", container, "pg_dump", "--dbname", internal_url,
             "--format=custom", "--file", remote_dump],
            check=True, capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run, ["docker", "cp", f"{container}:{remote_dump}", str(dump)],
            check=True, capture_output=True,
        )
        assert dump.stat().st_size > 0
        await db.get_pool()
        pool = await db.get_pool()
        assert await pool.fetchval("SELECT COUNT(*) FROM act_jobs WHERE request_id = 'req-backup'") == 1

        restore_name = f"restore_{uuid.uuid4().hex}"
        restore_url = _database_url(TEST_DATABASE_URL, restore_name)
        admin = await asyncpg.connect(TEST_DATABASE_URL)
        try:
            await admin.execute(f'CREATE DATABASE "{restore_name}"')
        finally:
            await admin.close()
        remote_restore = f"/tmp/act-v2-{uuid.uuid4().hex}.dump"
        try:
            await asyncio.to_thread(
                subprocess.run, ["docker", "cp", str(dump), f"{container}:{remote_restore}"],
                check=True, capture_output=True,
            )
            internal_restore_url = f"postgresql://postgres@127.0.0.1:5432/{restore_name}"
            await asyncio.to_thread(
                subprocess.run,
                ["docker", "exec", container, "pg_restore", "--dbname", internal_restore_url,
                 "--exit-on-error", remote_restore],
                check=True, capture_output=True,
            )
            restored = await asyncpg.connect(restore_url)
            try:
                assert await restored.fetchval("SELECT COUNT(*) FROM acts WHERE request_id = 'req-backup'") == 1
                assert await restored.fetchval("SELECT COUNT(*) FROM act_jobs WHERE request_id = 'req-backup'") == 1
                assert await restored.fetchval("SELECT COUNT(*) FROM act_pages WHERE request_id = 'req-backup'") == 1
                assert await restored.fetchval("SELECT MAX(id) FROM schema_migrations") == "0005_act_api_v2"
                assert not await restored.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'act_jobs' AND column_name = 'attempt_count'
                    )
                    """
                )
            finally:
                await restored.close()
        finally:
            admin = await asyncpg.connect(TEST_DATABASE_URL)
            try:
                await admin.execute(f'DROP DATABASE IF EXISTS "{restore_name}" WITH (FORCE)')
            finally:
                await admin.close()

    pg_database(scenario())



def test_queue_limit_is_atomic_across_concurrent_submissions(pg_database):
    async def scenario():
        await db.get_pool()

        async def create(index):
            return await db.create_v2_job(_job(f"req-{index}"), [_page()], queue_limit=3)

        results = await asyncio.gather(*(create(index) for index in range(16)), return_exceptions=True)
        assert sum(result is True for result in results) == 3
        assert sum(isinstance(result, db.QueueFullError) for result in results) == 13
        assert await db.count_v2_queued() == 3
        assert not await db.create_v2_job(_job("req-0"), [_page()], queue_limit=3)

    pg_database(scenario())


def test_shutdown_release_returns_only_the_same_processing_attempt(pg_database):
    async def scenario():
        await db.get_pool()
        await db.create_v2_job(_job(), [_page()])
        claimed = await db.claim_v2_job("req-1")
        await db.save_v2_page_reading(
            "req-1", 1, {"schema_version": "synthetic"}, None, 0.9,
            expected_attempt=claimed["attempt_count"],
        )
        assert not await db.release_v2_job("req-1", claimed["attempt_count"] + 1)
        assert await db.release_v2_job("req-1", claimed["attempt_count"])
        job = await db.get_v2_job("req-1")
        assert job["job_status"] == "QUEUED" and job["retry_count"] == 1
        assert (await db.get_v2_pages("req-1"))[0]["recognized_data"] == {"schema_version": "synthetic"}
        assert (await db.claim_v2_job("req-1"))["attempt_count"] == 2
        assert not await db.release_v2_job("req-1", claimed["attempt_count"])

    pg_database(scenario())


def test_stale_attempt_cannot_write_complete_or_fail_new_attempt(pg_database):
    async def scenario():
        await db.get_pool()
        await db.create_v2_job(_job(), [_page()])
        first = await db.claim_v2_job("req-1")
        pool = await db.get_pool()
        await pool.execute("UPDATE act_jobs SET updated_at = NOW() - INTERVAL '1 hour' WHERE request_id = 'req-1'")
        assert await db.requeue_stale_v2_jobs(60) == 1
        second = await db.claim_v2_job("req-1")
        assert second["attempt_count"] == first["attempt_count"] + 1

        with pytest.raises(db.JobAttemptLost):
            await db.save_v2_page_reading(
                "req-1", 1, {"schema_version": "stale"}, None, 0.1,
                expected_attempt=first["attempt_count"],
            )
        result = {
            "verification_status": "ACCEPTED", "recognized_data": {"synthetic": True},
            "confidence": 0.9, "rejection_reasons": [],
        }
        assert not await db.complete_v2_job(
            "req-1", result, None, expected_attempt=first["attempt_count"]
        )
        assert not await db.fail_v2_job(
            "req-1", {"code": "MODEL_UNAVAILABLE"}, expected_attempt=first["attempt_count"]
        )
        assert (await db.get_v2_job("req-1"))["job_status"] == "PROCESSING"
        assert await pool.fetchval("SELECT COUNT(*) FROM act_result_revisions") == 0
        assert await pool.fetchval("SELECT COUNT(*) FROM webhook_events") == 0

        assert await db.complete_v2_job(
            "req-1", result, None, expected_attempt=second["attempt_count"]
        )
        assert not await db.complete_v2_job(
            "req-1", result, None, expected_attempt=second["attempt_count"]
        )
        assert await pool.fetchval("SELECT COUNT(*) FROM act_result_revisions") == 1
        assert await pool.fetchval("SELECT COUNT(*) FROM webhook_events") == 1

    pg_database(scenario())



def test_webhook_events_retries_exhaustion_and_result_preservation(pg_database):
    async def scenario():
        await db.get_pool()
        await db.create_v2_job(_job(), [_page()])
        claimed = await db.claim_v2_job("req-1")
        result = {
            "verification_status": "PENDING_REVIEW", "recognized_data": {"synthetic": True},
            "confidence": 0.9, "rejection_reasons": [],
        }
        assert await db.complete_v2_job(
            "req-1", result, None, expected_attempt=claimed["attempt_count"]
        )
        pool = await db.get_pool()
        act_id = await pool.fetchval("SELECT act_id FROM act_jobs WHERE request_id = 'req-1'")
        async with pool.acquire() as conn:
            async with conn.transaction():
                assert await db.complete_v2_review(conn, act_id, "ACCEPTED", {"synthetic": "reviewed"})
                assert await db.complete_v2_review(conn, act_id, "REJECTED", {}) is False

        await db.create_v2_job(_job("req-failed"), [_page()])
        failed_attempt = await db.claim_v2_job("req-failed")
        assert await db.fail_v2_job(
            "req-failed", {"code": "MODEL_UNAVAILABLE", "retryable": True},
            expected_attempt=failed_attempt["attempt_count"],
        )
        events = await pool.fetch("SELECT * FROM webhook_events ORDER BY id")
        assert [row["event_type"] for row in events] == [
            "job.completed", "verification.completed", "job.failed",
        ]
        assert len({row["event_id"] for row in events}) == 3
        expected_keys = {
            "event_id", "event_type", "request_id", "status_url", "job_status", "verification_status",
        }
        for row in events:
            payload = db._decode_json(row["payload"])
            assert set(payload) == expected_keys
            assert payload["event_id"] == row["event_id"]
            assert payload["status_url"] == f"/v2/process-act/{row['request_id']}"
        assert db._decode_json(events[0]["payload"])["verification_status"] == "PENDING_REVIEW"
        assert db._decode_json(events[1]["payload"])["verification_status"] == "ACCEPTED"
        assert db._decode_json(events[2]["payload"])["job_status"] == "FAILED"
        assert db._decode_json(events[2]["payload"])["verification_status"] is None

        await pool.execute(
            "UPDATE webhook_events SET status = 'DISABLED' WHERE event_id <> $1", events[0]["event_id"]
        )
        event_id = events[0]["event_id"]
        for attempt, delay in enumerate((1, 2, 4, 8, 16, 32, 64, 128), 1):
            await pool.execute("UPDATE webhook_events SET next_attempt_at = NOW() WHERE event_id = $1", event_id)
            pending = await db.get_pending_webhook_events()
            assert [row["event_id"] for row in pending] == [event_id]
            await db.mark_webhook_retry(event_id, attempt, f"synthetic-{attempt}")
            row = await pool.fetchrow(
                """
                SELECT status, attempts, EXTRACT(EPOCH FROM (next_attempt_at - NOW())) AS delay
                FROM webhook_events WHERE event_id = $1
                """,
                event_id,
            )
            assert row["attempts"] == attempt and abs(row["delay"] - delay) < 0.5
            assert row["status"] == ("FAILED" if attempt == 8 else "PENDING")

        await pool.execute("UPDATE webhook_events SET next_attempt_at = NOW() WHERE event_id = $1", event_id)
        assert await db.get_pending_webhook_events() == []
        reviewed = await db.get_v2_job("req-1")
        assert reviewed["job_status"] == "COMPLETED" and reviewed["verification_status"] == "ACCEPTED"
        assert reviewed["result"]["review_status"] == "APPROVED"
        assert await pool.fetchval(
            "SELECT COUNT(*) FROM act_result_revisions WHERE request_id = 'req-1'"
        ) == 2
        assert (await db.get_v2_job("req-failed"))["job_status"] == "FAILED"

        await db.mark_webhook_retry(events[2]["event_id"], 19, "synthetic-cap", max_attempts=20)
        capped = await pool.fetchrow(
            """
            SELECT status, EXTRACT(EPOCH FROM (next_attempt_at - NOW())) AS delay
            FROM webhook_events WHERE event_id = $1
            """,
            events[2]["event_id"],
        )
        assert capped["status"] == "PENDING" and abs(capped["delay"] - 300) < 0.5

    pg_database(scenario())
