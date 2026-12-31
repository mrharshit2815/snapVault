import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run_test() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        exports = root / "sample_exports"
        archive = root / "archive"
        exports.mkdir()

        old_file = exports / "old_export.mp4"
        keep_prefix_file = exports / "KEEP_memory.mp4"
        keep_list_file_target = exports / "important_trip_video.mp4"
        partial_file = exports / "downloading.part"
        fresh_file = exports / "today_export.mp4"

        for f in (old_file, keep_prefix_file, keep_list_file_target, partial_file, fresh_file):
            f.write_bytes(b"sample-data")

        old_ts = time.time() - (10 * 86400)
        for f in (old_file, keep_prefix_file, keep_list_file_target, partial_file):
            os.utime(f, (old_ts, old_ts))

        keep_txt = root / "keep_list.txt"
        keep_txt.write_text("important_trip_video.mp4\n", encoding="utf-8")

        policy_path = root / "policy.json"
        policy = {
            "allowlist_dirs": [str(exports)],
            "archive_dir": str(archive),
            "snapshots_file": str(root / "snapshots.json"),
            "log_file": str(root / "cleanup.log"),
            "keep_list_file": str(keep_txt),
            "keep_prefix": "KEEP_",
            "max_age_days": 7,
            "exclude_extensions": [".part", ".crdownload"],
        }
        policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")

        snapvault_path = Path(__file__).resolve().parent / "snapvault.py"

        dry = subprocess.run(
            [sys.executable, str(snapvault_path), "--policy", str(policy_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "DRY-RUN" in dry.stdout
        assert old_file.exists()

        applied = subprocess.run(
            [sys.executable, str(snapvault_path), "--policy", str(policy_path), "--apply"],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "Summary: 1 moved, 0 errors." in applied.stdout
        assert not old_file.exists()
        assert (archive / "sample_exports" / "old_export.mp4").exists()
        assert keep_prefix_file.exists()
        assert keep_list_file_target.exists()
        assert partial_file.exists()
        assert fresh_file.exists()
        print("ALL CHECKS PASSED")


if __name__ == "__main__":
    run_test()
