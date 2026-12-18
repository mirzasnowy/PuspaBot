"""Tes memori chat durable (working memory, turn commit wajib,
extraction fakta, hybrid RAG + graph recall).

Membuktikan end state di DB asli (SQLite file), bukan klaim:
fakta dari chat masuk profile_facts, bertahan "restart" (koneksi
baru, file sama), koreksi menggantikan yang lama, konflik masuk
proposed, recall graph menemukan fakta dua lompatan, dan chat PWA
asli meng-commit tiap giliran (gagal commit = tidak sukses).
"""

import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))

from mock_provider_server import MockProviderServer

from puspa.memory import chat_turn
from puspa.memory.chat_turn import (
    TurnCommitError,
    commit_chat_turn,
    extract_turn_facts,
    list_turn_commits,
    list_working_memory,
    recall_chat_memory,
)
from puspa.pwa.app import create_app


@pytest.fixture
def dsn(tmp_path):
    return str(tmp_path / "chat-memory.db")


@pytest.fixture
def user_id():
    return str(uuid.uuid4())


# ------------------------------------------------------------- extraction

def test_extraction_only_statements():
    assert extract_turn_facts("Apa kabar?") == []
    assert extract_turn_facts("halo") == []
    assert extract_turn_facts("Buatkan file txt berisi halo") == []
    assert extract_turn_facts("Kirim email ke budi@example.com") == []

    facts = extract_turn_facts("Saya tinggal di Tangerang.")
    assert [(f["key"], f["content"]) for f in facts] == [
        ("profile:home_city", "Saya tinggal di Tangerang")
    ]

    explicit = extract_turn_facts("Ingat, saya suka kopi hitam tanpa gula.")
    assert explicit[0]["explicit"] is True
    assert explicit[0]["category"] == "preference"
    assert explicit[0]["polarity"] == 1

    # Obrolan generik tanpa penanda tidak jadi fakta.
    assert extract_turn_facts("Harga kopi di warung 10000 rupiah.") == []


# ----------------------------------------------------------------- commit

def test_commit_durable_across_restart(dsn, user_id):
    result = commit_chat_turn(
        dsn, user_id, "t1", "Saya tinggal di Tangerang. Budi bekerja di Tokopedia.", "Siap."
    )
    assert result["committed"] is True
    assert [f["action"] for f in result["facts"]] == ["stored", "stored"]

    # "Restart": tidak ada state proses yang dibawa, hanya file DB.
    working = list_working_memory(dsn, user_id)
    assert any(w["content"] == "Saya tinggal di Tangerang" for w in working)
    hits = recall_chat_memory(dsn, user_id, "tinggal di mana")
    assert hits[0]["text"] == "Saya tinggal di Tangerang"
    assert "hybrid" in hits[0]["sources"]
    commits = list_turn_commits(dsn, user_id)
    assert [c["turn_id"] for c in commits] == ["t1"]


def test_commit_idempotent_and_duplicate_fact(dsn, user_id):
    commit_chat_turn(dsn, user_id, "t1", "Saya tinggal di Tangerang.", "Siap.")
    again = commit_chat_turn(dsn, user_id, "t1", "Saya tinggal di Tangerang.", "Siap.")
    assert again["already_committed"] is True

    dup = commit_chat_turn(dsn, user_id, "t2", "Saya tinggal di Tangerang.", "Iya.")
    assert dup["facts"][0]["action"] == "duplicate"
    hits = recall_chat_memory(dsn, user_id, "Tangerang")
    assert [h["text"] for h in hits].count("Saya tinggal di Tangerang") == 1


def test_correction_supersedes_old_fact_everywhere(dsn, user_id):
    commit_chat_turn(dsn, user_id, "t1", "Saya tinggal di Tangerang.", "Siap.")
    fixed = commit_chat_turn(dsn, user_id, "t2", "Saya tinggal di Jakarta sekarang.", "Pindah.")
    assert fixed["facts"][0]["action"] == "superseded"

    hits = recall_chat_memory(dsn, user_id, "tinggal di mana")
    texts = [h["text"] for h in hits]
    assert texts[0] == "Saya tinggal di Jakarta sekarang"
    assert "Saya tinggal di Tangerang" not in texts
    working_texts = [w["content"] for w in list_working_memory(dsn, user_id)]
    assert "Saya tinggal di Tangerang" not in working_texts


def test_preference_flip_is_correction_not_conflict(dsn, user_id):
    commit_chat_turn(dsn, user_id, "t1", "Ingat, saya suka kopi hitam tanpa gula.", "Dicatat.")
    flipped = commit_chat_turn(dsn, user_id, "t2", "Saya tidak suka kopi hitam.", "Berubah.")
    assert flipped["facts"][0]["action"] == "superseded"
    hits = recall_chat_memory(dsn, user_id, "kopi apa yang saya suka")
    assert hits[0]["text"] == "Saya tidak suka kopi hitam"
    assert all("tanpa gula" not in h["text"] for h in hits)


def test_numeric_conflict_goes_proposed_not_overwrite(dsn, user_id):
    commit_chat_turn(dsn, user_id, "t1", "Ingat, harga kopi di warung 10000 rupiah.", "Oke.")
    conflict = commit_chat_turn(
        dsn, user_id, "t2", "Ingat, harga kopi di warung sekarang 15000 rupiah.", "Naik."
    )
    assert conflict["facts"][0]["action"] == "conflict_proposed"
    assert conflict["facts"][0]["status"] == "proposed"
    hits = recall_chat_memory(dsn, user_id, "harga kopi warung")
    assert hits[0]["text"] == "harga kopi di warung 10000 rupiah"
    assert all("15000" not in h["text"] for h in hits)


