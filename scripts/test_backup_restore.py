#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import e2e_v2_regression as regression
from release_backup import SHARED_DIRECTORIES, verify_backup
from release_lifecycle import compose_command, compose_environment, read_env, read_state
from test_release_lifecycle import secrets_and_settings, smoke, submit
from verify_release import free_port, make_certificates

ROOT = Path(__file__).resolve().parents[1]


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run([str(part) for part in command], check=True, **kwargs)


def manager(action, target, bundle=None, backup=None, keep=None):
    command = [sys.executable, ROOT / "scripts/release_backup.py", action, "--target", target]
    if bundle:
        command.extend(["--bundle", bundle])
    if backup:
        command.extend(["--backup", backup])
    if keep is not None:
        command.extend(["--keep", keep])
    result = subprocess.run([str(part) for part in command], check=True, text=True,
                            stdout=subprocess.PIPE, env=os.environ.copy(), cwd=ROOT)
    print(result.stdout, end="")
    return json.loads(result.stdout.strip().splitlines()[-1])


def directory_digest(root):
    digest = hashlib.sha256()
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())
    return digest.hexdigest()


def shared_digests(target):
    return {
        relative: directory_digest(target / "shared" / relative)
        for relative in SHARED_DIRECTORIES
    }


def stop_installation(target):
    state = read_state(target)
    source = (target / "current").resolve()
    version = state["current_version"]
    command = compose_command(target, source, version, state["project_name"])
    run([*command, "stop"], env=compose_environment(target, version), cwd=source)


