"""Durable working memory: the short-term store that survives restart.

``puspa.memory.working.WorkingMemory`` holds the brain's few live
slots in RAM: bounded capacity, attention-weighted decay, rehearsal,
promotion to long-term facts. A restart used to forget all of it.
This module is the durable wrapper around that same store: slots
live in the ``working_memory_items`` table (migration 0051), one row
per held item per (user, agent), so a new process hydrates exactly
what the old one was holding and decay keeps running from the stored
``last_touched_at`` — restart is invisible to the memory rules.

Write-through, in plain words: every change (add, rehearse, drop,
sweep) rewrites the user's slot set in one transaction before the
call returns. Capacity is tiny (7 by default), so rewriting the set
is cheaper than tracking row diffs, and one transaction means the
table never holds half a change. A failed write reloads the
in-memory store from the table and raises: the caller sees the
failure and the store never pretends a change landed that did not.

Promotion keeps the existing path: rehearsal promotes through
``record_fact`` as an inferred proposal, never silently active. With
no ``fact_store``/``promoter`` given, the Postgres fact store on the
same DSN is the sink. A promotion that raises (for example a
non-UUID user id on Postgres, whose fact table keys users by UUID)
is reported as a refusal and the slot is kept, the same as a
trust-gate refusal — never a crash, never a silent drop.

What this module does NOT do: it does not decide what deserves a
slot (the caller passes key, content and attention), and it is not
long-term memory — decay still forgets unrehearsed items, durable
or not. Long-term is the fact store and the durable document.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from puspa.db import connect as _db_connect
from puspa.db import dict_row
from puspa.migrations import apply_migrations

from .facts import PostgresFactStore
from .schema import resolve_dsn
from .working import DEFAULT_CAPACITY, WorkingMemory

__all__ = [
    "ATTENTION_BY_CLASS",
    "PersistentWorkingMemory",
    "load_working_memory",
    "note_turn_items",
]

#: Migration that creates the durable slot table.
_WORKING_MIGRATION = "0051"

#: How strongly one committed turn item is held, by entry class.
#: Corrections are held hardest: the user fixed something on purpose.
ATTENTION_BY_CLASS = {
    "correction": 0.9,
    "commitment": 0.85,
    "preference": 0.8,
    "decision": 0.8,
    "fact": 0.7,
    "outcome": 0.5,
}


def _aware(value: Any) -> datetime:
    """A stored timestamp as an aware UTC datetime."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


