"""Chat memory wiring: mandatory turn commit + hybrid recall for the PWA.

The PWA chat path does not run through ``TurnLoop``, so the
mandatory write-through is wired here instead, in one place the
chat wrapper calls for every finished turn:

- :func:`commit_chat_turn` commits the turn through
  ``make_turn_committer`` — conservative extraction from the user's
  message plus the reply as outcome, ledger + durable memory in
  one transaction, failed writes queued for retry (dead after the
  cap), committed items held in durable working memory. It raises
  on failure; the caller turns that into a failed turn, never a
  success reply whose memory did not land.
- :func:`hybrid_memory_facts` reads memory for the model context
  through ``puspa.memory.hybrid.hybrid_retrieve`` (SQL + FTS +
  vector/pgvector + graph + rerank, safe fallback per signal) and
  shapes results as the ``{"category", "text"}`` rows the chat
  prompt already consumes.

Demo/showcase turns never reach here: the caller skips them, since
showcase data is labelled simulation, not the user's memory. A
non-UUID user id has no memory-owner shape the fact tables accept,
so the commit reports ``committed: False`` with the reason instead
of pretending; real private-instance users are UUIDs.
"""

from __future__ import annotations

import uuid
from typing import Any

__all__ = ["commit_chat_turn", "hybrid_memory_facts", "is_memory_user"]


def is_memory_user(user_id: Any) -> bool:
    """True when ``user_id`` can own memory rows (a UUID string)."""
    try:
        uuid.UUID(str(user_id))
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def commit_chat_turn(
    dsn: str | None,
    user_id: Any,
    user_text: str,
    reply_text: str,
    *,
    agent_id: str = "puspa",
) -> dict:
    """Commit one finished chat turn; raise when the write fails.

    Returns the committer result, or ``{"committed": False,
    "reason": ...}`` for an empty reply or a non-UUID user. A
    failed durable write raises ``CommitTurnError`` (queued for
    retry by the committer), so the chat turn cannot report
    completed without its memory.
    """
    if not isinstance(reply_text, str) or not reply_text.strip():
        return {"committed": False, "reason": "empty reply, nothing to commit"}
    if not is_memory_user(user_id):
        return {"committed": False, "reason": "non-UUID user id has no memory owner"}
    from puspa.memory.commit_turn import make_turn_committer

    committer = make_turn_committer(dsn)
    return committer(
        user_id=str(user_id),
        task_id=f"chat-{uuid.uuid4().hex[:12]}",
        agent_id=agent_id,
        reply_text=reply_text,
        history=[{"sender": "users", "text": user_text or ""}],
    )


def hybrid_memory_facts(
    dsn: str | None,
    user_id: Any,
    query: str,
    *,
    limit: int = 5,
) -> list[dict]:
    """Relevant memory rows for ``query`` as ``{"category", "text"}``.

    Hybrid retrieval over facts, episodes and durable working
    memory. An empty query returns the live working-memory slots
    plus newest facts through the same path with a neutral query
    is wrong, so empty means: working slots only, strongest first.
    Any storage problem degrades inside the retriever; a total
    failure here returns an empty list, never invented facts.
    """
    if not is_memory_user(user_id):
        return []
    try:
        from puspa.memory.hybrid import hybrid_retrieve

        if query and query.strip():
            outcome = hybrid_retrieve(str(user_id), query, dsn=dsn, limit=limit)
            return [
                {
                    "category": str(result.get("key") or result.get("kind") or "Fakta")[:120],
                    "text": str(result.get("text") or "")[:2000],
                }
                for result in outcome["results"]
                if result.get("text")
            ]
        from puspa.memory.persistent_working import PersistentWorkingMemory

        slots = PersistentWorkingMemory(str(user_id), dsn=dsn).snapshot_for_turn()
        return [
            {"category": str(slot["key"])[:120], "text": str(slot["content"])[:2000]}
            for slot in slots[:limit]
        ]
    except Exception:
        return []
