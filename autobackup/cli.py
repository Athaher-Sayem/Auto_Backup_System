from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core import DEFAULT_EXCLUDES, BackupError, create, list_backups, restore, verify


def _size(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autobackup", description=__import__("autobackup").__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="make a backup")
    run.add_argument("sources", nargs="+", type=Path, help="folders or files to save")
    run.add_argument("--to", required=True, type=Path, help="folder for the backups")
    run.add_argument("--keep", type=_positive, default=20, help="how many backups to keep (default 20)")
    run.add_argument("--exclude", action="append", default=[], metavar="PATTERN", help="also skip these names, like *.iso")
    run.add_argument("--include-all", action="store_true", help=f"do not skip {', '.join(DEFAULT_EXCLUDES)}")

    show = commands.add_parser("list", help="show the backups in a folder")
    show.add_argument("folder", type=Path)

    check = commands.add_parser("verify", help="check every file in a backup")
    check.add_argument("archive", type=Path)

    back = commands.add_parser("restore", help="unpack a backup into a new folder")
    back.add_argument("archive", type=Path)
    back.add_argument("--to", required=True, type=Path, help="a new or empty folder")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Exit code 0: fine. 1: failed. 2: wrong arguments. 3: saved, but some files were skipped."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "run":
            excludes = (() if args.include_all else DEFAULT_EXCLUDES) + tuple(args.exclude)
            result = create(args.sources, args.to, keep=args.keep, excludes=excludes)
            print(f"Saved and checked {result.files} files in {result.archive} ({_size(result.size)}).")
            if result.removed:
                print(f"Removed {len(result.removed)} old backup(s).")
            for item in result.skipped:
                print(f"Skipped {item}", file=sys.stderr)
            return 3 if result.skipped else 0
        if args.command == "list":
            backups = list_backups(args.folder)
            for path in backups:
                print(f"{path.name}  {_size(path.stat().st_size)}")
            if not backups:
                print("No backups here.")
            return 0
        if args.command == "verify":
            problems = verify(args.archive)
            print("\n".join(problems) if problems else "Every file is intact.")
            return 1 if problems else 0
        print(f"Restored {restore(args.archive, args.to)} files to {args.to}.")
        return 0
    except (BackupError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
