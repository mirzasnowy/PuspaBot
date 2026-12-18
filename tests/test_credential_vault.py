"""Credential vault: AES-GCM per user/provider, rotation, fail-closed."""

from __future__ import annotations

import os
import sqlite3
import stat

import pytest

from puspa.security.credential_vault import (
    MASTER_KEY_ENV_VAR,
    CredentialNotFoundError,
    CredentialVault,
    CredentialVaultError,
    generate_master_key,
)

KEY = generate_master_key()


@pytest.fixture
def vault(tmp_path):
    with CredentialVault(tmp_path / "vault.db", KEY) as opened:
        yield opened


def test_put_get_roundtrip_and_metadata_has_no_secret(vault):
    meta = vault.put("user-1", "OpenAI", "sk-secret-123")
    assert meta.provider == "openai"  # normalized
    assert "sk-secret-123" not in str(meta.to_dict())
    assert vault.get("user-1", "openai") == "sk-secret-123"
    assert vault.has("user-1", "openai")
    listed = vault.list_credentials("user-1")
    assert [item.provider for item in listed] == ["openai"]
    assert "sk-secret-123" not in str([item.to_dict() for item in listed])


def test_plaintext_never_on_disk(vault, tmp_path):
    vault.put("user-1", "openai", "sk-plaintext-marker")
    vault.close()
    assert b"sk-plaintext-marker" not in (tmp_path / "vault.db").read_bytes()


def test_per_user_and_provider_isolation(vault):
    vault.put("user-1", "openai", "key-one")
    vault.put("user-2", "openai", "key-two")
    vault.put("user-1", "anthropic", "key-three")
    assert vault.get("user-1", "openai") == "key-one"
    assert vault.get("user-2", "openai") == "key-two"
    assert vault.get("user-1", "anthropic") == "key-three"
    with pytest.raises(CredentialNotFoundError):
        vault.get("user-2", "anthropic")
    assert [m.provider for m in vault.list_credentials("user-2")] == ["openai"]


def test_copied_ciphertext_fails_for_other_user(vault, tmp_path):
    vault.put("user-1", "openai", "key-one")
    vault.put("user-2", "openai", "key-two")
    conn = sqlite3.connect(tmp_path / "vault.db")
    nonce, ciphertext = conn.execute(
        "SELECT nonce, ciphertext FROM credential_vault WHERE user_id='user-1'"
    ).fetchone()
    conn.execute(
        "UPDATE credential_vault SET nonce=?, ciphertext=? WHERE user_id='user-2'",
        (nonce, ciphertext),
    )
    conn.commit()
    conn.close()
    with pytest.raises(CredentialVaultError):
        vault.get("user-2", "openai")


def test_tamper_and_wrong_master_key_fail(vault, tmp_path):
    vault.put("user-1", "openai", "key-one")
    with (
        CredentialVault(tmp_path / "vault.db", generate_master_key()) as wrong,
        pytest.raises(CredentialVaultError),
    ):
        wrong.get("user-1", "openai")
    conn = sqlite3.connect(tmp_path / "vault.db")
    conn.execute("UPDATE credential_vault SET ciphertext = zeroblob(40)")
    conn.commit()
    conn.close()
    with pytest.raises(CredentialVaultError):
        vault.get("user-1", "openai")


def test_replace_delete_and_validation(vault):
    vault.put("user-1", "openai", "old")
    vault.put("user-1", "openai", "new")
    assert vault.get("user-1", "openai") == "new"
    assert vault.delete("user-1", "openai") is True
    assert vault.delete("user-1", "openai") is False
    with pytest.raises(CredentialVaultError):
        vault.put("user-1", "openai", "")
    with pytest.raises(CredentialVaultError):
        vault.put("../evil", "openai", "x")
    with pytest.raises(CredentialVaultError):
        vault.put("user-1", "bad provider!", "x")


def test_rotate_master_key(vault, tmp_path):
    vault.put("user-1", "openai", "key-one")
    vault.put("user-2", "groq", "key-two")
    new_key = generate_master_key()
    assert vault.rotate_master_key(new_key) == 2
    assert vault.get("user-1", "openai") == "key-one"
    with (
        CredentialVault(tmp_path / "vault.db", KEY) as old,
        pytest.raises(CredentialVaultError),
    ):
        old.get("user-1", "openai")
    with CredentialVault(tmp_path / "vault.db", new_key) as rotated:
        assert rotated.get("user-2", "groq") == "key-two"


def test_fail_closed_without_master_key(tmp_path, monkeypatch):
    monkeypatch.delenv(MASTER_KEY_ENV_VAR, raising=False)
    with pytest.raises(CredentialVaultError):
        CredentialVault.from_env(tmp_path / "vault.db")
    with pytest.raises(CredentialVaultError):
        CredentialVault(tmp_path / "vault.db", b"too-short")
    monkeypatch.setenv(MASTER_KEY_ENV_VAR, KEY)
    with CredentialVault.from_env(tmp_path / "vault.db") as opened:
        opened.put("user-1", "openai", "x")
        assert opened.get("user-1", "openai") == "x"


def test_db_file_mode_0600(vault, tmp_path):
    vault.put("user-1", "openai", "x")
    mode = stat.S_IMODE(os.stat(tmp_path / "vault.db").st_mode)
    assert mode & 0o077 == 0
