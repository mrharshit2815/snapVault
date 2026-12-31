import argparse
import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path


def load_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Policy JSON must be an object.")
    return data


def normalize_key(path_str: str, case_sensitive: bool) -> str:
    norm = Path(path_str).as_posix().lstrip("./")
    return norm if case_sensitive else norm.lower()


def load_keep_list(path: Path, case_sensitive: bool) -> set[str]:
    if not path.exists():
        return set()
    items = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        items.add(normalize_key(cleaned, case_sensitive))
    return items


def is_protected(
    file_path: Path,
    base_dir: Path,
    keep_items: set[str],
    keep_prefix: str,
    case_sensitive: bool,
) -> bool:
    name = file_path.name if case_sensitive else file_path.name.lower()
    prefix = keep_prefix if case_sensitive else keep_prefix.lower()
    if prefix and name.startswith(prefix):
        return True

    keys = {
        normalize_key(file_path.name, case_sensitive),
        normalize_key(str(file_path.relative_to(base_dir)), case_sensitive),
        normalize_key(str(file_path), case_sensitive),
    }
    return bool(keys & keep_items)


def dir_size_bytes(root: Path, skip_symlinks: bool = True) -> tuple[int, int, list[tuple[int, str]]]:
    total_bytes = 0
    file_count = 0
    entries: list[tuple[int, str]] = []

    if not root.exists():
        return 0, 0, []

    for p in root.rglob("*"):
        if skip_symlinks and p.is_symlink():
            continue
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        total_bytes += size
        file_count += 1
        entries.append((size, str(p)))

    return total_bytes, file_count, entries


def scan_dirs(policy: dict, skip_symlinks: bool) -> tuple[int, int, list[tuple[int, str]]]:
    allowlist = policy.get("allowlist_dirs") or []
    total_bytes = 0
    file_count = 0
    all_entries: list[tuple[int, str]] = []

    for raw_dir in allowlist:
        size, count, entries = dir_size_bytes(Path(raw_dir), skip_symlinks=skip_symlinks)
        total_bytes += size
        file_count += count
        all_entries.extend(entries)

    all_entries.sort(key=lambda item: item[0], reverse=True)
    return total_bytes, file_count, all_entries[:10]


def record_snapshot(policy: dict, total_bytes: int, file_count: int, skip_symlinks: bool) -> None:
    snap_path = Path(policy.get("snapshots_file", "./snapshots.json"))
    history = []
    if snap_path.exists():
        try:
            loaded = json.loads(snap_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                history = loaded
        except json.JSONDecodeError:
            backup = snap_path.with_suffix(".corrupt.json")
            shutil.copy2(snap_path, backup)
            print(f"Warning: corrupt snapshots.json backed up to {backup}")
            history = []

    prev_bytes = history[-1].get("total_bytes", 0) if history else None
    delta_bytes = (total_bytes - prev_bytes) if prev_bytes is not None else 0

    archive_root = Path(policy.get("archive_dir", "./archive"))
    archive_bytes, archive_files, _ = dir_size_bytes(archive_root, skip_symlinks=skip_symlinks)

    allowlist = policy.get("allowlist_dirs") or []
    anchor = Path(allowlist[0]) if allowlist else Path(".")
    disk_target = anchor if anchor.exists() else Path(".")
    usage = shutil.disk_usage(disk_target)

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_bytes": total_bytes,
        "file_count": file_count,
        "delta_bytes_from_prev": delta_bytes,
        "archive_bytes": archive_bytes,
        "archive_files": archive_files,
        "disk_free_bytes": usage.free,
    }
    history.append(entry)
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = snap_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(history, indent=2), encoding="utf-8")
    tmp_path.replace(snap_path)

    print(
        f"Snapshot: {total_bytes / (1024 * 1024):.2f} MB ({file_count} files) | "
        f"Delta: {delta_bytes / (1024 * 1024):+.2f} MB | "
        f"Archive: {archive_bytes / (1024 * 1024):.2f} MB | "
        f"Free: {usage.free / (1024**3):.2f} GB"
    )


