from __future__ import annotations

import fnmatch
import gzip
import hashlib
import io
import json
import os
import tarfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO

MANIFEST = ".autobackup-manifest.json"
PATTERN = "backup_*.tar.gz"
DEFAULT_EXCLUDES = ("*.tmp", "*.swp", "*~", "__pycache__", ".git", "node_modules")
CHUNK = 1024 * 1024


class BackupError(Exception):
    """A problem the user can read and act on."""


@dataclass
class Result:
    archive: Path | None
    files: int
    size: int = 0
    skipped: list[str] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)


class _HashingReader:
    """Lets tarfile read a file while its checksum is calculated from the same bytes."""

    def __init__(self, source: IO[bytes]) -> None:
        self._source = source
        self.digest = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        data = self._source.read(size)
        self.digest.update(data)
        return data


def _hash(source: IO[bytes]) -> str:
    digest = hashlib.sha256()
    while data := source.read(CHUNK):
        digest.update(data)
    return digest.hexdigest()


def _entries(
    sources: list[Path], excludes: tuple[str, ...], destination: Path, skipped: list[str]
) -> Iterator[tuple[Path, str]]:
    """Every path to save, with its name inside the archive."""

    def excluded(path: Path) -> bool:
        # Never put the backups inside the next backup.
        return path == destination or any(fnmatch.fnmatch(path.name, item) for item in excludes)

    def unreadable(error: OSError) -> None:
        skipped.append(f"{error.filename}: {error.strerror}")

    names: set[str] = set()
    for source in sources:
        base = source.name or "root"
        name, number = base, 2
        while name in names:  # two sources may both be called "Documents"
            name, number = f"{base}-{number}", number + 1
        names.add(name)
        yield source, name
        for folder, folders, files in os.walk(source, onerror=unreadable):
            here = Path(folder)
            folders[:] = sorted(item for item in folders if not excluded(here / item))
            for item in sorted([*folders, *files]):
                path = here / item
                if not excluded(path):
                    yield path, f"{name}/{path.relative_to(source).as_posix()}"


def list_backups(destination: Path) -> list[Path]:
    return sorted(destination.glob(PATTERN))


def create(
    sources: list[Path],
    destination: Path,
    *,
    keep: int = 20,
    excludes: tuple[str, ...] = DEFAULT_EXCLUDES,
    now: datetime | None = None,
) -> Result:
    """Write one complete backup, check it, and only then remove old ones."""
    if keep < 1:
        raise BackupError("Keep at least one backup.")
    sources = [source.expanduser().resolve() for source in sources]
    destination = destination.expanduser().resolve()
    for source in sources:
        # A missing drive must not lead to an empty backup that pushes out good ones.
        if not source.exists():
            raise BackupError(f"Not found: {source}")
        if destination == source:
            raise BackupError("Choose a different folder for the backups.")
    destination.mkdir(parents=True, exist_ok=True)

    stamp = f"{now or datetime.now():%Y-%m-%d_%H-%M-%S}"
    final = destination / f"backup_{stamp}.tar.gz"
    if final.exists():
        raise BackupError(f"{final.name} already exists. Try again in a second.")
    partial = final.with_suffix(".part")

    checksums: dict[str, str] = {}
    skipped: list[str] = []
    try:
        with tarfile.open(partial, "w:gz", compresslevel=6) as tar:
            for path, name in _entries(sources, excludes, destination, skipped):
                try:
                    info = tar.gettarinfo(path, name)
                    if info is None:  # sockets and similar
                        skipped.append(f"{path}: not a file or folder")
                        continue
                    # Hard links would depend on another file; save the content instead.
                    if info.islnk():
                        info.type, info.linkname, info.size = tarfile.REGTYPE, "", path.stat().st_size
                    source_file = open(path, "rb") if info.isreg() else None  # noqa: SIM115
                except OSError as error:
                    skipped.append(f"{path}: {error.strerror}")
                    continue
                if source_file is None:
                    tar.addfile(info)
                    continue
                with source_file:
                    reader = _HashingReader(source_file)
                    try:
                        tar.addfile(info, reader)
                    except OSError as error:
                        raise BackupError(f"{path} changed or failed while it was read: {error}") from error
                checksums[name] = reader.digest.hexdigest()
            data = json.dumps({"version": 1, "files": checksums}, ensure_ascii=False).encode()
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        problems = verify(partial)
        if problems:
            raise BackupError(f"The new backup is damaged: {problems[0]}")
        partial.replace(final)
    finally:
        partial.unlink(missing_ok=True)

    removed = list_backups(destination)[:-keep]
    for old in removed:
        old.unlink()
    return Result(final, len(checksums), final.stat().st_size, skipped, removed)


def verify(archive: Path) -> list[str]:
    """Read every byte again and compare it with the saved checksums."""
    found: dict[str, str] = {}
    expected: dict[str, str] | None = None
    try:
        with gzip.open(archive) as raw, tarfile.open(fileobj=raw, mode="r:") as tar:
            for member in tar:
                if not member.isreg():
                    continue
                source = tar.extractfile(member)
                assert source is not None
                if member.name == MANIFEST:
                    expected = json.load(source)["files"]
                else:
                    found[member.name] = _hash(source)
            # tarfile stops at its end marker; the checksum of the whole file comes after it.
            while raw.read(CHUNK):
                pass
    except FileNotFoundError:
        raise BackupError(f"Not found: {archive}") from None
    except (tarfile.TarError, OSError, EOFError, ValueError, KeyError, zlib.error) as error:
        return [f"cannot be read: {error}"]
    if expected is None:
        return ["has no list of checksums, so it is incomplete or was made by another program"]
    problems = [f"missing: {name}" for name in expected if name not in found]
    problems += [f"changed: {name}" for name, value in found.items() if expected.get(name) != value]
    return problems


def restore(archive: Path, target: Path) -> int:
    """Unpack into an empty folder, so a restore can never overwrite anything."""
    target = target.expanduser().resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError(f"{target} is not empty. Choose a new folder.")
    problems = verify(archive)
    if problems:
        raise BackupError(f"This backup is damaged: {problems[0]}")
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        members = [member for member in tar.getmembers() if member.name != MANIFEST]
        # The "data" filter refuses paths and links that lead outside the folder.
        try:
            tar.extractall(target, members=members, filter="data")
        except tarfile.FilterError as error:
            raise BackupError(f"Refused an unsafe entry: {error}") from error
    return sum(member.isreg() for member in members)
