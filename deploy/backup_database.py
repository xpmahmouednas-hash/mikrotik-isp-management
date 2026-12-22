"""Create a consistent SQLite backup and retain the latest 14 days."""
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path


database = Path(os.environ["HOTSPOT_DB_PATH"])
backup_dir = Path(os.environ["HOTSPOT_BACKUP_DIR"])
backup_dir.mkdir(parents=True, exist_ok=True)

timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
backup_path = backup_dir / f"hotspot-{timestamp}.db"

with sqlite3.connect(database) as source, sqlite3.connect(backup_path) as target:
    source.backup(target)
    result = target.execute("PRAGMA integrity_check").fetchone()
    if result is None or result[0] != "ok":
        backup_path.unlink(missing_ok=True)
        raise RuntimeError(f"SQLite backup integrity check failed: {result}")

backup_path.chmod(0o600)
cutoff = datetime.now(timezone.utc) - timedelta(days=14)
for old_backup in backup_dir.glob("hotspot-*.db"):
    if old_backup == backup_path or not old_backup.is_file():
        continue
    modified = datetime.fromtimestamp(old_backup.stat().st_mtime, timezone.utc)
    if modified < cutoff:
        old_backup.unlink()

print(f"Verified backup created: {backup_path}")
