#!/usr/bin/env python3
import argparse
import ast
import hashlib
import json
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from release_lib import (
    assert_safe_source_archive,
    safe_extract_tar,
    sha256_file,
    validate_version,
    verify_sha256sums,
    write_json,
)
from verify_release import load_images, verify_reports

ROOT = Path(__file__).resolve().parents[1]
SECRET_KEYS = (
    "POSTGRES_PASSWORD", "JWT_SECRET_KEY", "API_KEY", "ADMIN_PASSWORD",
    "LLM_GATEWAY_API_KEY", "STROYBAT_WEBHOOK_SECRET",
)


def run(command, **kwargs):
    print("+", " ".join(str(part) for part in command), flush=True)
    return subprocess.run([str(part) for part in command], check=True, **kwargs)


def output(command, **kwargs):
    return subprocess.check_output([str(part) for part in command], text=True, **kwargs).strip()


def read_state(target):
    return json.loads((Path(target) / "state.json").read_text(encoding="utf-8"))


def save_state(target, state):
    write_json(Path(target) / "state.json", state)


def read_env(path):
    result = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def set_env_key(path, key, value):
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    prefix = key + "="
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            lines[index] = prefix + value
            break
    else:
        lines.append(prefix + value)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def migration_ids(source):
    module = ast.parse((Path(source) / "docker/api/database.py").read_text(encoding="utf-8"))
    for node in module.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "MIGRATIONS" for target in node.targets):
            return [item[0] for item in ast.literal_eval(node.value)]
    raise ValueError("MIGRATIONS не найдены")


def assert_update_compatible(current_source, new_source):
    current = migration_ids(current_source)
    new = migration_ids(new_source)
    if new[:len(current)] != current:
        raise ValueError("Обновление содержит несовместимый порядок миграций")
    return new[len(current):]


def assert_rollback_compatible(current_source, target_source):
    current = migration_ids(current_source)
    target = migration_ids(target_source)
    if current != target:
        raise ValueError("Схемы БД различаются: сначала выполните восстановление из совместимой копии")


def check_free_space(target, bundle):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    required = Path(bundle).stat().st_size * 4 + 512 * 1024 * 1024
    available = shutil.disk_usage(target).free
    if available < required:
        raise ValueError(f"Недостаточно места: доступно {available}, требуется не менее {required}")
    print(f"OK free space: {available} bytes available, {required} required")


def prepare_release(bundle, target):
    bundle = Path(bundle).resolve()
    target = Path(target).resolve()
    checksum = bundle.with_name(bundle.name + ".sha256")
    expected = checksum.read_text(encoding="utf-8").split()[0]
    if sha256_file(bundle) != expected:
        raise ValueError("SHA-256 архива выпуска не совпал")
    work_root = target / ".work"
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="release-", dir=work_root) as temporary:
        work = Path(temporary)
        unpacked = work / "unpacked"
        safe_extract_tar(bundle, unpacked)
        roots = list(unpacked.iterdir())
        if len(roots) != 1 or not roots[0].is_dir():
            raise ValueError("Выпуск должен содержать один корневой каталог")
        release_dir = roots[0]
        verify_sha256sums(release_dir)
        manifest = json.loads((release_dir / "manifest.json").read_text(encoding="utf-8"))
        version = validate_version(manifest["version"])
        source_archive = release_dir / manifest["source"]["archive"]
        if sha256_file(source_archive) != manifest["source"]["sha256"]:
            raise ValueError("SHA-256 исходников не совпал")
        assert_safe_source_archive(source_archive)
        verify_reports(release_dir, manifest)
        load_images(release_dir, manifest)

        release_target = target / "releases" / version
        source = release_target / "source"
        if source.exists():
            previous = json.loads((release_target / "manifest.json").read_text(encoding="utf-8"))
            if previous["source"]["tree_sha256"] != manifest["source"]["tree_sha256"]:
                raise ValueError("VERSION уже установлен для другого дерева")
        else:
            release_target.mkdir(parents=True)
            safe_extract_tar(source_archive, source)
            shutil.copy2(release_dir / "manifest.json", release_target / "manifest.json")
        if (source / "VERSION").read_text(encoding="ascii").strip() != version:
            raise ValueError("VERSION в исходниках и манифесте различается")
    return source, manifest


def project_name(target):
    configured = os.environ.get("ACT_COMPOSE_PROJECT_NAME")
    if configured:
        return configured
    suffix = hashlib.sha256(str(Path(target).resolve()).encode("utf-8")).hexdigest()[:10]
    return "act-lifecycle-" + suffix


def compose_command(target, source, version, project=None):
    project = project or project_name(target)
    command = [
        "docker", "compose", "-p", project, "--env-file", Path(target) / "shared/.env",
        "-f", Path(source) / "docker-compose.yml",
        "-f", Path(source) / "docker-compose.prod.yml",
        "-f", Path(source) / "docker-compose.release.yml",
        "-f", ROOT / "docker-compose.lifecycle.yml",
    ]
    extra = os.environ.get("ACT_RELEASE_EXTRA_COMPOSE")
    if extra:
        command.extend(["-f", Path(extra).resolve()])
    return [str(part) for part in command]