def reserve_dest(dest: Path, reserved: set[Path]) -> Path:
    candidate = dest
    counter = 1
    while candidate.exists() or candidate in reserved:
        candidate = dest.parent / f"{dest.stem}__{counter}{dest.suffix}"
        counter += 1
    reserved.add(candidate)
    return candidate


def append_log(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(message + "\n")
        fh.flush()


def run_archive(policy: dict, apply_changes: bool, skip_symlinks: bool) -> None:
    allowlist = policy.get("allowlist_dirs") or []
    if not allowlist:
        print("No allowlist_dirs configured in policy.json; skipping archive.")
        return

    case_sensitive = bool(policy.get("keep_case_sensitive", False))
    archive_root = Path(policy.get("archive_dir", "./archive")).resolve()
    keep_items = load_keep_list(Path(policy.get("keep_list_file", "./keep_list.txt")), case_sensitive)
    keep_prefix = policy.get("keep_prefix", "KEEP_")
    max_age_sec = max(0, int(policy.get("max_age_days", 7))) * 86400
    excluded_exts = {ext.lower() for ext in (policy.get("exclude_extensions") or [])}
    log_path = Path(policy.get("log_file", "./cleanup.log"))

    now = time.time()
    candidates: list[tuple[Path, Path, int]] = []

    for raw_dir in allowlist:
        base_dir = Path(raw_dir)
        if not base_dir.exists():
            print(f"Skip missing dir: {base_dir}")
            continue
        if base_dir.resolve() == archive_root or archive_root in base_dir.resolve().parents:
            print(f"Skip overlapping archive dir inside allowlist: {base_dir}")
            continue

        for p in base_dir.rglob("*"):
            if skip_symlinks and p.is_symlink():
                continue
            if not p.is_file():
                continue
            if p.suffix.lower() in excluded_exts:
                continue
            if is_protected(p, base_dir, keep_items, keep_prefix, case_sensitive):
                continue
            try:
                stat = p.stat()
            except OSError:
                continue
            if (now - stat.st_mtime) >= max_age_sec:
                rel = p.relative_to(base_dir)
                dest = archive_root / base_dir.name / rel
                candidates.append((p, dest, stat.st_size))

    mode = "APPLY" if apply_changes else "DRY-RUN"
    print(f"[{mode}] Eligible files: {len(candidates)}")
    if not candidates:
        return

    reserved: set[Path] = set()
    moved = 0
    errors = 0

    for src, dest, size in candidates:
        final_dest = reserve_dest(dest, reserved)
        if not apply_changes:
            print(f"WOULD MOVE ({size} bytes): {src} -> {final_dest}")
            continue

        try:
            final_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(final_dest))
        except OSError as exc:
            errors += 1
            ts = datetime.now(timezone.utc).isoformat()
            append_log(log_path, f"{ts} | ERROR | {size}B | {src} -> {final_dest} | {exc}")
            print(f"ERROR moving {src}: {exc}")
            continue

        moved += 1
        ts = datetime.now(timezone.utc).isoformat()
        append_log(log_path, f"{ts} | MOVED | {size}B | {src} -> {final_dest}")
        print(f"MOVED: {src} -> {final_dest}")

    if apply_changes:
        print(f"Summary: {moved} moved, {errors} errors.")


def main() -> None:
    parser = argparse.ArgumentParser(description="SnapVault CLI - local media retention")
    parser.add_argument("--policy", default="policy.json", help="Path to policy.json")
    parser.add_argument("--scan-only", action="store_true", help="Only record snapshot and top files")
    parser.add_argument("--apply", action="store_true", help="Actually move files to archive (default is dry-run)")
    parser.add_argument("--include-symlinks", action="store_true", help="Allow scanning/moving symlinks")
    args = parser.parse_args()

    skip_symlinks = not args.include_symlinks
    policy = load_json(Path(args.policy))
    total_bytes, file_count, largest = scan_dirs(policy, skip_symlinks=skip_symlinks)
    record_snapshot(policy, total_bytes, file_count, skip_symlinks=skip_symlinks)

    print("Top files:")
    for size, path in largest:
        print(f"  {size / (1024 * 1024):7.2f} MB  {path}")

    if not args.scan_only:
        run_archive(policy, apply_changes=args.apply, skip_symlinks=skip_symlinks)


if __name__ == "__main__":
    main()
