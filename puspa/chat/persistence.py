"""Chat persistence: conversations + messages, owner-scoped (SQLite).

Design (ChatGPT Part 3-4):

- One row per conversation and per message in a local SQLite file
  (WAL). Messages carry a per-conversation monotonic ``seq`` so
  history order survives identical timestamps and pagination is
  stable (``after_seq`` / ``before_seq`` cursors, newest-page reads
  for the UI, oldest-first inside every page).
- Ownership is enforced on every call: another user's conversation
  reads as *not found*, never as someone else's chat (no existence
  leak across users).
- Roles are an allowlist (user/assistant/system/tool); content and
  JSON metadata are size-capped; metadata must be a JSON object.
  Deleting a conversation cascades to its messages.
- The clock is injectable for deterministic tests.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

__all__ = [
    "MAX_CONTENT_CHARS",
    "ROLES",
    "ChatError",
    "ChatNotFoundError",
    "ChatStore",
    "Conversation",
    "Message",
]

ROLES = ("user", "assistant", "system", "tool")
MAX_CONTENT_CHARS = 200_000
_MAX_METADATA_BYTES = 16_384
_MAX_TITLE_CHARS = 200


class ChatError(Exception):
    """A chat operation was refused (invalid input)."""


class ChatNotFoundError(ChatError):
    """Unknown conversation — or another user's (same answer)."""


@dataclass(frozen=True)
class Conversation:
    conversation_id: str
    user_id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0

    def to_dict(self) -> dict:
        return {
            "conversation_id": self.conversation_id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "message_count": self.message_count,
        }


@dataclass(frozen=True)
class Message:
    message_id: str
    conversation_id: str
    seq: int
    role: str
    content: str
    metadata: dict
    created_at: str

    def to_dict(self) -> dict:
        return {
            "message_id": self.message_id,
            "conversation_id": self.conversation_id,
            "seq": self.seq,
            "role": self.role,
            "content": self.content,
            "metadata": self.metadata,
            "created_at": self.created_at,
        }


