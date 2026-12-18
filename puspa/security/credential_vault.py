"""Credential vault: AES-256-GCM per user + provider (BYOK keys).

Design (ChatGPT Part 3-4):

- One master key (32 bytes) lives outside the database, supplied by
  the caller or ``PUSPA_CREDENTIAL_VAULT_KEY`` (base64). There is no
  default key: without one the vault refuses to open (fail-closed).
- Every (user_id, provider) pair gets its own data key derived with
  HKDF-SHA256(master, info="puspa-credential-v1\\0<user>\\0<provider>").
  A ciphertext copied to another user's or provider's row therefore
  cannot be decrypted there: the derived key differs *and* the GCM
  additional authenticated data binds user + provider + key version.
- Each write uses a fresh random 96-bit nonce. Only nonce +
  ciphertext + metadata are stored (SQLite file, mode 0600); the
  plaintext secret is never written to disk or returned by metadata
  APIs (``list_credentials`` exposes no secret and no hint).
- ``rotate_master_key`` re-encrypts every row under a new master key
  in one transaction; on any failure nothing changes.
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

__all__ = [
    "MASTER_KEY_ENV_VAR",
    "CredentialMeta",
    "CredentialNotFoundError",
    "CredentialVault",
    "CredentialVaultError",
    "generate_master_key",
]

MASTER_KEY_ENV_VAR = "PUSPA_CREDENTIAL_VAULT_KEY"
_KEY_VERSION = 1
_MAX_SECRET_BYTES = 16_384
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,127}$")
_PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class CredentialVaultError(Exception):
    """Vault cannot be used / a credential cannot be decrypted."""


class CredentialNotFoundError(CredentialVaultError):
    """No credential stored for this user + provider."""


@dataclass(frozen=True)
class CredentialMeta:
    """Metadata only — never carries the secret."""

    user_id: str
    provider: str
    key_version: int
    created_at: str
    updated_at: str

    def to_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "provider": self.provider,
            "key_version": self.key_version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def generate_master_key() -> str:
    """A fresh base64 master key for ``PUSPA_CREDENTIAL_VAULT_KEY``."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def _coerce_master_key(raw: bytes | str) -> bytes:
    if isinstance(raw, str):
        try:
            raw = base64.urlsafe_b64decode(raw.strip().encode())
        except Exception as err:
            raise CredentialVaultError("master key is not valid base64") from err
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 32:
        raise CredentialVaultError("master key must be exactly 32 bytes")
    return bytes(raw)


def _validate(user_id: str, provider: str) -> tuple[str, str]:
    if not isinstance(user_id, str) or not _ID_RE.match(user_id):
        raise CredentialVaultError("invalid user_id")
    if not isinstance(provider, str):
        raise CredentialVaultError("invalid provider")
    provider = provider.strip().lower()
    if not _PROVIDER_RE.match(provider):
        raise CredentialVaultError("invalid provider")
    return user_id, provider


def _derive_key(master: bytes, user_id: str, provider: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"puspa-credential-vault-v1",
        info=f"puspa-credential-v1\x00{user_id}\x00{provider}".encode(),
    ).derive(master)


def _aad(user_id: str, provider: str) -> bytes:
    return f"puspa-credential-v{_KEY_VERSION}\x00{user_id}\x00{provider}".encode()