def test_graph_recall_two_hops(dsn, user_id):
    commit_chat_turn(dsn, user_id, "t1", "Budi bekerja di Tokopedia.", "Siap.")
    commit_chat_turn(dsn, user_id, "t2", "Tokopedia kantornya di Jakarta.", "Oke.")
    hits = recall_chat_memory(dsn, user_id, "Budi")
    by_text = {h["text"]: h for h in hits}
    assert hits[0]["text"] == "Budi bekerja di Tokopedia"
    # Fakta ini tidak menyebut Budi sama sekali; ia kembali hanya
    # lewat rantai graph Budi -> Tokopedia -> Jakarta.
    assert "Tokopedia kantornya di Jakarta" in by_text
    assert by_text["Tokopedia kantornya di Jakarta"]["sources"] == ["graph"]


def test_working_memory_capacity_and_decay(dsn, user_id):
    objects = [
        "teh melati", "jus alpukat", "nasi padang", "sate ayam", "rendang sapi",
        "soto betawi", "bakso urat", "mie goreng", "ayam bakar", "ikan bakar",
    ]
    for i, obj in enumerate(objects):
        commit_chat_turn(dsn, user_id, f"t{i}", f"Saya suka {obj}.", "Oke.")
    working = list_working_memory(dsn, user_id)
    assert 0 < len(working) <= 7
    # 60 hari tanpa disentuh: semua memudar dan disapu.
    later = datetime.now(UTC) + timedelta(days=60)
    assert list_working_memory(dsn, user_id, now=later) == []


def test_commit_failure_raises(dsn, user_id, tmp_path):
    # Path-nya folder, bukan file DB: koneksi harus gagal.
    bad = str(tmp_path)
    with pytest.raises(TurnCommitError):
        commit_chat_turn(bad, user_id, "t1", "Saya tinggal di Tangerang.", "Siap.")


def test_recall_isolated_between_users(dsn, user_id):
    other = str(uuid.uuid4())
    commit_chat_turn(dsn, user_id, "t1", "Saya tinggal di Tangerang.", "Siap.")
    assert recall_chat_memory(dsn, other, "tinggal di mana") == []
    assert list_working_memory(dsn, other) == []


# ------------------------------------------------------------ wiring chat

@pytest.fixture
def private_client(monkeypatch, vault_master_key, make_user, test_dsn):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.setenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", "1")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    u = make_user()
    app = create_app(test_user_id=u["user_id"], dsn=test_dsn)
    with TestClient(app) as client:
        client.user_id = u["user_id"]
        client.dsn = test_dsn
        yield client


def test_chat_turn_commits_and_fact_reaches_memory_screen(private_client):
    body = private_client.post(
        "/api/chat", json={"text": "Saya tinggal di Tangerang."}
    ).json()
    assert body["ok"] is True
    assert body["memory_commit"]["committed"] is True
    assert body["memory_commit"]["facts"] == [
        {"key": "profile:home_city", "action": "stored"}
    ]

    screen = private_client.get("/api/memory").json()
    texts = [f.get("text") or f.get("content") or "" for f in screen["facts"]]
    assert any("Tangerang" in t for t in texts)

    commits = list_turn_commits(private_client.dsn, private_client.user_id)
    assert len(commits) == 1
    assert commits[0]["user_text"] == "Saya tinggal di Tangerang."


def test_chat_recall_reaches_model_system_prompt(private_client):
    private_client.post("/api/chat", json={"text": "Budi bekerja di Tokopedia."})
    private_client.post("/api/chat", json={"text": "Tokopedia kantornya di Jakarta."})
    with MockProviderServer() as mock:
        saved = private_client.post(
            "/api/model-settings",
            json={"source": "byok", "provider": "openrouter",
                  "base_url": mock.url + "/v1", "model": "mock-model"},
        )
        assert saved.status_code == 200, saved.text
        key_resp = private_client.post(
            "/api/model-settings/byok-key",
            json={"provider": "openrouter", "key": "test-key-not-real"},
        )
        assert key_resp.status_code == 200, key_resp.text
        body = private_client.post(
            "/api/chat", json={"text": "Budi kerja di mana?"}
        ).json()
        assert body["memory_commit"]["committed"] is True
        sent = mock.last_request()["body"]["messages"]
    system = sent[0]["content"]
    assert "Budi bekerja di Tokopedia" in system
    # Fakta dua lompatan ikut masuk konteks lewat graph recall.
    assert "Tokopedia kantornya di Jakarta" in system


def test_chat_commit_failure_is_not_success(private_client, monkeypatch):
    def boom(*args, **kwargs):
        raise chat_turn.TurnCommitError("db mati")

    monkeypatch.setattr(chat_turn, "commit_chat_turn", boom)
    body = private_client.post(
        "/api/chat", json={"text": "Saya tinggal di Tangerang."}
    ).json()
    assert body["ok"] is False
    assert body["memory_commit"]["committed"] is False
    assert "memori gagal disimpan" in body["error"]


def test_demo_chat_skips_commit_explicitly(monkeypatch, vault_master_key, test_dsn):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    app = create_app(dsn=test_dsn)
    with TestClient(app) as client:
        assert client.post("/demo/start", follow_redirects=False).status_code == 303
        body = client.post(
            "/api/chat", json={"text": "Saya tinggal di Tangerang."}
        ).json()
    assert body["memory_commit"] == {"committed": False, "skipped": "demo"}
