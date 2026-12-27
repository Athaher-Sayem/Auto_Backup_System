# Auto Backup

Back up folders, prove that the copy is good, and get the files back. Works on Windows and Linux.

[![CI](https://github.com/Athaher-Sayem/Auto_Backup_System/actions/workflows/ci.yml/badge.svg)](https://github.com/Athaher-Sayem/Auto_Backup_System/actions/workflows/ci.yml)

## How it fits together

```mermaid
flowchart TD
    F[Folders] --> R[autobackup run]
    R --> A[New .tar.gz with checksums]
    A --> V{Every file reads back the same?}
    V -->|no| E[Error, old backups stay]
    V -->|yes| K[Keep the newest 20]
    K --> S[autobackup restore]
    S --> N{Folder empty and paths safe?}
    N -->|yes| O[Files are back]
    N -->|no| X[Refused]
```

## Use it

Needs Python 3.12. It uses nothing outside the standard library.

```bash
pip install git+https://github.com/Athaher-Sayem/Auto_Backup_System.git

autobackup run ~/Documents ~/Pictures --to /media/usb/backups
autobackup list /media/usb/backups
autobackup verify /media/usb/backups/backup_2026-12-27_20-00-00.tar.gz
autobackup restore /media/usb/backups/backup_2026-12-27_20-00-00.tar.gz --to ~/restored
```

`run` keeps the newest 20 backups. Change that with `--keep`. It skips temporary files, `.git` and `node_modules` unless you add `--include-all`.

### Every day, by itself

- **Linux:** run `crontab -e` and add `0 20 * * * autobackup run ~/Documents --to /media/usb/backups`
- **Windows:** `schtasks /create /tn AutoBackup /sc daily /st 20:00 /tr "autobackup run C:\Users\me\Documents --to D:\backups"`

Exit codes: 0 fine, 1 failed, 2 wrong arguments, 3 saved but some files could not be read.

## What it promises

- **Every backup is complete.** Any single file is enough to restore everything.
- **Every backup is checked.** After writing, all files are read back and compared with their SHA-256 checksums. Old backups are deleted only after that.
- **A missing drive is an error,** not an empty backup.
- **Restoring never overwrites.** It needs an empty folder, and it refuses archives that try to write outside it.

## Good to know

- Each backup is a full copy, so it needs space: 20 backups of 1 GB can take 20 GB.
- Backups are not encrypted. Do not put them in a public place, such as a public GitHub repository.
- A file that is being changed during the backup can be saved half old and half new. Close databases first.
- Links are saved as links. A backup with links that lead outside its folders is refused on restore.

## What I learned

My first version, in [`legacy/`](legacy), had an "incremental" mode that saved only changed files. It also deleted the oldest backups. Together, these two features deleted the only complete copy. Each feature worked alone, and a restore test would have found the problem in a minute. That test now runs on every change.

`legacy/` also holds the original desktop app and Bash scripts for Linux Mint. They are kept for reference and are not maintained.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

## Licence

[MIT](LICENSE).
