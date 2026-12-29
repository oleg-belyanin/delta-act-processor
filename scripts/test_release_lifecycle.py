#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import e2e_v2_regression as regression
from release_lib import sha256_file
from release_lifecycle import compose_command, compose_environment, read_env
from verify_release import free_port, make_certificates

ROOT = Path(__file__).resolve().parents[1]
KEYS = (
    "POSTGRES_PASSWORD", "API_KEY", "JWT_SECRET_KEY", "ADMIN_PASSWORD",
    "LLM_GATEWAY_API_KEY", "STROYBAT_WEBHOOK_SECRET",
    "HTTP_PORT", "HTTPS_PORT", "TLS_SERVER_NAME", "CORS_ORIGINS",
)


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run([str(part) for part in command], check=True, **kwargs)


def manager(action, target, bundle=None, version=None):
    command = [sys.executable, ROOT / "scripts/release_lifecycle.py", action, "--target", target]
    if bundle:
        command.extend(["--bundle", bundle])
    if version:
        command.extend(["--version", version])
    run(command, env=os.environ.copy(), cwd=ROOT)


def secrets_and_settings(target):
    values = read_env(target / "shared/.env")
    return {key: values.get(key, "") for key in KEYS}


def config_digest(target):
    import hashlib
    from release_lib import sha256_file
    digest = hashlib.sha256()
    for path in sorted((target / "shared/config").rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(target / "shared/config").as_posix().encode())
            digest.update(sha256_file(path).encode())
    return digest.hexdigest()


def smoke(client, label):
    response = client.client.get("/health")
    client.check(response.status_code == 200 and response.json()["db"] == "connected", f"{label}: HTTPS health")
    client.check(client.client.get("/v2/openapi.json").status_code == 200, f"{label}: OpenAPI")
    login = client.client.post("/api/auth/login", json={"username": "admin", "password": client.admin_password})
    client.check(login.status_code == 200 and login.json()["role"] == "admin", f"{label}: existing admin login")


def submit(client, request_id):
    response = client.post(request_id, wait=True)
    if response.status_code == 202:
        return client.wait_completed(request_id)
    client.check(response.status_code == 200, f"{request_id}: completed")
    body = response.json()
    client.check(body["job_status"] == "COMPLETED" and body["verification_status"] == "ACCEPTED", f"{request_id}: accepted")
    return body


