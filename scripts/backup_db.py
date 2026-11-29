"""Daily backup of the SQLite database.

Copies the database (the ``DATABASE`` path from ``.env``) to
``backups/<name>-YYYY-MM-DD.db`` and keeps only the newest 14 backups. Running it twice
on one day just refreshes that day's file. Meant to run as a PythonAnywhere scheduled
task (see the README).

Uses SQLite's own backup API instead of a plain file copy, so the copy is consistent
even if the dashboard is writing to the database at that moment.

Usage::

    python scripts/backup_db.py
"""
import os
import sqlite3
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pos_system as pos  # noqa: E402  (loads .env, resolves DB_NAME)

KEEP = 14
BACKUP_DIR = os.path.join(pos.BASE_DIR, "backups")


def backup(db_path, backup_dir, keep=KEEP, today=None):
    """Write today's backup and delete all but the newest ``keep``.

    The copy is written to a ``.tmp`` file and renamed, so a failed run never leaves a
    half-written backup. Only files named ``<db name>-*.db`` are pruned; anything else in
    the folder is left alone.

    Args:
        db_path (str): Database to copy.
        backup_dir (str): Folder for backups (created if missing).
        keep (int): How many backups to keep.
        today (datetime.date, optional): Date for the file name. Defaults to today.

    Returns:
        str: Path of the new backup.

    Raises:
        FileNotFoundError: If ``db_path`` doesn't exist.

    Example:
        .. code-block:: python

            backup("rajni_real.db", "backups")   # -> 'backups/rajni_real-2026-11-28.db'
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"No database at {db_path}")
    os.makedirs(backup_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(db_path))[0]
    target = os.path.join(backup_dir, f"{stem}-{(today or date.today()).isoformat()}.db")

    tmp = target + ".tmp"  # write then rename: a failed run never leaves a half-written backup
    src, dst = sqlite3.connect(db_path), sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.replace(tmp, target)

    # ISO dates sort correctly as text, so the oldest files come first.
    mine = sorted(f for f in os.listdir(backup_dir)
                  if f.startswith(stem + "-") and f.endswith(".db"))
    for old in mine[:-keep]:
        os.remove(os.path.join(backup_dir, old))
    return target


if __name__ == "__main__":
    path = backup(pos.DB_NAME, BACKUP_DIR)
    print(f"Backed up {pos.DB_NAME} -> {path}")
