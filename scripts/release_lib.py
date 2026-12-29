#!/usr/bin/env python3
import gzip
import hashlib
import json
import os
import re
import stat
import tarfile
from pathlib import Path, PurePosixPath

VERSION_RE = re.compile(r"^v\d{4}\.\d{2}\.\d{2}\.\d+$")
DENIED_PARTS = {
    ".git", ".venv", "venv", "node_modules", "dist", "backups", "models",
    "models_base", "static", "acts", "acts_train", "acts_demo", "acts_form15_back",
    "labels", "labels_back", "dataset", "eval", "results", "certs",
}
ALLOWED_ROOTS = (
    "config", "docker/api", "docker/db", "docker/nginx", "docs", "frontend",
    "scripts", "stage1_demo/prompts", "web",
)
ALLOWED_FILES = {
    ".env.example", ".gitignore", ".gitleaks.toml", "AGENTS.md", "INSTALLATION.md",
    "ONBOARDING.md", "README.md",
}


def validate_version(value):
    if not VERSION_RE.fullmatch(value):
        raise ValueError("VERSION должен иметь вид vYYYY.MM.DD.N")
    return value


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_source_path(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        return False
    if (path.name == ".env" or path.name.startswith(".env.")) and name != ".env.example":
        return False
    if name.endswith(".local.json") or path.suffix.lower() in {
        ".key", ".p12", ".pfx", ".pem", ".safetensors", ".gguf", ".bin", ".xlsx",
    }:
        return False
    if any(part in DENIED_PARTS for part in path.parts):
        return False
    if name in ALLOWED_FILES or name.startswith("docker-compose.") and name.endswith(".yml"):
        return True
    return any(name == root or name.startswith(root + "/") for root in ALLOWED_ROOTS)


def source_files(root, names):
    root = Path(root)
    result = []
    for name in sorted(names):
        if not is_source_path(name):
            continue
        path = root / name
        if path.is_symlink():
            raise ValueError(f"Символические ссылки не входят в выпуск: {name}")
        if path.is_file():
            result.append((name, path))
    return result


def source_tree_digest(files):
    digest = hashlib.sha256()
    for name, path in files:
        mode = stat.S_IMODE(path.stat().st_mode)
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(mode).encode("ascii"))
        digest.update(b"\0")
        digest.update(sha256_file(path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def create_source_archive(files, destination, version, source_date_epoch):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with temporary.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=source_date_epoch) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                for name, path in files:
                    info = archive.gettarinfo(str(path), arcname=name)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    info.mtime = source_date_epoch
                    info.mode = 0o755 if info.mode & 0o100 else 0o644
                    with path.open("rb") as stream:
                        archive.addfile(info, stream)
                content = (version + "\n").encode("ascii")
                info = tarfile.TarInfo("VERSION")
                info.size = len(content)
                info.mode = 0o644
                info.mtime = source_date_epoch
                archive.addfile(info, __import__("io").BytesIO(content))
    os.replace(temporary, destination)


def validate_member_name(name):
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "." not in path.parts[:1]


def assert_safe_source_archive(path):
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            name = member.name
            if not validate_member_name(name) or not member.isfile():
                raise ValueError(f"Небезопасный элемент архива: {name}")
            if name != "VERSION" and not is_source_path(name):
                raise ValueError(f"Запрещённый элемент исходников: {name}")


def safe_extract_tar(path, destination):
    destination = Path(destination)
    with tarfile.open(path, "r:*") as archive:
        members = archive.getmembers()
        for member in members:
            if not validate_member_name(member.name) or not (member.isfile() or member.isdir()):
                raise ValueError(f"Небезопасный элемент архива: {member.name}")
        archive.extractall(destination, members=members, filter="data")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def write_sha256sums(root):
    root = Path(root)
    output = root / "SHA256SUMS"
    paths = sorted(path for path in root.rglob("*") if path.is_file() and path != output)
    lines = [f"{sha256_file(path)}  {path.relative_to(root).as_posix()}" for path in paths]
    temporary = output.with_suffix(".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, output)


def verify_sha256sums(root):
    root = Path(root).resolve()
    checked = 0
    for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if not validate_member_name(name):
            raise ValueError(f"Небезопасный путь в SHA256SUMS: {name}")
        path = (root / name).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError(f"Файл из SHA256SUMS отсутствует: {name}")
        if sha256_file(path) != expected:
            raise ValueError(f"SHA-256 не совпал: {name}")
        checked += 1
    return checked
