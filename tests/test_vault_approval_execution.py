"""Vault API key persisten aman + eksekusi kartu persetujuan.

End state yang dibuktikan:
- Key BYOK tersimpan terenkripsi di vault DB (bukan plaintext),
  terbaca lagi sesudah "restart" (store/app baru, DB sama), dan
  terisolasi antar user.
- Setuju menjalankan aksi aman nyata (memory_recall, baca file
  hasil generate milik user, draf email) dengan status akhir jujur.
- Tolak tidak menjalankan apa pun.
- Aksi tanpa jalur aman (bayar tagihan, tool tak dikenal, path
  server) berakhir failed, bukan mengaku selesai.
- Setuju ganda hanya mengeksekusi sekali; kartu kedaluwarsa tidak
  dieksekusi.
"""

import time

import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app
from puspa.pwa.demo_backend import ApprovalError, ApprovalStore, GeneratedFileStore
from puspa.pwa.model_settings import has_byok_key, save_byok_key


@pytest.fixture
def private_client(monkeypatch, vault_master_key, make_user):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.setenv("PUSPA_SERVE_MODE", "local")
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        client.user_id = user["user_id"]
        client.app_ref = app
        yield client


def _card(store, user_id, kind, target, content, amount_rp=None):
    return store.create(
        user_id, kind=kind, target=target, amount_rp=amount_rp, content=content
    )


# ------------------------------------------------------------------ vault


