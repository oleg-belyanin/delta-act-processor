import io
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from release_lib import (  # noqa: E402
    assert_safe_source_archive,
    create_source_archive,
    is_source_path,
    safe_extract_tar,
    sha256_file,
    source_tree_digest,
    validate_version,
    verify_sha256sums,
    write_sha256sums,
)


def test_version_is_immutable_date_format():
    assert validate_version("v2026.12.18.1") == "v2026.12.18.1"
    for value in ("latest", "v2026.12.18", "2026.12.18.1", "v2026.12.18.one"):
        with pytest.raises(ValueError):
            validate_version(value)


def test_source_allowlist_excludes_secrets_data_and_weights():
    assert is_source_path(".env.example")
    assert is_source_path("docker/api/server.py")
    assert is_source_path("frontend/package-lock.json")
    assert is_source_path("stage1_demo/prompts/form15_order_front_prompt.txt")
    assert is_source_path("docker-compose.release.yml")
    for name in (
        ".env", "config/.env", "config/.env.production", "docker/nginx/certs/server.crt",
        "static/acts/photo.jpg", "stage1_demo/labels/item.json", "stage1_demo/dataset/data.json",
        "models/adapter.safetensors", "stage1_demo/prompts/example.local.json",
        "docs/ft/Проверка_эталонов_Форма-15.xlsx", "docs/copy.XLSX",
        "docker/api/config/private.pem", "../outside.py", "/absolute.py",
    ):
        assert not is_source_path(name), name


def test_source_archive_is_reproducible_and_contains_version(tmp_path):
    source = tmp_path / "config"
    source.mkdir()
    path = source / "config.yaml"
    path.write_text("synthetic: true\n", encoding="utf-8")
    files = [("config/config.yaml", path)]
    first = tmp_path / "first.tar.gz"
    second = tmp_path / "second.tar.gz"
    create_source_archive(files, first, "v2026.12.18.1", 123)
    create_source_archive(files, second, "v2026.12.18.1", 123)
    assert sha256_file(first) == sha256_file(second)
    assert source_tree_digest(files) == source_tree_digest(list(files))
    assert_safe_source_archive(first)
    with tarfile.open(first, "r:gz") as archive:
        assert archive.extractfile("VERSION").read() == b"v2026.12.18.1\n"
        assert archive.getmember("config/config.yaml").uid == 0


def test_source_archive_rejects_forbidden_member(tmp_path):
    archive_path = tmp_path / "bad.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        payload = b"secret"
        member = tarfile.TarInfo("config/.env")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    with pytest.raises(ValueError, match="Запрещённый"):
        assert_safe_source_archive(archive_path)


def test_sha256sums_detects_tampering(tmp_path):
    (tmp_path / "manifest.json").write_text('{"version": "test"}\n', encoding="utf-8")
    (tmp_path / "images").mkdir()
    (tmp_path / "images/api.tar").write_bytes(b"synthetic image")
    write_sha256sums(tmp_path)
    assert verify_sha256sums(tmp_path) == 2
    (tmp_path / "manifest.json").write_text('{"version": "changed"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        verify_sha256sums(tmp_path)


def test_bundle_extraction_rejects_symlink(tmp_path):
    archive_path = tmp_path / "bad.tar"
    with tarfile.open(archive_path, "w") as archive:
        member = tarfile.TarInfo("release/link")
        member.type = tarfile.SYMTYPE
        member.linkname = "/etc/passwd"
        archive.addfile(member)
    with pytest.raises(ValueError, match="Небезопасный"):
        safe_extract_tar(archive_path, tmp_path / "out")


def test_bundle_checksum_uses_conventional_name(tmp_path):
    from build_release import create_bundle

    release = tmp_path / "act-processor-v2026.12.18.2"
    release.mkdir()
    (release / "manifest.json").write_text("{}\n", encoding="utf-8")
    bundle = create_bundle(release)
    assert bundle.name == "act-processor-v2026.12.18.2.tar.gz"
    assert bundle.with_name(bundle.name + ".sha256").is_file()
    assert not bundle.with_suffix(".tar.gz.sha256").exists()


def test_synthetic_tls_files_are_readable_by_unprivileged_containers(tmp_path):
    from verify_release import make_certificates

    make_certificates(tmp_path)
    for name in ("tls/server.key", "tls/server.crt", "ca/ca.crt"):
        path = tmp_path / name
        assert path.stat().st_mode & 0o444 == 0o444
        with path.open("rb"):
            pass
