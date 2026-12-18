"""Backup/restore SQLite nyata (P0 18 Dec 2026): online backup API,
integrity_check, restore teruji round-trip."""

from __future__ import annotations

import sqlite3

import pytest

from puspa.backup.ports import BackupError, create_backup, restore_backup


def _seed(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('halo')")
    conn.commit()
    conn.close()


def test_sqlite_backup_and_restore_round_trip(tmp_path):
    db = tmp_path / "puspa.db"
    _seed(db)
    result = create_backup(dsn=str(db), backup_dir=str(tmp_path / "backups"))
    assert result["format"] == "sqlite"
    assert result["size_bytes"] > 0

    restored = tmp_path / "restored.db"
    out = restore_backup(result["path"], dsn=str(restored))
    assert out["format"] == "sqlite"
    conn = sqlite3.connect(restored)
    assert conn.execute("SELECT v FROM t").fetchone()[0] == "halo"
    conn.close()


def test_restore_rejects_missing_backup(tmp_path):
    with pytest.raises(BackupError):
        restore_backup(str(tmp_path / "tidak-ada.db"), dsn=str(tmp_path / "x.db"))
