"""scripts/backup_db.py: dated copy, readable, keeps only the newest 14. Temp dirs only."""
import sqlite3
import sys
from datetime import date, timedelta

from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import backup_db  # noqa: E402


def make_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (42)")
    conn.commit()
    conn.close()


def test_backup_copies_db_with_date(tmp_path):
    db = tmp_path / "rajni_real.db"
    make_db(db)
    out = backup_db.backup(str(db), str(tmp_path / "backups"), today=date(2026, 11, 28))
    assert out.endswith("rajni_real-2026-11-28.db")
    conn = sqlite3.connect(out)
    assert conn.execute("SELECT x FROM t").fetchone() == (42,)
    conn.close()


def test_keeps_only_newest_14(tmp_path):
    db = tmp_path / "rajni_real.db"
    make_db(db)
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "notes.txt").write_text("not a backup")  # unrelated files are left alone
    start = date(2026, 1, 1)
    for i in range(20):
        backup_db.backup(str(db), str(backups), today=start + timedelta(days=i))
    files = sorted(p.name for p in backups.glob("rajni_real-*.db"))
    assert len(files) == 14
    assert files[0] == f"rajni_real-{(start + timedelta(days=6)).isoformat()}.db"
    assert files[-1] == f"rajni_real-{(start + timedelta(days=19)).isoformat()}.db"
    assert (backups / "notes.txt").exists()
    assert not list(backups.glob("*.tmp"))
