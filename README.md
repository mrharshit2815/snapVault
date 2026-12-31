# snapvault-cli

Offline-first local media retention CLI (no external dependencies).

## What it does
- Tracks snapshot size, growth delta, archive size, and disk free space in `snapshots.json`.
- Protects files matching `keep_prefix` (default `KEEP_`) or listed in `keep_list.txt`.
- Runs in `--dry-run` mode by default; moves aged files into `archive/` only with `--apply`.
- Appends per-file audit/error lines to `cleanup.log`.

## Out of scope
- Accessing or auto-deleting third-party app private caches, chats, or sent snaps.

## Usage
```bash
python snapvault.py              # dry-run preview + snapshot
python snapvault.py --scan-only  # snapshot only
python snapvault.py --apply      # move eligible files to archive
```
