from __future__ import annotations

import io
import os
import tarfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from autobackup import core
from autobackup.cli import main
from autobackup.core import BackupError, create, list_backups, restore, verify

START = datetime(2026, 1, 1, 12, 0, 0)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "Documents"
    (folder / "empty").mkdir(parents=True)
    (folder / "ছবি").mkdir()
    (folder / "notes.txt").write_text("hello", encoding="utf-8")
    (folder / "ছবি" / "নোট.txt").write_text("বাংলা", encoding="utf-8")
    (folder / "big.bin").write_bytes(os.urandom(3_000_000))
    return folder


def contents(folder: Path) -> dict[str, bytes | None]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() if path.is_file() else None
        for path in folder.rglob("*")
    }


def test_restore_gives_back_exactly_what_was_saved(source: Path, tmp_path: Path):
    archive = create([source], tmp_path / "backups").archive
    assert archive is not None
    assert restore(archive, tmp_path / "back") == 3
    assert contents(tmp_path / "back" / "Documents") == contents(source)


def test_every_kept_backup_is_complete(source: Path, tmp_path: Path):
    # The first version kept only changed files, and then deleted the full copy.
    for number in range(5):
        (source / "notes.txt").write_text(str(number))
        create([source], tmp_path / "backups", keep=2, now=START + timedelta(hours=number))
    kept = list_backups(tmp_path / "backups")
    assert len(kept) == 2
    for index, archive in enumerate(kept):
        restore(archive, tmp_path / str(index))
        assert (tmp_path / str(index) / "Documents" / "big.bin").read_bytes() == (source / "big.bin").read_bytes()


def test_damage_anywhere_is_found(source: Path, tmp_path: Path):
    archive = create([source], tmp_path / "backups").archive
    assert archive is not None
    good = archive.read_bytes()
    for position in (len(good) // 3, len(good) // 2, len(good) - 5):
        bad = bytearray(good)
        bad[position] ^= 0xFF
        archive.write_bytes(bad)
        assert verify(archive), position
    archive.write_bytes(good[: len(good) // 2])
    assert verify(archive)
    with pytest.raises(BackupError, match="damaged"):
        restore(archive, tmp_path / "back")
    assert not (tmp_path / "back").exists()


def test_a_failed_backup_keeps_the_old_ones(source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    backups = tmp_path / "backups"
    create([source], backups, keep=1, now=START)
    monkeypatch.setattr(core, "verify", lambda path: ["changed: notes.txt"])
    with pytest.raises(BackupError):
        create([source], backups, keep=1, now=START + timedelta(hours=1))
    assert [path.name for path in backups.iterdir()] == ["backup_2026-01-01_12-00-00.tar.gz"]


def test_a_missing_folder_stops_the_backup(source: Path, tmp_path: Path):
    with pytest.raises(BackupError, match="Not found"):
        create([source, tmp_path / "unplugged"], tmp_path / "backups")
    assert not (tmp_path / "backups").exists()


def test_backups_inside_the_source_are_not_saved_again(source: Path):
    create([source], source / "backups", now=START)
    archive = create([source], source / "backups", now=START + timedelta(hours=1)).archive
    assert archive is not None
    with tarfile.open(archive) as tar:
        assert not any("backups" in name for name in tar.getnames())


def test_excluded_names_and_two_folders_with_one_name(source: Path, tmp_path: Path):
    (source / "node_modules").mkdir()
    (source / "node_modules" / "x.js").write_text("x")
    other = tmp_path / "old" / "Documents"
    other.mkdir(parents=True)
    (other / "notes.txt").write_text("older")
    archive = create([source, other], tmp_path / "backups").archive
    assert archive is not None
    restore(archive, tmp_path / "back")
    assert not (tmp_path / "back" / "Documents" / "node_modules").exists()
    assert (tmp_path / "back" / "Documents-2" / "notes.txt").read_text() == "older"


def test_restore_never_overwrites(source: Path, tmp_path: Path):
    archive = create([source], tmp_path / "backups").archive
    assert archive is not None
    with pytest.raises(BackupError, match="not empty"):
        restore(archive, source)
    assert (source / "notes.txt").read_text() == "hello"


def test_restore_refuses_files_that_lead_outside(tmp_path: Path):
    archive = tmp_path / "backup_evil.tar.gz"
    data = b'{"version": 1, "files": {"../evil.txt": "%s"}}' % core._hash(io.BytesIO(b"x")).encode()
    with tarfile.open(archive, "w:gz") as tar:
        for name, body in (("../evil.txt", b"x"), (core.MANIFEST, data)):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    with pytest.raises(BackupError, match="unsafe"):
        restore(archive, tmp_path / "back")
    assert not (tmp_path / "evil.txt").exists()


def test_command_line(source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    backups = str(tmp_path / "backups")
    assert main(["run", str(source), "--to", backups]) == 0
    archive = str(list_backups(tmp_path / "backups")[0])
    assert main(["list", backups]) == 0
    assert main(["verify", archive]) == 0
    assert main(["restore", archive, "--to", str(tmp_path / "back")]) == 0
    assert "Restored 3 files" in capsys.readouterr().out
    assert main(["run", str(tmp_path / "nothing"), "--to", backups]) == 1
    assert "Not found" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs file permissions")
def test_unreadable_files_are_reported(source: Path, tmp_path: Path):
    (source / "notes.txt").chmod(0)
    assert main(["run", str(source), "--to", str(tmp_path / "backups")]) == 3