class ChatStore:
    """Owner-scoped conversation/message store on one SQLite file."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(
                "CREATE TABLE IF NOT EXISTS chat_conversations ("
                " conversation_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
                " title TEXT NOT NULL, created_at TEXT NOT NULL,"
                " updated_at TEXT NOT NULL);"
                "CREATE INDEX IF NOT EXISTS chat_conversations_user"
                " ON chat_conversations(user_id, updated_at DESC);"
                "CREATE TABLE IF NOT EXISTS chat_messages ("
                " message_id TEXT PRIMARY KEY,"
                " conversation_id TEXT NOT NULL REFERENCES chat_conversations"
                "  (conversation_id) ON DELETE CASCADE,"
                " seq INTEGER NOT NULL, role TEXT NOT NULL,"
                " content TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}',"
                " created_at TEXT NOT NULL,"
                " UNIQUE (conversation_id, seq));"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> ChatStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()

    @staticmethod
    def _conversation(row: sqlite3.Row) -> Conversation:
        return Conversation(
            conversation_id=row["conversation_id"],
            user_id=row["user_id"],
            title=row["title"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            message_count=int(row["message_count"]) if "message_count" in set(row.keys()) else 0,
        )

    @staticmethod
    def _message(row: sqlite3.Row) -> Message:
        return Message(
            message_id=row["message_id"],
            conversation_id=row["conversation_id"],
            seq=int(row["seq"]),
            role=row["role"],
            content=row["content"],
            metadata=json.loads(row["metadata"]),
            created_at=row["created_at"],
        )

    def _owned(self, user_id: str, conversation_id: str) -> sqlite3.Row:
        row = self._conn.execute(
            "SELECT *, (SELECT COUNT(*) FROM chat_messages m"
            " WHERE m.conversation_id = c.conversation_id) AS message_count"
            " FROM chat_conversations c"
            " WHERE c.conversation_id=? AND c.user_id=?",
            (conversation_id, user_id),
        ).fetchone()
        if row is None:
            raise ChatNotFoundError("conversation not found")
        return row

    # -- conversations ----------------------------------------------
    def create_conversation(self, user_id: str, title: str = "") -> Conversation:
        if not user_id or not isinstance(user_id, str):
            raise ChatError("user_id is required")
        title = (title or "").strip()[:_MAX_TITLE_CHARS]
        now = self._now()
        conversation_id = uuid.uuid4().hex
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_conversations VALUES (?,?,?,?,?)",
                (conversation_id, user_id, title, now, now),
            )
            self._conn.commit()
            return self._conversation(self._owned(user_id, conversation_id))

    def get_conversation(self, user_id: str, conversation_id: str) -> Conversation:
        with self._lock:
            return self._conversation(self._owned(user_id, conversation_id))

    def list_conversations(self, user_id: str, *, limit: int = 50) -> list[Conversation]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM chat_messages m"
                " WHERE m.conversation_id = c.conversation_id) AS message_count"
                " FROM chat_conversations c WHERE c.user_id=?"
                " ORDER BY c.updated_at DESC, c.conversation_id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [self._conversation(row) for row in rows]

    def rename_conversation(self, user_id: str, conversation_id: str, title: str) -> Conversation:
        title = (title or "").strip()[:_MAX_TITLE_CHARS]
        with self._lock:
            self._owned(user_id, conversation_id)
            self._conn.execute(
                "UPDATE chat_conversations SET title=?, updated_at=?"
                " WHERE conversation_id=? AND user_id=?",
                (title, self._now(), conversation_id, user_id),
            )
            self._conn.commit()
            return self._conversation(self._owned(user_id, conversation_id))

    def delete_conversation(self, user_id: str, conversation_id: str) -> bool:
        with self._lock:
            self._owned(user_id, conversation_id)  # 404 for strangers too
            cursor = self._conn.execute(
                "DELETE FROM chat_conversations WHERE conversation_id=? AND user_id=?",
                (conversation_id, user_id),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # -- messages -----------------------------------------------------
    def append_message(
        self,
        user_id: str,
        conversation_id: str,
        *,
        role: str,
        content: str,
        metadata: dict | None = None,
    ) -> Message:
        if role not in ROLES:
            raise ChatError(f"role must be one of {ROLES}")
        if not isinstance(content, str) or not content.strip():
            raise ChatError("content must be a non-empty string")
        if len(content) > MAX_CONTENT_CHARS:
            raise ChatError(f"content exceeds {MAX_CONTENT_CHARS} characters")
        metadata = metadata or {}
        if not isinstance(metadata, dict):
            raise ChatError("metadata must be a JSON object")
        encoded = json.dumps(metadata, ensure_ascii=False)
        if len(encoded.encode()) > _MAX_METADATA_BYTES:
            raise ChatError("metadata is too large")
        now = self._now()
        message_id = uuid.uuid4().hex
        with self._lock:
            self._owned(user_id, conversation_id)
            seq = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM chat_messages"
                " WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()["next_seq"]
            self._conn.execute(
                "INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)",
                (message_id, conversation_id, seq, role, content, encoded, now),
            )
            self._conn.execute(
                "UPDATE chat_conversations SET updated_at=? WHERE conversation_id=?",
                (now, conversation_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM chat_messages WHERE message_id=?", (message_id,)
            ).fetchone()
        return self._message(row)

    def get_messages(
        self,
        user_id: str,
        conversation_id: str,
        *,
        limit: int = 100,
        after_seq: int | None = None,
        before_seq: int | None = None,
    ) -> list[Message]:
        """One page, oldest-first inside the page.

        Default: the newest ``limit`` messages. ``after_seq`` pages
        forward (sync), ``before_seq`` pages backward (scroll-up).
        """
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            self._owned(user_id, conversation_id)
            if after_seq is not None:
                rows = self._conn.execute(
                    "SELECT * FROM chat_messages WHERE conversation_id=? AND seq>?"
                    " ORDER BY seq ASC LIMIT ?",
                    (conversation_id, after_seq, limit),
                ).fetchall()
                return [self._message(row) for row in rows]
            if before_seq is not None:
                rows = self._conn.execute(
                    "SELECT * FROM chat_messages WHERE conversation_id=? AND seq<?"
                    " ORDER BY seq DESC LIMIT ?",
                    (conversation_id, before_seq, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM chat_messages WHERE conversation_id=? ORDER BY seq DESC LIMIT ?",
                    (conversation_id, limit),
                ).fetchall()
        return [self._message(row) for row in reversed(rows)]

    def search_messages(self, user_id: str, query: str, *, limit: int = 50) -> list[Message]:
        """Substring search across the user's own conversations only."""
        query = (query or "").strip()
        if not query:
            return []
        limit = max(1, min(int(limit), 500))
        pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT m.* FROM chat_messages m"
                " JOIN chat_conversations c ON c.conversation_id = m.conversation_id"
                " WHERE c.user_id=? AND m.content LIKE ? ESCAPE '\\'"
                " ORDER BY m.created_at DESC, m.seq DESC LIMIT ?",
                (user_id, pattern, limit),
            ).fetchall()
        return [self._message(row) for row in rows]
