"""Chat persistence restart/redeploy + router opsi "Lainnya".

End state yang dibuktikan:
- riwayat persisten mengembalikan pesan TERBARU (bukan 200 tertua),
  jadi pesan baru tidak hilang sesudah restart;
- DATABASE_URL eksternal menang atas SQLite ephemeral image, jadi
  redeploy dengan DB eksternal tidak mengosongkan chat;
- jawaban kartu pilihan (termasuk "Lainnya" input bebas) di-routing
  dari teks jawabannya sendiri — intent chip/URL basi tidak menimpa;
- meta jawaban kartu ikut persisten, dan kegagalan simpan ditandai
  persisted=False, tidak mengaku bertahan restart.
"""

import pytest
from fastapi.testclient import TestClient

from puspa.db import resolve_dsn
from puspa.pwa.app import create_app
from puspa.pwa.demo_backend import ChatStore, merge_messages


def test_chat_store_returns_newest_and_survives_restart(tmp_path):
    dsn = str(tmp_path / "chat.db")
    store = ChatStore(dsn)
    for i in range(205):
        store.append("user-1", "users", f"msg-{i}")
    answer = store.append(
        "user-1",
        "users",
        "cek tagihan PLN saja",
        {"option": {"id": "other", "question": "Mau lanjut yang mana?"}},
    )
    assert answer["persisted"] is True

    # Restart: instance baru, file DB yang sama.
    messages = ChatStore(dsn).list("user-1")
    texts = [m["text"] for m in messages]
    assert len(messages) == 200
    assert texts[0] == "msg-6"
    assert texts[-1] == "cek tagihan PLN saja"
    assert messages[-1]["option"] == {
        "id": "other",
        "question": "Mau lanjut yang mana?",
    }
    assert all(m["persisted"] is True for m in messages)
    # User lain tidak melihat riwayat ini.
    assert ChatStore(dsn).list("user-2") == []


def test_merge_messages_caps_to_newest_without_duplicates():
    persisted = [
        {"id": str(i), "sender": "users", "text": f"p{i}", "created_at": i}
        for i in range(150)
    ]
    in_memory = persisted[-10:] + [
        {"id": f"m{i}", "sender": "users", "text": f"m{i}", "created_at": 150 + i}
        for i in range(100)
    ]
    merged = merge_messages(persisted, in_memory)
    assert len(merged) == 200
    assert merged[0]["text"] == "p50"
    assert merged[-1]["text"] == "m99"
    assert len({m["id"] for m in merged}) == 200


def test_database_url_wins_over_ephemeral_sqlite(monkeypatch):
    monkeypatch.setenv("PUSPA_SQLITE_PATH", "/home/puspa/.puspa/puspa.db")
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.example/puspa")
    monkeypatch.delenv("PUSPA_DSN", raising=False)
    monkeypatch.delenv("PUSPA_TEST_DSN", raising=False)
    assert resolve_dsn() == "postgresql://db.example/puspa"
    # Kosong = tidak diset: jatuh ke SQLite, bukan DSN kosong.
    monkeypatch.setenv("DATABASE_URL", "")
    assert resolve_dsn() == "/home/puspa/.puspa/puspa.db"


@pytest.fixture
def chat_client(monkeypatch, vault_master_key, make_user):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        client.user_id = user["user_id"]
        client.app_ref = app
        yield client


def test_other_free_text_routes_by_its_own_text_not_stale_intent(chat_client):
    # Intent basi price_compare (chip/URL lama) + jawaban Lainnya
    # soal tagihan: harus masuk router tagihan, bukan harga.
    resp = chat_client.post(
        "/api/chat",
        json={
            "text": "cek tagihan PLN saya",
            "intent": "price_compare",
            "option_id": "other",
            "option_question": "Mau lanjut yang mana?",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["intent"] == "bills"
    assert body["message"]["option"] == {
        "id": "other",
        "question": "Mau lanjut yang mana?",
    }
    assert body["message"]["persisted"] is True

    # Restart app, DB sama: jawaban + meta kartunya masih ada.
    app2 = create_app(test_user_id=chat_client.user_id)
    with TestClient(app2) as client2:
        messages = client2.get("/api/chat/messages").json()["messages"]
    answers = [m for m in messages if m["text"] == "cek tagihan PLN saya"]
    assert len(answers) == 1
    assert answers[0]["option"]["id"] == "other"
    assert answers[0]["persisted"] is True


def test_other_free_text_sensitive_action_becomes_approval(chat_client):
    resp = chat_client.post(
        "/api/chat",
        json={
            "text": "bayar tagihan PLN 150000",
            "intent": "price_compare",
            "option_id": "other",
            "option_question": "Mau lanjut yang mana?",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["approval"]["kind"] == "pay_bill"


def test_other_free_text_plain_chat_is_honest_without_key(chat_client):
    resp = chat_client.post(
        "/api/chat/stream",
        json={
            "text": "ceritakan soal kucing oren",
            "intent": "bill_check",
            "option_id": "other",
            "option_question": "Topik apa?",
        },
    )
    assert resp.status_code == 200, resp.text
    # Bukan replay tagihan: tanpa model, jawaban jujur pasang key.
    assert '"needs_key": true' in resp.text
    assert '"intent": "bills"' not in resp.text


def test_persist_failure_is_flagged_not_faked(chat_client, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(chat_client.app_ref.state.chat_store, "append", _boom)
    resp = chat_client.post("/api/chat", json={"text": "halo"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["message"]["persisted"] is False
    assert body["reply"]["persisted"] is False
    assert body["message"]["id"]
