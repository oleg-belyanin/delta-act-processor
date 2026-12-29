#!/usr/bin/env python3
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from release_lib import sha256_file, verify_sha256sums, write_json, write_sha256sums
from release_lifecycle import (
    compose_command,
    compose_environment,
    compose_up,
    install,
    migration_ids,
    prepare_permissions,
    read_env,
    read_state,
    run,
    set_env_key,
)

BACKUP_FORMAT = 1
SHARED_DIRECTORIES = (
    "config",
    "static/acts",
    "stage1_demo/labels",
    "stage1_demo/labels_back",
    "stage1_demo/dataset",
    "certs",
)
DAILY_NAME = re.compile(r"^daily-\d{8}T\d{6}\.\d{6}Z-v\d{4}\.\d{2}\.\d{2}\.\d+$")


def output(command, **kwargs):
    return subprocess.check_output([str(part) for part in command], text=True, **kwargs).strip()


def utc_now():
    return datetime.now(timezone.utc)


def assert_plain_tree(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Каталог копии недоступен: {root}")
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Символические ссылки и специальные файлы не копируются: {path.name}")


def copy_tree(source, destination):
    source = Path(source)
    destination = Path(destination)
    assert_plain_tree(source)
    shutil.copytree(source, destination, copy_function=shutil.copy2)
    for path in destination.rglob("*"):
        if path.is_dir():
            path.chmod(0o700)


def copy_file(source, destination):
    source = Path(source)
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Файл копии недоступен: {source.name}")
    shutil.copy2(source, destination)
    Path(destination).chmod(0o600)


def backup_file_set(root):
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*") if path.is_file() and path.name != "SHA256SUMS"
    }


def verify_backup(backup):
    backup = Path(backup)
    assert_plain_tree(backup)
    checksums = backup / "SHA256SUMS"
    if not checksums.is_file():
        raise ValueError("В копии отсутствует SHA256SUMS")
    lines = checksums.read_text(encoding="utf-8").splitlines()
    names = [line.split("  ", 1)[1] for line in lines]
    if len(names) != len(set(names)) or set(names) != backup_file_set(backup):
        raise ValueError("SHA256SUMS не описывает точный состав копии")
    checked = verify_sha256sums(backup)
    metadata = json.loads((backup / "backup.json").read_text(encoding="utf-8"))
    if metadata.get("format") != BACKUP_FORMAT or metadata.get("completed_at") is None:
        raise ValueError("Неподдерживаемый или незавершённый формат копии")
    if sha256_file(backup / "postgres.dump") != metadata.get("dump_sha256"):
        raise ValueError("SHA-256 дампа не совпал с манифестом")
    metadata["files_verified"] = checked
    return metadata