def test_byok_key_persists_encrypted_and_isolated(private_client, make_user, test_dsn):
    from puspa.accounts.ports import _connect

    resp = private_client.post(
        "/api/model-settings/byok-key",
        json={"provider": "groq", "key": "sk-persisten-rahasia"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["persistent"] is True
    assert resp.json()["session_only"] is False
    assert "sk-persisten-rahasia" not in resp.text

    # Ciphertext di DB, bukan plaintext.
    with _connect(test_dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT ciphertext FROM vault WHERE name = %s", ("byok:groq",))
        rows = cur.fetchall()
    assert rows and all("sk-persisten-rahasia" not in row[0] for row in rows)

    # "Restart": app baru, DB sama, key masih ada untuk pemiliknya.
    app2 = create_app(test_user_id=private_client.user_id)
    with TestClient(app2) as client2:
        client2.post(
            "/api/model-settings",
            json={"source": "byok", "provider": "groq", "model": "openai/gpt-oss-20b"},
        )
        settings = client2.get("/api/model-settings").json()
        assert settings["has_byok_key"] is True
        assert "sk-persisten-rahasia" not in repr(settings)

    # User lain tidak punya key itu.
    other = make_user()
    assert has_byok_key(other["user_id"], "groq", dsn=test_dsn) is False
    assert has_byok_key(private_client.user_id, "groq", dsn=test_dsn) is True


def test_byok_key_validation_and_wrong_master_key(
    private_client, monkeypatch, vault_master_key, test_dsn
):
    with pytest.raises(ValueError):
        save_byok_key(private_client.user_id, "groq:evil", "sk-x", dsn=test_dsn)
    with pytest.raises(ValueError):
        save_byok_key(private_client.user_id, "groq", "x" * 9000, dsn=test_dsn)

    save_byok_key(private_client.user_id, "groq", "sk-benar", dsn=test_dsn)
    assert has_byok_key(private_client.user_id, "groq", dsn=test_dsn) is True
    # Master key berganti: key lama tidak terdekripsi -> has=False,
    # bukan exception yang menjatuhkan Pengaturan.
    import base64
    import os

    monkeypatch.setenv(
        "PUSPA_VAULT_MASTER_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode()
    )
    assert has_byok_key(private_client.user_id, "groq", dsn=test_dsn) is False


def test_showcase_session_key_cleared_on_logout(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    app = create_app()
    with TestClient(app) as client:
        assert client.post("/demo/start", follow_redirects=False).status_code == 303
        saved = client.post(
            "/api/model-settings/byok-key",
            json={"provider": "groq", "key": "sk-sesi-saja"},
        )
        assert saved.json()["session_only"] is True
        assert saved.json()["persistent"] is False
        assert app.state.session_byok_keys  # ada selama sesi
        assert client.post("/api/logout").status_code == 200
        assert app.state.session_byok_keys == {}


def test_persistent_byok_startup_problems():
    from puspa.pwa.deployment_mode import startup_config_problems

    problems = startup_config_problems(
        demo_mode=True,
        serve_mode="local",
        vault_ready=False,
        env={"PUSPA_PERSISTENT_BYOK": "1"},
    )
    assert any("vault belum siap" in p for p in problems)
    assert any("DATABASE_URL" in p for p in problems)
    ok = startup_config_problems(
        demo_mode=True,
        serve_mode="local",
        vault_ready=True,
        env={"PUSPA_PERSISTENT_BYOK": "1", "DATABASE_URL": "postgres://x/y"},
    )
    assert ok == []


# --------------------------------------------------------------- approval


def test_approve_memory_recall_executes_real(private_client, test_dsn):
    created = private_client.post(
        "/api/memory/facts", json={"key": "domisili", "content": "Tinggal di Tangerang."}
    )
    assert created.status_code == 200, created.text
    store = ApprovalStore(test_dsn)
    card = _card(
        store,
        private_client.user_id,
        "model_tool_call",
        "memory_recall",
        {
            "action": "model_tool_call",
            "tool": "memory_recall",
            "arguments": {"query": "domisili Tangerang"},
        },
    )
    decided = private_client.post(
        f"/api/demo/approvals/{card['id']}/decide",
        json={"approve": True, "content_hash": card["content_hash"]},
    )
    assert decided.status_code == 200, decided.text
    approval = decided.json()["approval"]
    assert approval["status"] == "completed"
    assert approval["execution"]["executed"] is True
    assert approval["execution"]["money_moved"] is False
    facts = approval["execution"]["result"]["facts"]
    assert any("Tangerang" in fact["text"] for fact in facts)


def test_reject_never_executes(private_client, test_dsn):
    store = ApprovalStore(test_dsn)
    calls = []
    card = _card(
        store,
        private_client.user_id,
        "send_email",
        "tujuan@contoh.id",
        {"action": "send_email", "summary": "Kirim email", "request": "halo"},
    )
    decided = store.decide(
        card["id"],
        private_client.user_id,
        False,
        expected_content_hash=card["content_hash"],
        executor=lambda c, uid: calls.append(c) or {"status": "completed", "execution": {}},
    )
    assert decided["status"] == "rejected"
    assert decided["execution"]["executed"] is False
    assert calls == []


def test_approve_read_own_generated_file_and_refuse_server_path(private_client, test_dsn):
    GeneratedFileStore(test_dsn).create(
        private_client.user_id, "catatan.txt", "text/plain", "isi catatan rahasia user"
    )
    store = ApprovalStore(test_dsn)
    own = _card(
        store,
        private_client.user_id,
        "read_file",
        "catatan.txt",
        {"action": "read_file", "summary": "Baca file catatan.txt", "request": "baca catatan.txt"},
    )
    decided = private_client.post(
        f"/api/demo/approvals/{own['id']}/decide",
        json={"approve": True, "content_hash": own["content_hash"]},
    ).json()["approval"]
    assert decided["status"] == "completed"
    assert "isi catatan rahasia user" in decided["execution"]["result"]["preview"]

    server_path = _card(
        store,
        private_client.user_id,
        "model_tool_call",
        "read_file",
        {
            "action": "model_tool_call",
            "tool": "read_file",
            "arguments": {"path": "/etc/passwd"},
        },
    )
    refused = private_client.post(
        f"/api/demo/approvals/{server_path['id']}/decide",
        json={"approve": True, "content_hash": server_path["content_hash"]},
    ).json()["approval"]
    assert refused["status"] == "failed"
    assert refused["execution"]["executed"] is False
    assert "root:" not in repr(refused)


def test_approve_send_email_prepares_draft_not_sent(private_client, test_dsn):
    store = ApprovalStore(test_dsn)
    card = _card(
        store,
        private_client.user_id,
        "send_email",
        "tujuan@contoh.id",
        {
            "action": "send_email",
            "summary": "Kirim email ke tujuan@contoh.id",
            "request": "kirim email ke tujuan@contoh.id soal rapat besok",
        },
    )
    decided = private_client.post(
        f"/api/demo/approvals/{card['id']}/decide",
        json={"approve": True, "content_hash": card["content_hash"]},
    ).json()["approval"]
    # Jujur: draf nyata tersimpan, email belum terkirim.
    assert decided["status"] == "approved"
    assert decided["execution"]["executed"] is False
    assert decided["execution"]["prepared"] is True
    assert decided["execution"]["outcome"] == "draft_prepared_not_sent"
    draft_id = decided["execution"]["result"]["draft_id"]
    drafts = private_client.get("/api/drafts").json()["drafts"]
    assert any(d["id"] == draft_id and d["recipient"] == "tujuan@contoh.id" for d in drafts)


def test_approve_pay_bill_and_unknown_tool_fail_honestly(private_client, test_dsn):
    store = ApprovalStore(test_dsn)
    bill = _card(
        store,
        private_client.user_id,
        "pay_bill",
        "PLN",
        {"action": "pay_bill", "summary": "Bayar PLN", "request": "bayar tagihan PLN"},
        amount_rp=487500,
    )
    decided = private_client.post(
        f"/api/demo/approvals/{bill['id']}/decide",
        json={"approve": True, "content_hash": bill["content_hash"]},
    ).json()["approval"]
    assert decided["status"] == "failed"
    assert decided["execution"]["executed"] is False
    assert decided["execution"]["money_moved"] is False

    unknown = _card(
        store,
        private_client.user_id,
        "model_tool_call",
        "delete_everything",
        {"action": "model_tool_call", "tool": "delete_everything", "arguments": {}},
    )
    decided = private_client.post(
        f"/api/demo/approvals/{unknown['id']}/decide",
        json={"approve": True, "content_hash": unknown["content_hash"]},
    ).json()["approval"]
    assert decided["status"] == "failed"
    assert decided["execution"]["executed"] is False


def test_double_approve_executes_once_and_expired_never_runs(private_client, test_dsn):
    from puspa.accounts.ports import _connect

    store = ApprovalStore(test_dsn)
    calls = []

    def counting_executor(card, uid):
        calls.append(card["id"])
        return {
            "status": "completed",
            "execution": {
                "simulated": False,
                "demo": False,
                "prepared": False,
                "executed": True,
                "money_moved": False,
                "outcome": "done",
                "note": "Selesai.",
                "result": {},
            },
        }

    card = _card(
        store, private_client.user_id, "read_file", "x.txt", {"action": "read_file"}
    )
    first = store.decide(
        card["id"],
        private_client.user_id,
        True,
        expected_content_hash=card["content_hash"],
        executor=counting_executor,
    )
    assert first["status"] == "completed"
    with pytest.raises(ApprovalError):
        store.decide(
            card["id"],
            private_client.user_id,
            True,
            expected_content_hash=card["content_hash"],
            executor=counting_executor,
        )
    assert calls == [card["id"]]

    old = _card(
        store, private_client.user_id, "read_file", "y.txt", {"action": "read_file"}
    )
    with _connect(test_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE pwa_demo_approvals SET created_at = %s WHERE id = %s",
                (time.time() - 25 * 3600, old["id"]),
            )
        conn.commit()
    with pytest.raises(ApprovalError) as excinfo:
        store.decide(
            old["id"],
            private_client.user_id,
            True,
            expected_content_hash=old["content_hash"],
            executor=counting_executor,
        )
    assert "kedaluwarsa" in str(excinfo.value)
    assert store.get(old["id"], private_client.user_id)["status"] == "expired"
    assert calls == [card["id"]]