def compose_environment(target, version):
    environment = os.environ.copy()
    environment["ACT_INSTALL_ROOT"] = str(Path(target).resolve())
    environment["VERSION"] = version
    return environment


def https_health(target):
    environment = read_env(Path(target) / "shared/.env")
    port = int(environment.get("HTTPS_PORT", "443"))
    host = os.environ.get("ACT_RELEASE_HEALTH_HOST") or environment.get("TLS_SERVER_NAME") or "localhost"
    ca = os.environ.get("ACT_RELEASE_TLS_CA") or None
    context = ssl.create_default_context(cafile=ca)
    with urllib.request.urlopen(f"https://{host}:{port}/health", context=context, timeout=15) as response:
        body = json.load(response)
        if response.status != 200 or body != {"status": "OK", "db": "connected"}:
            raise ValueError("Неожиданный ответ /health")
    print("OK HTTPS /health with trusted CA")


def compose_up(target, source, version, project=None):
    command = compose_command(target, source, version, project)
    run([*command, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "240"],
        env=compose_environment(target, version), cwd=source)
    https_health(target)


def switch_current(target, source):
    target = Path(target)
    temporary = target / f".current-{secrets.token_hex(4)}"
    temporary.symlink_to(Path(source).resolve(), target_is_directory=True)
    os.replace(temporary, target / "current")


def create_initial_env(source, target, version):
    destination = Path(target) / "shared/.env"
    lines = (Path(source) / ".env.example").read_text(encoding="utf-8").splitlines()
    generated = {
        "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
        "JWT_SECRET_KEY": secrets.token_urlsafe(64),
        "API_KEY": secrets.token_urlsafe(48),
        "ADMIN_PASSWORD": secrets.token_urlsafe(24),
        "LLM_GATEWAY_API_KEY": os.environ.get("LLM_GATEWAY_API_KEY", ""),
        "STROYBAT_WEBHOOK_SECRET": secrets.token_urlsafe(32),
        "HTTP_PORT": os.environ.get("HTTP_PORT", "80"),
        "HTTPS_PORT": os.environ.get("HTTPS_PORT", "443"),
        "TLS_SERVER_NAME": os.environ.get("TLS_SERVER_NAME", ""),
    }
    present = set()
    for index, line in enumerate(lines):
        if "=" in line and not line.lstrip().startswith("#"):
            key = line.split("=", 1)[0]
            if key in generated:
                lines[index] = f"{key}={generated[key]}"
                present.add(key)
    lines.extend(f"{key}={value}" for key, value in generated.items() if key not in present)
    lines.append(f"VERSION={version}")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    destination.chmod(0o600)


def prepare_shared(source, target, version):
    target = Path(target)
    shared = target / "shared"
    for relative in ("config", "static/acts", "stage1_demo/labels", "stage1_demo/labels_back", "stage1_demo/dataset", "certs"):
        (shared / relative).mkdir(parents=True, exist_ok=True)
    if not (shared / ".env").exists():
        create_initial_env(source, target, version)
    if not any((shared / "config").iterdir()):
        shutil.copytree(Path(source) / "config", shared / "config", dirs_exist_ok=True)
    set_env_key(shared / ".env", "VERSION", version)


def prepare_permissions(target, api_reference):
    run([
        "docker", "run", "--rm", "--user", "0:0", "--volume", f"{Path(target).resolve() / 'shared'}:/srv",
        "--entrypoint", "sh", api_reference, "-c",
        "chown -R 10001:10001 /srv/config /srv/static /srv/stage1_demo",
    ])


def backup_before_change(target, state, next_version):
    target = Path(target)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = target / "backups" / f"{timestamp}-{state['current_version']}-to-{next_version}"
    backup.mkdir(parents=True, mode=0o700)
    source = (target / "current").resolve()
    compose = compose_command(target, source, state["current_version"], state["project_name"])
    container = output([*compose, "ps", "-q", "db"],
                       env=compose_environment(target, state["current_version"]))
    if not container:
        raise ValueError("Контейнер PostgreSQL не найден")
    dump = backup / "postgres.dump"
    with dump.open("wb") as stream:
        run(["docker", "exec", container, "pg_dump", "-U", "acts", "-d", "acts", "--format=custom", "--no-owner"],
            stdout=stream)
    dump.chmod(0o600)
    with dump.open("rb") as stream:
        run(["docker", "exec", "-i", container, "pg_restore", "--list"], stdin=stream, stdout=subprocess.DEVNULL)
    shutil.copy2(target / "shared/.env", backup / "env.backup")
    (backup / "env.backup").chmod(0o600)
    shutil.copytree(target / "shared/config", backup / "config")
    write_json(backup / "backup.json", {
        "from_version": state["current_version"], "to_version": next_version,
        "created_at": datetime.now(timezone.utc).isoformat(), "dump_sha256": sha256_file(dump),
    })
    print(f"OK verified PostgreSQL backup: {backup}")
    return backup