@contextmanager
def backup_lock(destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination.chmod(0o700)
    lock_path = destination / ".backup.lock"
    with lock_path.open("a+b") as stream:
        lock_path.chmod(0o600)
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Другая операция резервного копирования уже выполняется") from exc
        yield


def rotate_daily(destination, keep):
    if keep < 1:
        raise ValueError("BACKUP_RETENTION_COUNT должен быть не меньше 1")
    copies = sorted(
        (path for path in Path(destination).iterdir() if path.is_dir() and DAILY_NAME.fullmatch(path.name)),
        key=lambda path: path.name,
        reverse=True,
    )
    removed = 0
    for path in copies[keep:]:
        if path.is_symlink():
            raise ValueError("Ротация символических ссылок запрещена")
        shutil.rmtree(path)
        removed += 1
    return removed


def create_backup(target, destination=None, keep=None):
    target = Path(target).resolve()
    state = read_state(target)
    source = (target / "current").resolve()
    version = state["current_version"]
    settings = read_env(target / "shared/.env")
    keep = int(keep if keep is not None else settings.get("BACKUP_RETENTION_COUNT", "7"))
    destination = Path(destination).resolve() if destination else target / "backups"
    with backup_lock(destination):
        started = utc_now()
        name = f"daily-{started.strftime('%Y%m%dT%H%M%S.%fZ')}-{version}"
        final = destination / name
        staging = destination / f".{name}.partial"
        staging.mkdir(mode=0o700)
        try:
            compose = compose_command(target, source, version, state["project_name"])
            environment = compose_environment(target, version)
            container = output([*compose, "ps", "-q", "db"], env=environment)
            if not container:
                raise ValueError("Контейнер PostgreSQL не найден")
            dump = staging / "postgres.dump"
            with dump.open("wb") as stream:
                run(["docker", "exec", container, "pg_dump", "-U", "acts", "-d", "acts",
                     "--format=custom", "--no-owner"], stdout=stream)
            dump.chmod(0o600)
            with dump.open("rb") as stream:
                run(["docker", "exec", "-i", container, "pg_restore", "--list"], stdin=stream,
                    stdout=subprocess.DEVNULL)
            copy_file(target / "shared/.env", staging / "env.backup")
            for relative in SHARED_DIRECTORIES:
                copy_tree(target / "shared" / relative, staging / "shared" / relative)
            metadata = {
                "format": BACKUP_FORMAT,
                "kind": "daily",
                "version": version,
                "created_at": started.isoformat(),
                "completed_at": utc_now().isoformat(),
                "migrations": migration_ids(source),
                "dump_sha256": sha256_file(dump),
            }
            write_json(staging / "backup.json", metadata)
            (staging / "backup.json").chmod(0o600)
            write_sha256sums(staging)
            (staging / "SHA256SUMS").chmod(0o600)
            verified = verify_backup(staging)
            os.replace(staging, final)
            removed = rotate_daily(destination, keep)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    print(json.dumps({
        "result": "OK", "backup": str(final), "files_verified": verified["files_verified"],
        "rotated": removed, "created_at": metadata["created_at"],
    }, ensure_ascii=False))
    return final


def sql_literal(value):
    if not isinstance(value, str) or not value:
        raise ValueError("В резервной конфигурации отсутствует пароль PostgreSQL")
    return "'" + value.replace("'", "''") + "'"


def restore_shared(target, backup, api_image):
    command = f"""from pathlib import Path
import shutil
for relative in {SHARED_DIRECTORIES!r}:
    source = Path('/backup/shared') / relative
    destination = Path('/srv') / relative
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination, copy_function=shutil.copy2)
"""
    run(["docker", "run", "--rm", "--user", "0:0",
         "--volume", f"{Path(backup).resolve()}:/backup:ro",
         "--volume", f"{Path(target).resolve() / 'shared'}:/srv",
         "--entrypoint", "python", api_image, "-c", command])


def restore_backup(bundle, backup, target):
    backup = Path(backup).resolve()
    metadata = verify_backup(backup)
    target = Path(target).resolve()
    if target.exists() and any(target.iterdir()):
        raise ValueError("Восстановление требует пустой целевой каталог")
    started_monotonic = time.monotonic()
    install(Path(bundle).resolve(), target)
    state = read_state(target)
    source = (target / "current").resolve()
    version = state["current_version"]
    compose = compose_command(target, source, version, state["project_name"])
    environment = compose_environment(target, version)
    run([*compose, "stop", "api", "frontend", "nginx"], env=environment, cwd=source)
    container = output([*compose, "ps", "-q", "db"], env=environment)
    if not container:
        raise ValueError("Контейнер PostgreSQL не найден")
    with (backup / "postgres.dump").open("rb") as stream:
        run(["docker", "exec", "-i", container, "pg_restore", "--list"], stdin=stream,
            stdout=subprocess.DEVNULL)
    run(["docker", "exec", container, "psql", "-U", "acts", "-d", "postgres", "-v", "ON_ERROR_STOP=1",
         "-c", "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'acts' AND pid <> pg_backend_pid()"],
        stdout=subprocess.DEVNULL)
    run(["docker", "exec", container, "dropdb", "-U", "acts", "--if-exists", "acts"])
    run(["docker", "exec", container, "createdb", "-U", "acts", "acts"])
    with (backup / "postgres.dump").open("rb") as stream:
        run(["docker", "exec", "-i", container, "pg_restore", "-U", "acts", "-d", "acts",
             "--no-owner", "--exit-on-error"], stdin=stream)
    restored_env = read_env(backup / "env.backup")
    run(["docker", "exec", "-i", container, "psql", "-U", "acts", "-d", "postgres", "-v", "ON_ERROR_STOP=1"],
        input=f"ALTER USER acts PASSWORD {sql_literal(restored_env.get('POSTGRES_PASSWORD'))};\n", text=True,
        stdout=subprocess.DEVNULL)
    restore_shared(target, backup, f"act-processor-api:{version}")
    copy_file(backup / "env.backup", target / "shared/.env")
    set_env_key(target / "shared/.env", "VERSION", version)
    prepare_permissions(target, f"act-processor-api:{version}")
    compose_up(target, source, version, state["project_name"])
    finished = utc_now()
    rto_seconds = time.monotonic() - started_monotonic
    rpo_seconds = max(0.0, (finished - datetime.fromisoformat(metadata["created_at"])).total_seconds())
    print(json.dumps({
        "result": "OK", "target": str(target), "version": version,
        "rto_seconds": round(rto_seconds, 3), "rpo_seconds": round(rpo_seconds, 3),
    }, ensure_ascii=False))


def systemd_quote(value):
    value = str(value)
    if "\n" in value or "\r" in value:
        raise ValueError("Параметр systemd не должен содержать перевод строки")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def install_schedule(target, unit_dir, on_calendar):
    target = Path(target).resolve()
    script = target / "current/scripts/release_backup.py"
    if not script.is_file():
        raise ValueError("Сначала установите выпуск с поддержкой резервного копирования")
    unit_dir = Path(unit_dir)
    unit_dir.mkdir(parents=True, exist_ok=True)
    python = shutil.which("python3") or "/usr/bin/python3"
    service = f"""[Unit]
Description=Act Processor daily verified backup
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
WorkingDirectory={systemd_quote(target / 'current')}
ExecStart={systemd_quote(python)} {systemd_quote(script)} backup --target {systemd_quote(target)}
TimeoutStartSec=3600
"""
    timer = f"""[Unit]
Description=Schedule Act Processor daily verified backup

[Timer]
OnCalendar={on_calendar}
Persistent=true
RandomizedDelaySec=300
Unit=act-processor-backup.service

[Install]
WantedBy=timers.target
"""
    if "\n" in on_calendar or "\r" in on_calendar:
        raise ValueError("Расписание не должно содержать перевод строки")
    service_path = unit_dir / "act-processor-backup.service"
    timer_path = unit_dir / "act-processor-backup.timer"
    service_path.write_text(service, encoding="utf-8")
    timer_path.write_text(timer, encoding="utf-8")
    service_path.chmod(0o644)
    timer_path.chmod(0o644)
    print(json.dumps({"result": "OK", "service": str(service_path), "timer": str(timer_path)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Резервное копирование и восстановление установки OCR")
    commands = parser.add_subparsers(dest="action", required=True)
    command = commands.add_parser("backup")
    command.add_argument("--target", type=Path, required=True)
    command.add_argument("--destination", type=Path)
    command.add_argument("--keep", type=int)
    command = commands.add_parser("verify")
    command.add_argument("--backup", type=Path, required=True)
    command = commands.add_parser("restore")
    command.add_argument("--bundle", type=Path, required=True)
    command.add_argument("--backup", type=Path, required=True)
    command.add_argument("--target", type=Path, required=True)
    command = commands.add_parser("install-schedule")
    command.add_argument("--target", type=Path, required=True)
    command.add_argument("--unit-dir", type=Path, required=True)
    command.add_argument("--on-calendar", default="*-*-* 02:30:00")
    args = parser.parse_args()
    if args.action == "backup":
        create_backup(args.target, args.destination, args.keep)
    elif args.action == "verify":
        metadata = verify_backup(args.backup)
        print(json.dumps({"result": "OK", "files_verified": metadata["files_verified"]}, ensure_ascii=False))
    elif args.action == "restore":
        restore_backup(args.bundle, args.backup, args.target)
    else:
        install_schedule(args.target, args.unit_dir, args.on_calendar)


if __name__ == "__main__":
    main()