class PersistentWorkingMemory:
    """One user's durable working-memory slots for one agent.

    Same surface as :class:`WorkingMemory` (``add``, ``rehearse``,
    ``live_items``, ``snapshot_for_turn``, ``get``, ``drop``,
    ``sweep``, ``len``), with every mutation written through to the
    ``working_memory_items`` table before it returns. ``dsn``
    resolves like the other memory stores (explicit, then env, then
    the default SQLite file); Postgres and SQLite share this code
    path through ``puspa.db``. ``ensure_schema`` applies migrations
    up to 0051 on first use, like the turn-commit retry queue does.
    """

    def __init__(
        self,
        user_id: str,
        *,
        dsn: str | None = None,
        agent_id: str = "puspa",
        capacity: int = DEFAULT_CAPACITY,
        fact_store: Any = None,
        promoter: Callable[[str, dict[str, Any], datetime], dict[str, Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
        ensure_schema: bool = True,
    ) -> None:
        if not isinstance(user_id, str) or not user_id:
            raise ValueError("user_id must be a non-empty string")
        if not isinstance(agent_id, str) or not agent_id:
            raise ValueError("agent_id must be a non-empty string")
        self.user_id = user_id
        self.agent_id = agent_id
        self.dsn = resolve_dsn(dsn)
        self.capacity = capacity
        self._clock = clock
        if ensure_schema:
            apply_migrations(self.dsn, target=_WORKING_MIGRATION)
        if fact_store is None and promoter is None:
            fact_store = PostgresFactStore(dsn=self.dsn)
        self._fact_store = fact_store
        self._promoter = self._guarded_promoter(promoter) if promoter is not None else None
        self._store = self._load()

    # -- loading and writing through --------------------------------

    def _connect(self):
        return _db_connect(self.dsn, row_factory=dict_row)

    def _guarded_promoter(self, promoter):
        """A promoter whose failure is a refusal, never a crash."""

        def guarded(user_id, item, now):
            try:
                return dict(promoter(user_id, item, now))
            except Exception as exc:  # slot kept, refusal visible
                return {"stored": False, "verdict": "error", "reasons": [str(exc)]}

        return guarded

    def _default_promoter(self):
        """Promotion through record_fact, failure as refusal."""
        from . import facts as facts_module

        def promote(user_id, item, now):
            try:
                return dict(
                    facts_module.record_fact(
                        user_id,
                        item["key"],
                        item["content"],
                        source="inferred",
                        store=self._fact_store,
                        now=now,
                        source_detail=(
                            f"promoted from working memory after {item['rehearsals']} rehearsals"
                        ),
                    )
                )
            except Exception as exc:  # slot kept, refusal visible
                return {"stored": False, "verdict": "error", "reasons": [str(exc)]}

        return promote

    def _load(self) -> WorkingMemory:
        """Hydrate the in-memory store from the durable rows."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT key, content, attention, rehearsals, promoted, "
                "created_at, last_touched_at FROM working_memory_items "
                "WHERE user_id = %s AND agent_id = %s "
                "ORDER BY last_touched_at ASC",
                (self.user_id, self.agent_id),
            )
            rows = cur.fetchall()
        items = [
            {
                "key": row["key"],
                "content": row["content"],
                "attention": float(row["attention"]),
                "rehearsals": int(row["rehearsals"]),
                "promoted": bool(row["promoted"]),
                "created_at": _aware(row["created_at"]),
                "last_touched_at": _aware(row["last_touched_at"]),
            }
            for row in rows
        ]
        return WorkingMemory.restore(
            self.user_id,
            items,
            capacity=self.capacity,
            promoter=self._promoter or self._default_promoter(),
            clock=self._clock,
        )

    def _persist(self, now: datetime | None = None) -> None:
        """Write the live slot set back in one transaction.

        On failure the in-memory store is reloaded from the table
        (so it matches what actually landed) and the error raises.
        """
        stamp = now or (self._clock() if self._clock else datetime.now(UTC))
        live = self._store.live_items(now=stamp)
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM working_memory_items WHERE user_id = %s AND agent_id = %s",
                        (self.user_id, self.agent_id),
                    )
                    for item in live:
                        cur.execute(
                            "INSERT INTO working_memory_items "
                            "(id, user_id, agent_id, key, content, attention, "
                            "rehearsals, promoted, created_at, last_touched_at) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (
                                str(uuid.uuid4()),
                                self.user_id,
                                self.agent_id,
                                item["key"],
                                item["content"],
                                float(item["attention"]),
                                int(item["rehearsals"]),
                                bool(item["promoted"]),
                                item["created_at"],
                                item["last_touched_at"],
                            ),
                        )
                conn.commit()
        except Exception:
            self._store = self._load()
            raise

    # -- the WorkingMemory surface, write-through --------------------

    def add(
        self,
        key: str,
        content: str,
        *,
        attention: float = 0.5,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Hold ``content`` under ``key``, durably, before returning."""
        result = self._store.add(key, content, attention=attention, now=now)
        self._persist(now)
        return result

    def rehearse(self, key: str, *, now: datetime | None = None) -> dict[str, Any]:
        """Rehearse one slot; promotion and decay persist too."""
        result = self._store.rehearse(key, now=now)
        self._persist(now)
        return result

    def live_items(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Live slots, strongest first; decayed slots are swept durably."""
        before = len(self._store)
        live = self._store.live_items(now=now)
        if len(self._store) != before:
            self._persist(now)
        return live

    def snapshot_for_turn(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """The working-memory read for one turn: live slots first."""
        return self.live_items(now=now)

    def get(self, key: str, *, now: datetime | None = None) -> dict[str, Any] | None:
        """One live slot as a plain dict, or None when forgotten."""
        before = len(self._store)
        item = self._store.get(key, now=now)
        if len(self._store) != before:
            self._persist(now)
        return item

    def drop(self, key: str) -> bool:
        """Forget one slot on purpose, durably."""
        dropped = self._store.drop(key)
        if dropped:
            self._persist()
        return dropped

    def sweep(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Drop every decayed slot, durably; return the forgotten."""
        forgotten = self._store.sweep(now=now)
        if forgotten:
            self._persist(now)
        return forgotten

    def __len__(self) -> int:
        return len(self._store)


def load_working_memory(user_id: str, **kwargs: Any) -> PersistentWorkingMemory:
    """Open one user's durable working memory (see the class)."""
    return PersistentWorkingMemory(user_id, **kwargs)


def note_turn_items(
    user_id: str,
    items: list[dict[str, Any]],
    *,
    dsn: str | None = None,
    agent_id: str = "puspa",
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Hold one committed turn's items in durable working memory.

    Each item dict carries ``entry_class``, ``key`` and ``text`` (the
    turn-commit shape). Attention comes from
    :data:`ATTENTION_BY_CLASS`; re-noting the same key refreshes the
    slot instead of duplicating it, so a retried turn is safe.
    Returns the live snapshot after the note.
    """
    memory = PersistentWorkingMemory(user_id, dsn=dsn, agent_id=agent_id)
    for item in items or []:
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        entry_class = str(item.get("entry_class") or "outcome")
        key = str(item.get("key") or f"{entry_class}:{text[:60]}")
        memory.add(
            key,
            text,
            attention=ATTENTION_BY_CLASS.get(entry_class, 0.5),
            now=now,
        )
    return memory.snapshot_for_turn(now=now)
