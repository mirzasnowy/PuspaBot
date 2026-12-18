"""Artifact service: persistent files, authorized download, checksum.

Design (ChatGPT Part 3-4):

- Bytes live on disk under ``<root>/blobs/<artifact_id>`` — the blob
  name is a server-generated UUID, never the user-supplied filename,
  so a hostile name (``../../etc/passwd``) cannot escape the root.
  Metadata (owner, name, media type, size, SHA-256) lives in
  ``<root>/artifacts.db`` (SQLite).
- Writes are atomic (temp file + fsync + ``os.replace``) and the
  SHA-256 recorded at write time is re-verified on every download;
  a corrupted or swapped blob raises :class:`ArtifactIntegrityError`
  instead of being served.
- Ownership is enforced here, not only in an HTTP layer: another
  user's artifact is a 403 for download/delete/verify, an unknown id
  is a 404. ``download_headers`` returns safe headers (sanitized
  ``Content-Disposition``, ``X-Content-Type-Options: nosniff``,
  ``Content-Length``, ``ETag`` from the checksum).
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

__all__ = [
    "MAX_ARTIFACT_BYTES",
    "ArtifactDownload",
    "ArtifactError",
    "ArtifactIntegrityError",
    "ArtifactMeta",
    "ArtifactNotFoundError",
    "ArtifactPermissionError",
    "ArtifactService",
]

MAX_ARTIFACT_BYTES = 25_000_000
_MAX_NAME_CHARS = 200
_MEDIA_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$")
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class ArtifactError(Exception):
    """An artifact operation was refused; ``status`` is the HTTP code."""

    status = 400


class ArtifactNotFoundError(ArtifactError):
    status = 404


class ArtifactPermissionError(ArtifactError):
    status = 403


class ArtifactIntegrityError(ArtifactError):
    status = 500


@dataclass(frozen=True)
class ArtifactMeta:
    artifact_id: str
    user_id: str
    name: str
    media_type: str
    size_bytes: int
    sha256: str
    created_at: str

    def to_dict(self) -> dict:
        return {
            "artifact_id": self.artifact_id,
            "name": self.name,
            "media_type": self.media_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class ArtifactDownload:
    meta: ArtifactMeta
    content: bytes

    def headers(self) -> dict[str, str]:
        return download_headers(self.meta)


def _clean_name(name: str) -> str:
    if not isinstance(name, str):
        raise ArtifactError("artifact name must be a string")
    cleaned = name.strip().replace("\x00", "")
    # Display name only (never a path): drop any directory part.
    cleaned = cleaned.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ArtifactError("artifact name must not be empty")
    return cleaned[:_MAX_NAME_CHARS]


def download_headers(meta: ArtifactMeta) -> dict[str, str]:
    """Safe download headers for one artifact."""
    ascii_name = meta.name.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return {
        "Content-Type": meta.media_type,
        "Content-Length": str(meta.size_bytes),
        "Content-Disposition": (
            f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(meta.name)}"
        ),
        "X-Content-Type-Options": "nosniff",
        "ETag": f'"{meta.sha256}"',
        "Cache-Control": "private, no-store",
    }


class ArtifactService:
    """Persistent, owner-checked artifact files under one root dir."""

    def __init__(self, root: str | Path, *, max_bytes: int = MAX_ARTIFACT_BYTES) -> None:
        self._root = Path(root)
        self._blobs = self._root / "blobs"
        self._blobs.mkdir(parents=True, exist_ok=True)
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._root / "artifacts.db", check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS artifacts ("
                " artifact_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
                " name TEXT NOT NULL, media_type TEXT NOT NULL,"
                " size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,"
                " created_at TEXT NOT NULL)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS artifacts_user ON artifacts(user_id, created_at)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> ArtifactService:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals ---------------------------------------------------
    @staticmethod
    def _meta(row: sqlite3.Row) -> ArtifactMeta:
        return ArtifactMeta(
            artifact_id=row["artifact_id"],
            user_id=row["user_id"],
            name=row["name"],
            media_type=row["media_type"],
            size_bytes=int(row["size_bytes"]),
            sha256=row["sha256"],
            created_at=row["created_at"],
        )

    def _owned_row(self, user_id: str, artifact_id: str) -> sqlite3.Row:
        if not isinstance(artifact_id, str) or not _ID_RE.match(artifact_id):
            raise ArtifactNotFoundError("unknown artifact")
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM artifacts WHERE artifact_id=?", (artifact_id,)
            ).fetchone()
        if row is None:
            raise ArtifactNotFoundError("unknown artifact")
        if row["user_id"] != user_id:
            raise ArtifactPermissionError("artifact belongs to another user")
        return row

    def _blob_path(self, artifact_id: str) -> Path:
        return self._blobs / artifact_id

    # -- public API --------------------------------------------------
    def put(
        self,
        user_id: str,
        *,
        name: str,
        content: bytes,
        media_type: str = "application/octet-stream",
    ) -> ArtifactMeta:
        if not user_id or not isinstance(user_id, str):
            raise ArtifactError("user_id is required")
        if not isinstance(content, (bytes, bytearray)):
            raise ArtifactError("content must be bytes")
        content = bytes(content)
        if len(content) > self._max_bytes:
            raise ArtifactError(f"artifact exceeds {self._max_bytes} bytes")
        media_type = (media_type or "").strip().lower()
        if not _MEDIA_TYPE_RE.match(media_type):
            raise ArtifactError("invalid media_type")
        meta = ArtifactMeta(
            artifact_id=uuid.uuid4().hex,
            user_id=user_id,
            name=_clean_name(name),
            media_type=media_type,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            created_at=datetime.now(UTC).isoformat(),
        )
        tmp = self._blobs / f".tmp-{meta.artifact_id}"
        with open(tmp, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self._blob_path(meta.artifact_id))
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT INTO artifacts VALUES (?,?,?,?,?,?,?)",
                    (
                        meta.artifact_id,
                        meta.user_id,
                        meta.name,
                        meta.media_type,
                        meta.size_bytes,
                        meta.sha256,
                        meta.created_at,
                    ),
                )
                self._conn.commit()
        except Exception:
            self._blob_path(meta.artifact_id).unlink(missing_ok=True)
            raise
        return meta

    def list_artifacts(self, user_id: str, *, limit: int = 100) -> list[ArtifactMeta]:
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM artifacts WHERE user_id=?"
                " ORDER BY created_at DESC, artifact_id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [self._meta(row) for row in rows]

    def get_meta(self, user_id: str, artifact_id: str) -> ArtifactMeta:
        return self._meta(self._owned_row(user_id, artifact_id))

    def download(self, user_id: str, artifact_id: str) -> ArtifactDownload:
        """Bytes for the owner only, checksum-verified before serving."""
        meta = self.get_meta(user_id, artifact_id)
        try:
            content = self._blob_path(artifact_id).read_bytes()
        except OSError as err:
            raise ArtifactIntegrityError("artifact file is missing") from err
        if len(content) != meta.size_bytes or hashlib.sha256(content).hexdigest() != meta.sha256:
            raise ArtifactIntegrityError("artifact checksum mismatch; refusing to serve")
        return ArtifactDownload(meta=meta, content=content)

    def verify(self, user_id: str, artifact_id: str) -> bool:
        """True when the stored blob still matches its checksum."""
        try:
            self.download(user_id, artifact_id)
        except ArtifactIntegrityError:
            return False
        return True

    def delete(self, user_id: str, artifact_id: str) -> bool:
        self._owned_row(user_id, artifact_id)  # raises 403/404 as needed
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM artifacts WHERE artifact_id=? AND user_id=?",
                (artifact_id, user_id),
            )
            self._conn.commit()
        if cursor.rowcount:
            self._blob_path(artifact_id).unlink(missing_ok=True)
            return True
        return False
