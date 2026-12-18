"""Lapisan persistensi (SQLite) + migrasi berversi + ekspor/impor snapshot.

Catatan jujur: implementasi ini SQLite. Skema dibuat dengan SQL standar sehingga portabel ke
Postgres (ganti BLOB->BYTEA, REAL->DOUBLE PRECISION, tambah pgvector bila perlu), tetapi adapter
Postgres BELUM ditulis di sini. Persisten sungguhan hanya terjadi bila `path` menunjuk ke volume
yang bertahan antar deploy (persistent disk / volume), bukan disk ephemeral.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence

from .util import now

log = logging.getLogger("puspa.db")

MIGRATIONS: List[tuple] = [
    (
        1,
        "skema awal",
        """
        CREATE TABLE chats (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT, project_id TEXT,
            created_at REAL NOT NULL, updated_at REAL NOT NULL, meta TEXT
        );
        CREATE INDEX idx_chats_user ON chats(user_id, updated_at DESC);

        CREATE TABLE messages (
            id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, user_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT, created_at REAL NOT NULL
        );
        CREATE INDEX idx_messages_chat ON messages(chat_id, created_at);

        CREATE TABLE memories (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
            kind TEXT NOT NULL, scope TEXT NOT NULL, scope_id TEXT NOT NULL DEFAULT '',
            subject TEXT, value TEXT, content TEXT NOT NULL, content_hash TEXT NOT NULL,
            source TEXT NOT NULL, source_ref TEXT,
            confidence REAL NOT NULL, importance REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            version INTEGER NOT NULL DEFAULT 1,
            supersedes_id TEXT, conflict_with TEXT, consolidated_into TEXT,
            evidence_count INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL, updated_at REAL NOT NULL,
            last_accessed_at REAL, access_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_mem_user_status ON memories(user_id, status, kind);
        CREATE INDEX idx_mem_scope ON memories(user_id, scope, scope_id, status);
        CREATE INDEX idx_mem_subject ON memories(user_id, subject, status);
        CREATE INDEX idx_mem_hash ON memories(user_id, content_hash, status);

        CREATE TABLE memory_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, memory_id TEXT NOT NULL,
            version INTEGER NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
            changed_by TEXT NOT NULL, reason TEXT, at REAL NOT NULL
        );
        CREATE INDEX idx_memhist ON memory_history(memory_id, version);

        CREATE TABLE memory_embeddings (
            memory_id TEXT PRIMARY KEY, model TEXT NOT NULL, dim INTEGER NOT NULL,
            vec BLOB NOT NULL, created_at REAL NOT NULL
        );

        CREATE TABLE graph_nodes (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, label TEXT NOT NULL,
            norm TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'entity',
            created_at REAL NOT NULL, UNIQUE(user_id, norm, type)
        );
        CREATE INDEX idx_gnodes_user ON graph_nodes(user_id, norm);

        CREATE TABLE graph_edges (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
            src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0, memory_id TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at REAL NOT NULL, updated_at REAL NOT NULL
        );
        CREATE INDEX idx_gedges_src ON graph_edges(user_id, src, status);
        CREATE INDEX idx_gedges_dst ON graph_edges(user_id, dst, status);
        CREATE INDEX idx_gedges_mem ON graph_edges(memory_id);

        CREATE TABLE memory_nodes (
            memory_id TEXT NOT NULL, node_id TEXT NOT NULL, PRIMARY KEY(memory_id, node_id)
        );
        CREATE INDEX idx_memnodes_node ON memory_nodes(node_id);

        CREATE TABLE tool_registry (
            name TEXT PRIMARY KEY, capability TEXT NOT NULL, spec TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL
        );

        CREATE TABLE runs (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, chat_id TEXT,
            input TEXT NOT NULL, mode TEXT, status TEXT, classification TEXT,
            confidence REAL, revisions INTEGER DEFAULT 0, verified INTEGER DEFAULT 0,
            latency_ms INTEGER, tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0,
            started_at REAL NOT NULL, finished_at REAL
        );
        CREATE INDEX idx_runs_user ON runs(user_id, started_at DESC);

        CREATE TABLE run_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, seq INTEGER NOT NULL,
            kind TEXT NOT NULL, name TEXT, status TEXT, detail TEXT,
            latency_ms INTEGER, at REAL NOT NULL
        );
        CREATE INDEX idx_runsteps ON run_steps(run_id, seq);

        CREATE TABLE approvals (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, chat_id TEXT, run_id TEXT,
            tool TEXT NOT NULL, capability TEXT, args TEXT NOT NULL, summary TEXT,
            risk TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at REAL NOT NULL, expires_at REAL NOT NULL, decided_at REAL,
            decided_by TEXT, result TEXT
        );
        CREATE INDEX idx_appr_user ON approvals(user_id, status, created_at DESC);

        CREATE TABLE config (
            user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
            updated_at REAL NOT NULL, PRIMARY KEY(user_id, key)
        );
        """,
    ),
]


class Database:
    def __init__(self, path: str = ":memory:", busy_timeout_ms: int = 5000) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        self._conn.execute("PRAGMA foreign_keys=ON")
        if path != ":memory:":
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.DatabaseError as exc:  # pragma: no cover
                log.warning("tidak bisa set WAL: %s", exc)
        self.migrate()

    # ---- migrasi ----
    def migrate(self) -> int:
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version INTEGER PRIMARY KEY, name TEXT, applied_at REAL)"
            )
            row = self._conn.execute("SELECT COALESCE(MAX(version),0) AS v FROM schema_migrations").fetchone()
            current = int(row["v"])
            for version, name, sql in MIGRATIONS:
                if version <= current:
                    continue
                log.info("menerapkan migrasi %s: %s", version, name)
                try:
                    self._conn.execute("BEGIN")
                    for stmt in _split_sql(sql):
                        self._conn.execute(stmt)
                    self._conn.execute(
                        "INSERT INTO schema_migrations(version,name,applied_at) VALUES (?,?,?)",
                        (version, name, now()),
                    )
                    self._conn.execute("COMMIT")
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise
                current = version
            return current

    def schema_version(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COALESCE(MAX(version),0) AS v FROM schema_migrations").fetchone()["v"])

    # ---- akses ----
    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: Sequence[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def one(self, sql: str, params: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- ekspor/impor untuk migrasi dari disk sementara ----
    EXPORT_TABLES = (
        "chats", "messages", "memories", "memory_history", "memory_embeddings",
        "graph_nodes", "graph_edges", "memory_nodes", "approvals", "config",
    )

    def export_snapshot(self, user_id: Optional[str] = None) -> Dict[str, Any]:
        """Ekspor data user (tanpa rahasia: config bernilai rahasia tidak pernah disimpan)."""
        snap: Dict[str, Any] = {"schema_version": self.schema_version(), "exported_at": now(), "tables": {}}
        for table in self.EXPORT_TABLES:
            rows = self.query(f"SELECT * FROM {table}")
            out = []
            for r in rows:
                d = dict(r)
                if user_id is not None and "user_id" in d and d["user_id"] != user_id:
                    continue
                if "vec" in d and isinstance(d["vec"], (bytes, bytearray)):
                    d["vec"] = d["vec"].hex()
                out.append(d)
            snap["tables"][table] = out
        return snap

    def import_snapshot(self, snap: Dict[str, Any]) -> Dict[str, int]:
        """Impor idempoten (INSERT OR IGNORE): aman diulang saat migrasi bertahap."""
        counts: Dict[str, int] = {}
        with self.tx() as conn:
            for table, rows in snap.get("tables", {}).items():
                if table not in self.EXPORT_TABLES:
                    continue
                n = 0
                for d in rows:
                    d = dict(d)
                    if "vec" in d and isinstance(d["vec"], str):
                        d["vec"] = bytes.fromhex(d["vec"])
                    if table in ("memory_history",):
                        d.pop("id", None)
                    cols = list(d.keys())
                    sql = f"INSERT OR IGNORE INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})"
                    cur = conn.execute(sql, [d[c] for c in cols])
                    n += cur.rowcount if cur.rowcount > 0 else 0
                counts[table] = n
        return counts


def _split_sql(script: str) -> List[str]:
    return [s.strip() for s in script.split(";") if s.strip()]
