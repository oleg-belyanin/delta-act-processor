#!/usr/bin/env python3
import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from release_lib import (
    assert_safe_source_archive,
    safe_extract_tar,
    sha256_file,
    verify_sha256sums,
)

def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run([str(part) for part in command], check=True, **kwargs)


def output(command):
    return subprocess.check_output([str(part) for part in command], text=True).strip()


def inspect_image(reference):
    return json.loads(output(["docker", "image", "inspect", reference]))[0]


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return str(listener.getsockname()[1])


def make_certificates(directory):
    tls = directory / "tls"
    ca = directory / "ca"
    tls.mkdir()
    ca.mkdir()
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=Act Processor Synthetic CA", "-keyout", ca / "ca.key", "-out", ca / "ca.crt"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
         "-keyout", tls / "server.key", "-out", tls / "server.csr"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    extensions = directory / "san.cnf"
    extensions.write_text("subjectAltName=DNS:localhost,DNS:gateway-stub\nextendedKeyUsage=serverAuth\n", encoding="utf-8")
    run(["openssl", "x509", "-req", "-days", "1", "-in", tls / "server.csr",
         "-CA", ca / "ca.crt", "-CAkey", ca / "ca.key", "-CAcreateserial",
         "-extfile", extensions, "-out", tls / "server.crt"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for path in (tls / "server.key", tls / "server.crt", ca / "ca.crt"):
        path.chmod(0o644)


def verify_reports(release_dir, manifest):
    for relative in manifest["sbom"]:
        document = json.loads((release_dir / relative).read_text(encoding="utf-8"))
        if document.get("bomFormat") != "CycloneDX" or not document.get("components"):
            raise ValueError(f"Некорректный CycloneDX SBOM: {relative}")
    for relative in manifest["reports"]:
        document = json.loads((release_dir / relative).read_text(encoding="utf-8"))
        if relative.endswith("gitleaks.json"):
            if document:
                raise ValueError("Gitleaks обнаружил потенциальные секреты")
        elif not isinstance(document.get("Results"), list):
            raise ValueError(f"Некорректный Trivy-отчёт: {relative}")


def load_images(release_dir, manifest):
    loaded = {}
    for image in manifest["images"]:
        if image["architecture"] != "amd64" or image["os"] != "linux":
            raise ValueError(f"Неверная платформа в манифесте: {image['reference']}")
        archive = release_dir / image["archive"]
        if sha256_file(archive) != image["sha256"]:
            raise ValueError(f"Хеш архива образа не совпал: {image['archive']}")
        run(["docker", "load", "--platform", "linux/amd64", "--input", archive])
        inspected = inspect_image(image["reference"])
        if inspected["Id"] != image["image_id"]:
            raise ValueError(f"Image ID после загрузки не совпал: {image['reference']}")
        if inspected["Architecture"] != "amd64" or inspected["Os"] != "linux":
            raise ValueError(f"Загружен образ другой платформы: {image['reference']}")
        metadata_path = image["digest_source"].split(":", 1)[0]
        if metadata_path.startswith("build/"):
            metadata = json.loads((release_dir / metadata_path).read_text(encoding="utf-8"))
            if metadata.get("containerimage.digest") != image["digest"]:
                raise ValueError(f"Buildx digest не совпал: {image['reference']}")
        loaded[image["reference"]] = {"image_id": inspected["Id"], "digest": image["digest"]}
    return loaded


def compose_environment(version, prefix, tls, ca, http_port, https_port, gateway_port):
    environment = os.environ.copy()
    environment.update({
        "VERSION": version,
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "API_KEY": secrets.token_urlsafe(32),
        "JWT_SECRET_KEY": secrets.token_urlsafe(48),
        "ADMIN_PASSWORD": secrets.token_urlsafe(24),
        "LLM_GATEWAY_API_KEY": secrets.token_urlsafe(32),
        "STROYBAT_WEBHOOK_SECRET": secrets.token_urlsafe(32),
        "ACT_E2E_DOCKER_PREFIX": prefix,
        "ACT_E2E_API_IMAGE": f"act-processor-api:{version}",
        "ACT_E2E_TLS_DIR": str(tls),
        "ACT_E2E_CA_DIR": str(ca),
        "HTTP_PORT": http_port,
        "HTTP_API_BIND_IP": "127.0.0.1",
        "HTTP_API_PORT": free_port(),
        "HTTPS_PORT": https_port,
        "ACT_E2E_GATEWAY_PORT": gateway_port,
        "TLS_SERVER_NAME": "localhost",
    })
    return environment


def run_stack(source, manifest, work):
    version = manifest["version"]
    prefix = f"act-release-{os.getpid()}"
    tls = work / "tls"
    ca = work / "ca"
    make_certificates(work)
    http_port = free_port()
    https_port = free_port()
    gateway_port = free_port()
    environment = compose_environment(version, prefix, tls, ca, http_port, https_port, gateway_port)
    compose = [
        "docker", "compose", "-p", prefix, "--env-file", "/dev/null",
        "-f", source / "docker-compose.yml", "-f", source / "docker-compose.prod.yml",
        "-f", source / "docker-compose.release.yml", "-f", source / "scripts/e2e_v2_cpu_stack.yml",
    ]
    try:
        run([*compose, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "240"],
            env=environment, cwd=source)
        test_environment = environment.copy()
        test_environment.update({
            "ACT_E2E_API_KEY": environment["API_KEY"],
            "ACT_E2E_ADMIN_PASSWORD": environment["ADMIN_PASSWORD"],
            "ACT_E2E_CA": str(ca / "ca.crt"),
            "ACT_E2E_BASE_URL": f"https://localhost:{https_port}",
            "ACT_E2E_STUB_URL": f"https://localhost:{gateway_port}",
            "ACT_E2E_GATEWAY_CONTAINER": f"{prefix}-gateway",
            "ACT_E2E_STATIC_DIR": "/app/static/acts",
        })
        run([os.environ.get("ACT_RELEASE_PYTHON", sys.executable), source / "scripts/e2e_v2_regression.py"],
            env=test_environment, cwd=source)
    except Exception:
        subprocess.run([*map(str, compose), "logs", "--no-color", "gateway-stub", "nginx"],
                       env=environment, cwd=source, check=False)
        raise
    finally:
        subprocess.run([*map(str, compose), "down", "-v", "--remove-orphans"],
                       env=environment, cwd=source, check=False)


def main():
    parser = argparse.ArgumentParser(description="Проверка и запуск офлайн-выпуска OCR")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--load-only", action="store_true")
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    checksum_path = bundle.with_name(bundle.name + ".sha256")
    expected = checksum_path.read_text(encoding="utf-8").split()[0]
    if sha256_file(bundle) != expected:
        raise ValueError("SHA-256 внешнего архива выпуска не совпал")

    with tempfile.TemporaryDirectory(prefix="act-offline-release-") as temporary:
        work = Path(temporary)
        unpacked = work / "unpacked"
        safe_extract_tar(bundle, unpacked)
        roots = list(unpacked.iterdir())
        if len(roots) != 1 or not roots[0].is_dir():
            raise ValueError("Выпуск должен содержать ровно один корневой каталог")
        release_dir = roots[0]
        checked = verify_sha256sums(release_dir)
        manifest = json.loads((release_dir / "manifest.json").read_text(encoding="utf-8"))
        if manifest["platform"] != "linux/amd64":
            raise ValueError("Выпуск не предназначен для linux/amd64")
        source_archive = release_dir / manifest["source"]["archive"]
        if sha256_file(source_archive) != manifest["source"]["sha256"]:
            raise ValueError("SHA-256 архива исходников не совпал")
        assert_safe_source_archive(source_archive)
        source = work / "source"
        safe_extract_tar(source_archive, source)
        if (source / "VERSION").read_text(encoding="ascii").strip() != manifest["version"]:
            raise ValueError("VERSION в исходниках и манифесте различается")
        verify_reports(release_dir, manifest)
        loaded = load_images(release_dir, manifest)
        print(f"OK SHA256SUMS: {checked} файлов")
        print(f"OK исходники: {manifest['source']['archive']}")
        for reference, identifiers in loaded.items():
            print(f"OK {reference}: {identifiers['image_id']} {identifiers['digest']}")
        if not args.load_only:
            run_stack(source, manifest, work)
        print("OFFLINE RELEASE VERIFIED")


if __name__ == "__main__":
    main()