def cleanup_installation(target, project, version):
    if not (target / "current").exists():
        return
    current = (target / "current").resolve()
    command = compose_command(target, current, version, project)
    subprocess.run([*command, "down", "-v", "--remove-orphans"],
                   env=compose_environment(target, version), cwd=current, check=False)
    if (target / "shared").exists():
        subprocess.run([
            "docker", "run", "--rm", "--user", "0:0", "--volume", f"{target}/shared:/srv",
            "--entrypoint", "sh", f"act-processor-api:{version}", "-c",
            f"chown -R {os.getuid()}:{os.getgid()} /srv",
        ], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def age_retention_fixtures(client, keep_id, expired_id):
    container = f"{client.prefix}-db"
    regression.sql(container, f"""
        UPDATE acts SET created_at = NOW() - INTERVAL '2 days' WHERE request_id = '{expired_id}';
        UPDATE act_jobs SET created_at = NOW() - INTERVAL '2 days', completed_at = NOW() - INTERVAL '2 days'
        WHERE request_id = '{expired_id}';
        UPDATE act_result_revisions SET created_at = NOW() - INTERVAL '2 days' WHERE request_id = '{expired_id}';
        UPDATE webhook_events SET occurred_at = NOW() - INTERVAL '2 days' WHERE request_id = '{expired_id}';
        INSERT INTO acts (request_id, image_path, recognized_data, created_at)
        VALUES ('REQ-BACKUP-RETENTION-V1', '/app/static/acts/v1-retention-old.jpg',
                '{{"synthetic":true}}'::jsonb, NOW() - INTERVAL '2 days');
        INSERT INTO audit_log (username, method, action, status_code, success, ts)
        VALUES ('synthetic', 'GET', 'backup-retention-test', 200, TRUE, NOW() - INTERVAL '2 days');
        INSERT INTO act_result_revisions (
            request_id, act_id, job_attempt, document_hash, revision_kind, revision_number, result, created_at
        )
        SELECT request_id, act_id, attempt_count, document_hash, 'reverify', 10000, '{{}}'::jsonb,
               NOW() - INTERVAL '2 days'
        FROM act_jobs WHERE request_id = '{keep_id}';
        INSERT INTO webhook_events (
            event_id, request_id, event_type, occurred_at, payload, status, delivered_at
        ) VALUES (
            '00000000-0000-4000-8000-000000000003', '{keep_id}', 'job.completed',
            NOW() - INTERVAL '2 days', '{{}}'::jsonb, 'DELIVERED', NOW() - INTERVAL '2 days'
        );
    """)
    regression.docker("exec", f"{client.prefix}-api", "python", "-c",
                      "import os, time; from pathlib import Path; "
                      "p=Path('/app/static/acts/v1-retention-old.jpg'); p.write_bytes(b'synthetic'); "
                      "os.utime(p, (time.time() - 2 * 86400, time.time() - 2 * 86400))")


def verify_retention(client, keep_id, expired_id):
    cleanup = regression.docker("exec", f"{client.prefix}-api", "python", "-c",
                                "import asyncio; from services.retention_service import run_once; "
                                "print(asyncio.run(run_once()))", capture=True)
    for fragment in ("'photos': 1", "'records': 1", "'v2_records': 1", "'revisions': 1", "'audit': 1"):
        client.check(fragment in cleanup, f"retention counter {fragment}")
    remaining = json.loads(regression.sql(f"{client.prefix}-db", f"""
        SELECT json_build_object(
            'v1_anonymized', (SELECT COUNT(*) FROM acts WHERE request_id='REQ-BACKUP-RETENTION-V1'
                              AND anonymized_at IS NOT NULL AND recognized_data IS NULL),
            'v2_anonymized', (SELECT COUNT(*) FROM acts WHERE request_id='{expired_id}'
                              AND anonymized_at IS NOT NULL AND recognized_data IS NULL),
            'v2_job_purged', (SELECT COUNT(*) FROM act_jobs WHERE request_id='{expired_id}'
                              AND request_data='{{}}'::jsonb AND result IS NULL AND verification IS NULL
                              AND engineer_id IS NULL AND act_number IS NULL AND expires_at <= NOW()),
            'v2_pages_purged', (SELECT COUNT(*) FROM act_pages WHERE request_id='{expired_id}'
                                AND recognized_data IS NULL AND hinted_data IS NULL AND image_path=''),
            'v2_attempts', (SELECT COUNT(*) FROM act_page_attempts a JOIN act_pages p ON p.id=a.page_id
                            WHERE p.request_id='{expired_id}'),
            'v2_revisions', (SELECT COUNT(*) FROM act_result_revisions WHERE request_id='{expired_id}'),
            'old_webhooks', (SELECT COUNT(*) FROM webhook_events WHERE occurred_at < NOW() - INTERVAL '1 day'),
            'old_audit', (SELECT COUNT(*) FROM audit_log WHERE action='backup-retention-test'),
            'kept_revisions', (SELECT COUNT(*) FROM act_result_revisions WHERE request_id='{keep_id}')
        )
    """))
    client.check(remaining["v1_anonymized"] == 1, "retention v1 anonymized")
    client.check(remaining["v2_anonymized"] == 1 and remaining["v2_job_purged"] == 1,
                 "retention v2 job and act anonymized")
    client.check(remaining["v2_pages_purged"] == 2 and remaining["v2_attempts"] == 0,
                 "retention v2 page readings and attempts purged")
    client.check(remaining["v2_revisions"] == 0 and remaining["old_webhooks"] == 0,
                 "retention revisions and webhooks removed")
    client.check(remaining["old_audit"] == 0 and remaining["kept_revisions"] >= 1,
                 "retention audit removed without deleting recent revisions")
    exists = regression.docker("exec", f"{client.prefix}-api", "python", "-c",
                               "from pathlib import Path; print(Path('/app/static/acts/v1-retention-old.jpg').exists())",
                               capture=True)
    client.check(exists == "False", "retention photo removed")
    client.get_status(expired_id, expected=410)
    before = client.state()["model_calls"]
    client.error(client.post(expired_id), 410, "RESULT_EXPIRED")
    client.check(client.state()["model_calls"] == before, "purged result cannot be recreated by retry")


def main():
    parser = argparse.ArgumentParser(description="E2E ежедневного backup, восстановления и retention")
    parser.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args()
    version = "v" + args.bundle.name.split("-v", 1)[1].removesuffix(".tar.gz")
    with tempfile.TemporaryDirectory(prefix="backup-restore-e2e-", dir=ROOT / "dist") as temporary:
        work = Path(temporary)
        source_target = work / "source"
        restored_target = work / "restored"
        source_target.mkdir()
        make_certificates(work)
        source_project = f"act-backup-source-{os.getpid()}"
        restored_project = f"act-backup-restored-{os.getpid()}"
        http_port = free_port()
        https_port = free_port()
        gateway_port = free_port()
        os.environ["LLM_GATEWAY_API_KEY"] = secrets.token_urlsafe(32)
        os.environ.update({
            "ACT_COMPOSE_PROJECT_NAME": source_project,
            "ACT_E2E_DOCKER_PREFIX": source_project,
            "ACT_E2E_TLS_DIR": str(work / "tls"),
            "ACT_E2E_CA_DIR": str(work / "ca"),
            "ACT_E2E_GATEWAY_PORT": gateway_port,
            "ACT_RELEASE_EXTRA_COMPOSE": str(ROOT / "scripts/e2e_v2_lifecycle_stack.yml"),
            "ACT_RELEASE_TLS_CA": str(work / "ca/ca.crt"),
            "ACT_E2E_CA": str(work / "ca/ca.crt"),
            "ACT_RELEASE_HEALTH_HOST": "localhost",
            "HTTP_PORT": http_port,
            "HTTP_API_BIND_IP": "127.0.0.1",
            "HTTP_API_PORT": free_port(),
            "HTTPS_PORT": https_port,
            "TLS_SERVER_NAME": "localhost",
            "ACT_E2E_API_IMAGE": f"act-processor-api:{version}",
            "ACT_E2E_BASE_URL": f"https://localhost:{https_port}",
            "ACT_E2E_STUB_URL": f"https://localhost:{gateway_port}",
            "ACT_E2E_STATIC_DIR": "/app/static/acts",
        })
        source_client = None
        restored_client = None
        try:
            run([sys.executable, ROOT / "scripts/release_lifecycle.py", "install",
                 "--bundle", args.bundle, "--target", source_target], env=os.environ.copy(), cwd=ROOT)
            values = read_env(source_target / "shared/.env")
            os.environ["ACT_E2E_API_KEY"] = values["API_KEY"]
            os.environ["ACT_E2E_ADMIN_PASSWORD"] = values["ADMIN_PASSWORD"]
            os.environ["ACT_E2E_GATEWAY_CONTAINER"] = f"{source_project}-gateway"
            source_client = regression.Regression()
            smoke(source_client, "backup source")
            keep_id = "REQ-BACKUP-RESTORE-KEEP"
            expired_id = "REQ-BACKUP-RETENTION-V2"
            submit(source_client, keep_id)
            for container_path in ("/app/config", "/app/labels", "/app/labels_back", "/app/dataset"):
                regression.docker("exec", f"{source_project}-api", "python", "-c",
                                  "from pathlib import Path; "
                                  f"Path('{container_path}/backup-fixture.txt').write_text('synthetic', encoding='utf-8')")
            original_digests = shared_digests(source_target)
            original_secrets = secrets_and_settings(source_target)
            original_snapshot = source_client.snapshot()

            first = Path(manager("backup", source_target, keep=2)["backup"])
            source_client.check(verify_backup(first)["files_verified"] >= 4, "daily backup verified")
            second = Path(manager("backup", source_target, keep=1)["backup"])
            source_client.check(not first.exists() and second.exists(), "daily rotation keeps latest verified copy")
            source_client.check(verify_backup(second)["version"] == version, "backup manifest version")
            tampered = work / "tampered"
            shutil.copytree(second, tampered)
            (tampered / "shared/config/backup-fixture.txt").write_text("changed", encoding="utf-8")
            rejected = subprocess.run([
                sys.executable, ROOT / "scripts/release_backup.py", "verify", "--backup", tampered,
            ], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            source_client.check(rejected.returncode != 0, "tampered backup rejected")
            run([sys.executable, ROOT / "scripts/release_backup.py", "install-schedule",
                 "--target", source_target, "--unit-dir", work / "units"])
            timer = (work / "units/act-processor-backup.timer").read_text(encoding="utf-8")
            source_client.check("OnCalendar=*-*-* 02:30:00" in timer and "Persistent=true" in timer,
                                "daily persistent systemd timer generated")
            stop_installation(source_target)

            os.environ["ACT_COMPOSE_PROJECT_NAME"] = restored_project
            os.environ["ACT_E2E_DOCKER_PREFIX"] = restored_project
            os.environ["ACT_E2E_GATEWAY_CONTAINER"] = f"{restored_project}-gateway"
            restored = manager("restore", restored_target, bundle=args.bundle, backup=second)
            restored_client = regression.Regression()
            smoke(restored_client, "restored")
            status = restored_client.get_status(keep_id)
            restored_client.check(status["job_status"] == "COMPLETED" and status["verification_status"] == "ACCEPTED",
                                  "restored saved job available")
            restored_client.check(restored_client.snapshot() == original_snapshot, "restored database and file hashes match")
            restored_client.check(shared_digests(restored_target) == original_digests,
                                  "restored photos labels datasets config and certs match")
            restored_client.check(secrets_and_settings(restored_target) == original_secrets,
                                  "restored secrets and settings match")
            calls = restored_client.state()["model_calls"]
            repeated = restored_client.post(keep_id, wait=True)
            restored_client.check(repeated.status_code == 200 and repeated.json()["job_status"] == "COMPLETED",
                                  "restored idempotent retry completed")
            restored_client.check(restored_client.state()["model_calls"] == calls, "restored retry requires no OCR")

            submit(restored_client, expired_id)
            age_retention_fixtures(restored_client, keep_id, expired_id)
            verify_retention(restored_client, keep_id, expired_id)
            print(json.dumps({
                "result": "OK", "checks": restored_client.checks + source_client.checks,
                "version": version, "rto_seconds": restored["rto_seconds"],
                "rpo_seconds": restored["rpo_seconds"], "backup_files_verified": verify_backup(second)["files_verified"],
            }, ensure_ascii=False))
        finally:
            if source_client:
                source_client.client.close()
                source_client.stub_client.close()
            if restored_client:
                restored_client.client.close()
                restored_client.stub_client.close()
            cleanup_installation(restored_target, restored_project, version)
            cleanup_installation(source_target, source_project, version)


if __name__ == "__main__":
    main()