def main():
    parser = argparse.ArgumentParser(description="E2E установки, повтора, обновления и отката")
    parser.add_argument("--base-bundle", type=Path, required=True)
    parser.add_argument("--next-bundle", type=Path, required=True)
    args = parser.parse_args()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lifecycle-e2e-", dir=dist) as temporary:
        work = Path(temporary)
        target = work / "installation"
        target.mkdir()
        make_certificates(work)
        project = f"act-lifecycle-e2e-{os.getpid()}"
        http_port = free_port()
        https_port = free_port()
        gateway_port = free_port()
        os.environ.update({
            "ACT_COMPOSE_PROJECT_NAME": project,
            "ACT_E2E_DOCKER_PREFIX": project,
            "ACT_E2E_TLS_DIR": str(work / "tls"),
            "ACT_E2E_CA_DIR": str(work / "ca"),
            "ACT_E2E_GATEWAY_PORT": gateway_port,
            "ACT_RELEASE_EXTRA_COMPOSE": str(ROOT / "scripts/e2e_v2_cpu_stack.yml"),
            "ACT_RELEASE_TLS_CA": str(work / "ca/ca.crt"),
            "ACT_E2E_CA": str(work / "ca/ca.crt"),
            "ACT_RELEASE_HEALTH_HOST": "localhost",
            "HTTP_PORT": http_port,
            "HTTP_API_BIND_IP": "127.0.0.1",
            "HTTP_API_PORT": free_port(),
            "HTTPS_PORT": https_port,
            "TLS_SERVER_NAME": "localhost",
        })
        base_version = "v" + args.base_bundle.name.split("-v", 1)[1].removesuffix(".tar.gz")
        next_version = "v" + args.next_bundle.name.split("-v", 1)[1].removesuffix(".tar.gz")
        os.environ["ACT_E2E_API_IMAGE"] = f"act-processor-api:{base_version}"
        os.environ["ACT_E2E_BASE_URL"] = f"https://localhost:{https_port}"
        os.environ["ACT_E2E_STUB_URL"] = f"https://localhost:{gateway_port}"
        os.environ["ACT_E2E_GATEWAY_CONTAINER"] = f"{project}-gateway"
        os.environ["ACT_E2E_STATIC_DIR"] = "/app/static/acts"
        client = None
        try:
            manager("install", target, bundle=args.base_bundle)
            values = read_env(target / "shared/.env")
            os.environ["ACT_E2E_API_KEY"] = values["API_KEY"]
            os.environ["ACT_E2E_ADMIN_PASSWORD"] = values["ADMIN_PASSWORD"]
            client = regression.Regression()
            smoke(client, "install")
            submit(client, "REQ-LIFECYCLE-INSTALL")
            installed = client.snapshot()
            installed_secrets = secrets_and_settings(target)
            installed_config = config_digest(target)
            calls = client.state()["model_calls"]

            manager("install", target, bundle=args.base_bundle)
            smoke(client, "repeat")
            client.check(client.get_status("REQ-LIFECYCLE-INSTALL")["job_status"] == "COMPLETED", "repeat: job retained")
            client.check(client.snapshot() == installed, "repeat: database and files unchanged")
            client.check(secrets_and_settings(target) == installed_secrets, "repeat: secrets and settings unchanged")
            client.check(config_digest(target) == installed_config, "repeat: config unchanged")
            client.check(client.state()["model_calls"] == calls, "repeat: no OCR")

            manager("update", target, bundle=args.next_bundle)
            smoke(client, "update")
            client.check(client.get_status("REQ-LIFECYCLE-INSTALL")["job_status"] == "COMPLETED", "update: previous job retained")
            submit(client, "REQ-LIFECYCLE-UPDATE")
            updated = client.snapshot()
            client.check(updated[0]["jobs"] == installed[0]["jobs"] + 1, "update: new job added")
            client.check(secrets_and_settings(target) == installed_secrets, "update: secrets and settings unchanged")
            client.check(config_digest(target) == installed_config, "update: config unchanged")
            client.check(read_env(target / "shared/.env")["VERSION"] == next_version, "update: VERSION switched")

            manager("rollback", target, version=base_version)
            smoke(client, "rollback")
            client.check(client.get_status("REQ-LIFECYCLE-INSTALL")["job_status"] == "COMPLETED", "rollback: original job retained")
            client.check(client.get_status("REQ-LIFECYCLE-UPDATE")["job_status"] == "COMPLETED", "rollback: update job retained")
            client.check(client.snapshot() == updated, "rollback: database and files unchanged")
            client.check(secrets_and_settings(target) == installed_secrets, "rollback: secrets and settings unchanged")
            client.check(config_digest(target) == installed_config, "rollback: config unchanged")
            client.check(read_env(target / "shared/.env")["VERSION"] == base_version, "rollback: VERSION restored")
            before_status_calls = client.state()["model_calls"]
            client.get_status("REQ-LIFECYCLE-UPDATE")
            client.check(client.state()["model_calls"] == before_status_calls, "rollback: status requires no OCR")

            state = json.loads((target / "state.json").read_text(encoding="utf-8"))
            client.check(state["current_version"] == base_version, "state: base version restored")
            client.check([item["action"] for item in state["history"]] == ["update", "rollback"], "state: update and rollback recorded")
            backups = sorted((target / "backups").iterdir())
            client.check(len(backups) == 2, "two verified pre-change backups")
            for backup in backups:
                metadata = json.loads((backup / "backup.json").read_text(encoding="utf-8"))
                dump = backup / "postgres.dump"
                client.check(dump.stat().st_size > 0 and sha256_file(dump) == metadata["dump_sha256"],
                             f"backup integrity: {backup.name}")
            print(json.dumps({
                "result": "OK", "checks": client.checks, "base_version": base_version,
                "next_version": next_version, "persistent_after_update": updated,
                "backups_verified": len(backups),
            }, ensure_ascii=False))
        finally:
            if client:
                client.client.close()
                client.stub_client.close()
            if (target / "current").exists():
                if (target / "state.json").exists():
                    state = json.loads((target / "state.json").read_text(encoding="utf-8"))
                    current_version = state["current_version"]
                else:
                    current_version = base_version
                current = (target / "current").resolve()
                command = compose_command(target, current, current_version, project)
                subprocess.run([*command, "down", "-v", "--remove-orphans"],
                               env=compose_environment(target, current_version), cwd=current, check=False)
            if (target / "shared").exists():
                subprocess.run([
                    "docker", "run", "--rm", "--user", "0:0", "--volume", f"{target}/shared:/srv",
                    "--entrypoint", "sh", f"act-processor-api:{base_version}", "-c",
                    f"chown -R {os.getuid()}:{os.getgid()} /srv",
                ], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