class CredentialVault:
    """SQLite-backed AES-GCM vault keyed per user + provider."""

    def __init__(self, db_path: str | Path, master_key: bytes | str) -> None:
        self._master = _coerce_master_key(master_key)
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS credential_vault ("
                " user_id TEXT NOT NULL, provider TEXT NOT NULL,"
                " nonce BLOB NOT NULL, ciphertext BLOB NOT NULL,"
                " key_version INTEGER NOT NULL,"
                " created_at TEXT NOT NULL, updated_at TEXT NOT NULL,"
                " PRIMARY KEY (user_id, provider))"
            )
            self._conn.commit()
        # Best effort on filesystems without POSIX modes.
        with contextlib.suppress(OSError):
            os.chmod(self._path, 0o600)

    @classmethod
    def from_env(cls, db_path: str | Path) -> CredentialVault:
        raw = os.environ.get(MASTER_KEY_ENV_VAR, "").strip()
        if not raw:
            raise CredentialVaultError(
                f"{MASTER_KEY_ENV_VAR} is not set; vault refuses to work "
                "without a master key (there is no default key)"
            )
        return cls(db_path, raw)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> CredentialVault:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals ---------------------------------------------------
    def _encrypt(self, master: bytes, user_id: str, provider: str, secret: bytes):
        nonce = os.urandom(12)
        ciphertext = AESGCM(_derive_key(master, user_id, provider)).encrypt(
            nonce, secret, _aad(user_id, provider)
        )
        return nonce, ciphertext

    def _decrypt(self, master: bytes, row: sqlite3.Row) -> bytes:
        try:
            return AESGCM(_derive_key(master, row["user_id"], row["provider"])).decrypt(
                bytes(row["nonce"]),
                bytes(row["ciphertext"]),
                _aad(row["user_id"], row["provider"]),
            )
        except InvalidTag as err:
            raise CredentialVaultError(
                "credential cannot be decrypted (wrong master key or tampered row)"
            ) from err

    @staticmethod
    def _meta(row: sqlite3.Row) -> CredentialMeta:
        return CredentialMeta(
            user_id=row["user_id"],
            provider=row["provider"],
            key_version=int(row["key_version"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # -- public API --------------------------------------------------
    def put(self, user_id: str, provider: str, secret: str | bytes) -> CredentialMeta:
        """Store (or replace) one secret. Returns metadata only."""
        user_id, provider = _validate(user_id, provider)
        raw = secret.encode() if isinstance(secret, str) else bytes(secret)
        if not raw:
            raise CredentialVaultError("secret must not be empty")
        if len(raw) > _MAX_SECRET_BYTES:
            raise CredentialVaultError("secret is too large")
        nonce, ciphertext = self._encrypt(self._master, user_id, provider, raw)
        now = datetime.now(UTC).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO credential_vault VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(user_id, provider) DO UPDATE SET"
                " nonce=excluded.nonce, ciphertext=excluded.ciphertext,"
                " key_version=excluded.key_version, updated_at=excluded.updated_at",
                (user_id, provider, nonce, ciphertext, _KEY_VERSION, now, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM credential_vault WHERE user_id=? AND provider=?",
                (user_id, provider),
            ).fetchone()
        return self._meta(row)

    def get(self, user_id: str, provider: str) -> str:
        """Decrypt one secret. Raises CredentialNotFoundError if absent."""
        user_id, provider = _validate(user_id, provider)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM credential_vault WHERE user_id=? AND provider=?",
                (user_id, provider),
            ).fetchone()
        if row is None:
            raise CredentialNotFoundError(f"no credential for provider {provider!r}")
        return self._decrypt(self._master, row).decode()

    def has(self, user_id: str, provider: str) -> bool:
        user_id, provider = _validate(user_id, provider)
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM credential_vault WHERE user_id=? AND provider=?",
                (user_id, provider),
            ).fetchone()
        return row is not None

    def list_credentials(self, user_id: str) -> list[CredentialMeta]:
        """Metadata for one user only; never secrets."""
        user_id, _ = _validate(user_id, "x")
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM credential_vault WHERE user_id=? ORDER BY provider",
                (user_id,),
            ).fetchall()
        return [self._meta(row) for row in rows]

    def delete(self, user_id: str, provider: str) -> bool:
        user_id, provider = _validate(user_id, provider)
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM credential_vault WHERE user_id=? AND provider=?",
                (user_id, provider),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def rotate_master_key(self, new_master_key: bytes | str) -> int:
        """Re-encrypt every row under a new master key, atomically.

        Returns the number of rows rotated. If any row fails to
        decrypt under the current key, nothing is changed.
        """
        new_master = _coerce_master_key(new_master_key)
        with self._lock:
            rows = self._conn.execute("SELECT * FROM credential_vault").fetchall()
            # Decrypt everything first: a failure must leave the vault untouched.
            plaintexts = [(row, self._decrypt(self._master, row)) for row in rows]
            now = datetime.now(UTC).isoformat()
            try:
                for row, secret in plaintexts:
                    nonce, ciphertext = self._encrypt(
                        new_master, row["user_id"], row["provider"], secret
                    )
                    self._conn.execute(
                        "UPDATE credential_vault SET nonce=?, ciphertext=?, updated_at=?"
                        " WHERE user_id=? AND provider=?",
                        (nonce, ciphertext, now, row["user_id"], row["provider"]),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            self._master = new_master
        return len(plaintexts)
