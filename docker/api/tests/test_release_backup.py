import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from release_backup import (  # noqa: E402
    SHARED_DIRECTORIES,
    copy_tree,
    install_schedule,
    rotate_daily,
    verify_backup,
)
from release_lib import write_json, write_sha256sums  # noqa: E402


def make_backup(root):
    root.mkdir()
    (root / "postgres.dump").write_bytes(b"synthetic-dump")
    (root / "env.backup").write_text("POSTGRES_PASSWORD=synthetic\n", encoding="utf-8")
    for relative in SHARED_DIRECTORIES:
        directory = root / "shared" / relative
        directory.mkdir(parents=True)
        (directory / "fixture.txt").write_text("synthetic", encoding="utf-8")
    write_json(root / "backup.json", {
        "format": 1, "created_at": "2026-12-19T12:00:00+00:00",
        "completed_at": "2026-12-19T12:00:01+00:00",
        "dump_sha256": __import__("release_lib").sha256_file(root / "postgres.dump"),
    })
    write_sha256sums(root)
    return root


def test_backup_verification_checks_exact_contents_and_hashes(tmp_path):
    backup = make_backup(tmp_path / "backup")
    metadata = verify_backup(backup)
    assert metadata["files_verified"] == 9
    (backup / "postgres.dump").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        verify_backup(backup)


def test_backup_verification_rejects_unlisted_file(tmp_path):
    backup = make_backup(tmp_path / "backup")
    (backup / "unexpected").write_text("synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="точный состав"):
        verify_backup(backup)


def test_copy_tree_rejects_symlinks(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "target").write_text("synthetic", encoding="utf-8")
    (source / "link").symlink_to(source / "target")
    with pytest.raises(ValueError, match="Символические"):
        copy_tree(source, tmp_path / "copy")


def test_rotation_applies_only_to_daily_backups(tmp_path):
    names = [
        "daily-20261219T010000.000000Z-v2026.12.19.3",
        "daily-20261219T020000.000000Z-v2026.12.19.3",
        "daily-20261219T030000.000000Z-v2026.12.19.3",
    ]
    for name in [*names, "prechange-keep"]:
        (tmp_path / name).mkdir()
    assert rotate_daily(tmp_path, 2) == 1
    assert not (tmp_path / names[0]).exists()
    assert all((tmp_path / name).exists() for name in names[1:])
    assert (tmp_path / "prechange-keep").exists()


def test_schedule_generation_is_local_and_daily(tmp_path):
    target = tmp_path / "installation"
    script = target / "current/scripts/release_backup.py"
    script.parent.mkdir(parents=True)
    script.write_text("synthetic", encoding="utf-8")
    units = tmp_path / "units"
    install_schedule(target, units, "*-*-* 03:15:00")
    service = (units / "act-processor-backup.service").read_text(encoding="utf-8")
    timer = (units / "act-processor-backup.timer").read_text(encoding="utf-8")
    assert "Type=oneshot" in service and " backup --target " in service
    assert json.dumps(str(target), ensure_ascii=False)[1:-1] in service
    assert "OnCalendar=*-*-* 03:15:00" in timer
    assert "Persistent=true" in timer and "WantedBy=timers.target" in timer