def verify_installed_images(release_target):
    manifest = json.loads((Path(release_target) / "manifest.json").read_text(encoding="utf-8"))
    for image in manifest["images"]:
        inspected = json.loads(output(["docker", "image", "inspect", image["reference"]]))[0]
        if inspected["Id"] != image["image_id"] or inspected["Architecture"] != "amd64":
            raise ValueError(f"Локальный образ не совпадает с выпуском: {image['reference']}")


def record_change(target, state, next_version, action, backup):
    previous = state["current_version"]
    state["previous_version"] = previous
    state["current_version"] = next_version
    state.setdefault("history", []).append({
        "action": action, "from_version": previous, "to_version": next_version,
        "at": datetime.now(timezone.utc).isoformat(), "backup": str(backup.relative_to(target)),
    })
    save_state(target, state)


def install(bundle, target):
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    state_path = target / "state.json"
    source, manifest = prepare_release(bundle, target)
    version = manifest["version"]
    if state_path.exists():
        state = read_state(target)
        if state["current_version"] != version:
            raise ValueError("Каталог уже содержит другую версию: используйте update")
        installed = json.loads((target / "releases" / version / "manifest.json").read_text(encoding="utf-8"))
        if installed["source"]["tree_sha256"] != manifest["source"]["tree_sha256"]:
            raise ValueError("Повтор установки с другим деревом под тем же VERSION запрещён")
    else:
        if any(path.name not in {".work", "releases"} for path in target.iterdir()):
            raise ValueError("Первичная установка требует пустой каталог")
        state = None
    prepare_shared(source, target, version)
    if state is None:
        prepare_permissions(target, f"act-processor-api:{version}")
    switch_current(target, source)
    project = state["project_name"] if state else project_name(target)
    compose_up(target, source, version, project)
    if state is None:
        state = {
            "current_version": version, "previous_version": None, "project_name": project,
            "installed_at": datetime.now(timezone.utc).isoformat(), "history": [],
        }
        save_state(target, state)
    print(f"OK install {version}: {target}")


def update(bundle, target):
    target = Path(target).resolve()
    state = read_state(target)
    current_source = (target / "current").resolve()
    https_health(target)
    check_free_space(target, bundle)
    new_source, manifest = prepare_release(bundle, target)
    version = manifest["version"]
    if version == state["current_version"]:
        raise ValueError("Для повторного запуска той же версии используйте install")
    pending = assert_update_compatible(current_source, new_source)
    print("OK compatible migrations; pending:", ", ".join(pending) or "none")
    backup = backup_before_change(target, state, version)
    set_env_key(target / "shared/.env", "VERSION", version)
    try:
        compose_up(target, new_source, version, state["project_name"])
    except Exception:
        set_env_key(target / "shared/.env", "VERSION", state["current_version"])
        compose_up(target, current_source, state["current_version"], state["project_name"])
        raise
    switch_current(target, new_source)
    record_change(target, state, version, "update", backup)
    print(f"OK update {state['previous_version']} -> {version}")


def rollback(target, version):
    target = Path(target).resolve()
    version = validate_version(version)
    state = read_state(target)
    if version == state["current_version"]:
        raise ValueError("Откат на текущую версию не требуется")
    current_source = (target / "current").resolve()
    target_source = target / "releases" / version / "source"
    if not target_source.is_dir():
        raise ValueError("Прежний выпуск не установлен")
    https_health(target)
    assert_rollback_compatible(current_source, target_source)
    verify_installed_images(target_source.parent)
    backup = backup_before_change(target, state, version)
    set_env_key(target / "shared/.env", "VERSION", version)
    try:
        compose_up(target, target_source, version, state["project_name"])
    except Exception:
        set_env_key(target / "shared/.env", "VERSION", state["current_version"])
        compose_up(target, current_source, state["current_version"], state["project_name"])
        raise
    switch_current(target, target_source)
    record_change(target, state, version, "rollback", backup)
    print(f"OK rollback {state['previous_version']} -> {version}")


def main():
    parser = argparse.ArgumentParser(description="Установка, обновление и откат офлайн-выпусков OCR")
    subparsers = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "update"):
        command = subparsers.add_parser(action)
        command.add_argument("--bundle", type=Path, required=True)
        command.add_argument("--target", type=Path, required=True)
    command = subparsers.add_parser("rollback")
    command.add_argument("--target", type=Path, required=True)
    command.add_argument("--version", required=True)
    args = parser.parse_args()
    if args.action == "install":
        install(args.bundle, args.target)
    elif args.action == "update":
        update(args.bundle, args.target)
    else:
        rollback(args.target, args.version)


if __name__ == "__main__":
    main()
