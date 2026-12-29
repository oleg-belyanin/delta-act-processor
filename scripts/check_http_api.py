"""Изолированная проверка обоих входов OCR на локальных образах 4.011."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import httpx

from e2e_v2_regression import ACT_NUMBER, REFERENCE, Regression
from verify_release import compose_environment, free_port, make_certificates

ROOT = Path(__file__).resolve().parents[1]
VERSION = "v2026.12.29.2"


def check_http(env):
    base = "http://127.0.0.1:" + env["HTTP_API_PORT"]
    with httpx.Client(base_url=base, trust_env=False, timeout=60) as client:
        for path in ("/health", "/v2/docs", "/v2/docs/rapidoc-15.0.0.min.js", "/v2/openapi.json"):
            response = client.get(path)
            assert response.status_code == 200 and response.content, path
        assert response.json()["servers"][0]["url"] == "/"
        for path in ("/", "/api/auth/login", "/api/acts", "/static/acts/a", "/docs", "/openapi.json",
                     "/v2/docs/", "/v2/process-act/id/extra", "/process-act-other", "/web/", "/assets/a"):
            assert client.get(path).status_code == 404, path
        assert client.post("/v2/docs").status_code == 404
        for method, path in (("GET", "/v2/process-act/HTTP-1"), ("POST", "/v2/process-act"),
                             ("POST", "/process-act")):
            for auth in ({}, {"Authorization": "Bearer synthetic-wrong"}):
                # FastAPI проверяет обязательные поля v1 до вызова обработчика авторизации.
                fields = {}
                if path == "/process-act":
                    fields = dict(data={"request_id": "HTTP-AUTH", "engineer_id": "TEST", "act_number": ACT_NUMBER},
                                  files={"image": ("test.jpg", b"test", "image/jpeg")})
                status = client.request(method, path, headers=auth, **fields).status_code
                assert status == 401, (path, status)
        print("OK HTTP docs, allowlist, methods and Bearer", flush=True)


def check_jobs(env):
    os.environ.update(env)
    client = Regression()
    client.client.close()
    with httpx.Client(base_url="http://127.0.0.1:" + env["HTTP_API_PORT"], trust_env=False, timeout=90) as api:
        client.client = api
        client.control(mode="ok", delay=0)
        assert client.post("HTTP-V2", wait=False).status_code == 202
        assert len(client.wait_completed("HTTP-V2")["pages"]) == 2
        data = {"request_id": "HTTP-V1", "engineer_id": "TEST", "act_number": ACT_NUMBER,
                "act_type": "service_order", "stroybat_data": json.dumps(REFERENCE, ensure_ascii=False)}
        result = api.post("/process-act", data=data, headers=client.auth,
                          files={"image": ("v1.jpg", client.images["v1"], "image/jpeg")})
        assert result.status_code == 200 and result.json()["status"] == "ACCEPTED"
        assert client.state()["model_calls"] > 0
    client.stub_client.close()
    print("OK HTTP v1/v2 through HTTPS model stub", flush=True)


def main(work):
    if not __debug__:
        raise RuntimeError("Нужен Python без -O")
    prefix = "act-http-" + secrets.token_hex(6)
    make_certificates(work)
    empty = work / "empty"
    empty.mkdir()
    env = compose_environment(VERSION, prefix, work / "tls", work / "ca", free_port(), free_port(), free_port())
    env.update(ACT_E2E_API_KEY=env["API_KEY"], ACT_E2E_ADMIN_PASSWORD=env["ADMIN_PASSWORD"],
               ACT_E2E_CA=str(work / "ca/ca.crt"), ACT_E2E_STATIC_DIR="/app/static/acts",
               ACT_E2E_BASE_URL="https://localhost:" + env["HTTPS_PORT"],
               ACT_E2E_STUB_URL="https://localhost:" + env["ACT_E2E_GATEWAY_PORT"],
               ACT_E2E_GATEWAY_CONTAINER=prefix + "-gateway")
    # Только необходимые файлы. Никаких рабочих секретов, данных или каталогов установки.
    for rel in ("docker-compose.yml", "docker-compose.prod.yml", "docker-compose.release.yml",
                "scripts/e2e_v2_cpu_stack.yml", "scripts/e2e_v2_regression.py", "docker/db/init.sql"):
        (work / rel).parent.mkdir(exist_ok=True, parents=True)
        shutil.copy(ROOT / rel, work / rel)
    (work / "stage1_demo").mkdir()
    shutil.copytree(ROOT / "stage1_demo/prompts", work / "stage1_demo/prompts")
    (work / "web").mkdir()
    compose = ["docker", "compose", "-p", prefix, "--env-file", "/dev/null", "-f", "docker-compose.yml",
               "-f", "docker-compose.prod.yml", "-f", "docker-compose.release.yml", "-f", "scripts/e2e_v2_cpu_stack.yml"]
    images = []

    def dc(*args):
        subprocess.run([*compose, *args], env=env, cwd=work, check=True)

    def up(*services):
        dc("config", "--quiet")
        dc("up", "-d", "--wait", "--wait-timeout", "180", "--pull", "never", "--no-build", *services)

    def check_tls():
        with httpx.Client(verify=env["ACT_E2E_CA"], trust_env=False) as client:
            assert client.get(env["ACT_E2E_BASE_URL"] + "/v2/docs").status_code == 200
            assert client.get("http://127.0.0.1:" + env["HTTP_PORT"] + "/v2/docs").status_code == 308

    try:
        # Изолированные слои только с изменившимися файлами. Теги выпуска не перезаписываются.
        for service, files in {"api": {"openapi_v2.py": "/app/openapi_v2.py"},
                               "nginx": {"nginx.conf": "/etc/nginx/nginx.conf",
                                         "http-api.conf": "/etc/nginx/act-http/api.conf"}}.items():
            folder = work / service
            folder.mkdir()
            spec = f"FROM act-processor-{service}:{VERSION}\n"
            for name, dest in files.items():
                shutil.copy(ROOT / "docker" / service / name, folder)
                spec += f"COPY {name} {dest}\n"
            tag = f"{prefix}-{service}:test"
            subprocess.run(["docker", "build", "--network=none", "--pull=false", "-q", "-t", tag, "-f", "-", "."],
                           cwd=folder, input=spec, text=True, check=True)
            images.append(tag)
        (work / "test.yml").write_text(f"services:\n  api:\n    image: {images[0]}\n  nginx:\n    image: {images[1]}\n")
        compose += ["-f", "test.yml"]
        up()
        dc("exec", "-T", "nginx", "nginx", "-t")
        check_tls()
        check_http(env)
        subprocess.run([sys.executable, ROOT / "scripts/e2e_v2_regression.py"], cwd=work, env=env, check=True)
        check_jobs(env)
        # Архив 4.011 и дополнение из инструкции. Сначала сертификата предприятия нет.
        dc("down", "-v")
        compose[-1] = "docker-compose.http.yml"
        source = ROOT / "dist" / f"act-processor-{VERSION}" / "source" / f"act-processor-{VERSION}-source.tar.gz"
        with tarfile.open(source) as tar:
            for rel in ("docker-compose.yml", "docker/nginx/nginx.conf"):
                (work / rel).parent.mkdir(exist_ok=True, parents=True)
                (work / rel).write_bytes(tar.extractfile(rel).read())
        doc = (ROOT / "docs/admin-first-start.md").read_text()
        block = doc.split("# BEGIN_HTTP_CONFIG\n")[1].split("# END_HTTP_CONFIG")[0]
        subprocess.run(["bash", "-euc", block], cwd=work, check=True)
        env["ACT_E2E_TLS_DIR"] = str(empty)
        # У имитатора остаётся свой сертификат, даже когда nginx стартует без PKI.
        (work / "stub.yml").write_text(f"services:\n  gateway-stub:\n    volumes:\n      - {work}/tls:/tls:ro\n")
        compose += ["-f", "stub.yml"]
        up()
        check_http(env)
        check_jobs(env)
        env["ACT_E2E_TLS_DIR"] = str(work / "tls")
        up("nginx")
        check_tls()
        check_http(env)
        del compose[-4:-2]
        up("nginx")
        check_tls()
        with httpx.Client(trust_env=False) as client:
            try:
                client.get("http://127.0.0.1:" + env["HTTP_API_PORT"] + "/health")
            except httpx.ConnectError:
                pass
            else:
                raise AssertionError("HTTP port remained open")
        print("OK legacy HTTP before PKI, trusted HTTPS, rollback")
    finally:
        dc("down", "-v", "--remove-orphans")
        if images:
            subprocess.run(["docker", "image", "rm", *images], check=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="act-http-") as directory:
        main(Path(directory))
