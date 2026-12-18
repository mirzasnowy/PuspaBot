"""Tes backend demo production-ready (17 Des 2026).

Membuktikan end state, bukan klaim: stranger masuk satu klik tanpa
Google, chat tanpa key jujur, chat BYOK melawan mock provider asli
(demo/mock_provider_server.py), approval setujui/tolak mengubah
state, key terisolasi antar user, dan tamper detection rantai audit.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))

from mock_provider_server import MockProviderServer

from puspa.pwa.app import create_app


@pytest.fixture
def private_client(monkeypatch, vault_master_key, make_user):
    """Private Instance: bukan showcase, BYOK boleh disimpan, mock lokal
    diizinkan lewat seam operator khusus tes."""
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.setenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", "1")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    u = make_user()
    app = create_app(test_user_id=u["user_id"])
    with TestClient(app) as client:
        client.user_id = u["user_id"]
        yield client


@pytest.fixture
def demo_client(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    app = create_app()
    with TestClient(app) as client:
        yield client


def _enter_demo(client):
    resp = client.post("/demo/start", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/chat"
    assert "puspa_sesi" in resp.headers.get("set-cookie", "")
    return resp


def test_guest_entry_one_click_and_chat_200(demo_client):
    # Stranger tanpa login: /chat masih dinding login sebelum demo.
    blocked = demo_client.get("/chat", follow_redirects=False)
    assert blocked.status_code in (302, 307)
    _enter_demo(demo_client)
    page = demo_client.get("/chat")
    assert page.status_code == 200
    status = demo_client.get("/api/demo/status").json()
    assert status["demo_mode"] is True
    assert status["is_demo_user"] is True
    assert status["model_ready"] is False
    # Riwayat awal: pesan selamat datang berlabel demo.
    messages = demo_client.get("/api/chat/messages").json()["messages"]
    assert messages and messages[0]["demo"] is True
    assert "Mode Demo" in messages[0]["text"]


def test_demo_entry_disabled_without_env(monkeypatch, vault_master_key):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    app = create_app()
    with TestClient(app) as client:
        assert client.post("/demo/start").status_code == 404
        assert client.get("/demo").status_code == 404
        assert client.get("/api/demo/status").json()["demo_mode"] is False


def test_demo_user_cannot_access_operator_or_admin(demo_client):
    _enter_demo(demo_client)
    assert demo_client.get("/api/operator/status").status_code == 403
    assert demo_client.get("/admin").status_code == 403
    assert demo_client.get("/api/admin/config").status_code == 403


def test_chat_without_key_is_honest(demo_client):
    _enter_demo(demo_client)
    resp = demo_client.post("/api/chat", json={"text": "halo, apa kabar?"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["needs_key"] is True
    assert body["simulated"] is False
    assert "showcase" in body["reply"]["text"].lower()
    assert "simulasi" in body["reply"]["text"].lower()


def test_demo_replay_price_approval_approve_changes_state(demo_client):
    _enter_demo(demo_client)
    resp = demo_client.post("/api/chat", json={"text": "bandingkan harga Sony WF-1000XM5"})
    body = resp.json()
    assert body["demo"] is True and body["simulated"] is True
    assert "Mode Demo — data simulasi" in body["reply"]["text"]
    offers = {o["marketplace"]: o for o in body["data"]["offers"]}
    assert offers["Tokopedia"]["total_rp"] == 3_699_000
    assert offers["Shopee"]["total_rp"] == 3_517_000
    assert offers["Blibli"]["total_rp"] == 3_899_000
    assert offers["Blibli"]["over_budget"] is True
    assert all(o["simulated"] is True for o in offers.values())

    card = body["approval"]
    assert card["status"] == "pending"
    assert card["amount_rp"] == 3_517_000
    assert len(card["content_hash"]) == 64

    decided = demo_client.post(
        f"/api/demo/approvals/{card['id']}/decide",
        json={"approve": True, "content_hash": card["content_hash"]},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert decided.json()["approval"]["execution"]["money_moved"] is False
    # Keputusan final: tidak bisa diputuskan ulang.
    again = demo_client.post(
        f"/api/demo/approvals/{card['id']}/decide",
        json={"approve": False, "content_hash": card["content_hash"]},
    )
    assert again.status_code == 409
    # Tercatat di audit dan rantai utuh.
    verify = demo_client.get("/api/audit/verify").json()
    assert verify["valid"] is True and verify["entries"] >= 4


def test_demo_replay_bills_approval_reject_changes_state(demo_client):
    _enter_demo(demo_client)
    body = demo_client.post("/api/chat", json={"text": "cek tagihan PLN dan PDAM"}).json()
    assert body["simulated"] is True
    bills = {b["kind"]: b for b in body["data"]["bills"]}
    assert bills["PLN"]["amount_rp"] == 487_500
    assert bills["PLN"]["due"] == "20 Des"
    assert bills["PDAM"]["amount_rp"] == 112_000
    assert bills["PDAM"]["flagged"] is True
    assert bills["PDAM"]["change_percent"] == 34
    card = body["approval"]
    # Jalur approval lama (/api/persetujuan) juga memutuskan kartu demo.
    decided = demo_client.post(
        f"/api/persetujuan/{card['id']}",
        data={"approve": "tidak", "content_hash": card["content_hash"]},
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "rejected"
    fetched = demo_client.get(f"/api/demo/approvals/{card['id']}").json()["approval"]
    assert fetched["status"] == "rejected"
    assert fetched["execution"]["prepared"] is False


def test_chat_history_persists_across_restart(demo_client, monkeypatch):
    _enter_demo(demo_client)
    demo_client.post("/api/chat", json={"text": "cek tagihan PLN"})
    cookies = dict(demo_client.cookies)
    # App baru (restart server), DB sama, cookie sesi sama.
    app2 = create_app()
    with TestClient(app2, cookies=cookies) as client2:
        messages = client2.get("/api/chat/messages").json()["messages"]
    texts = [m["text"] for m in messages]
    assert any("cek tagihan PLN" in t for t in texts)
    # Pesan selamat datang ikut persisten (teksnya berubah mengikuti
    # copy showcase; yang dibuktikan di sini daya tahannya).
    assert any("Halo, saya Puspa" in t for t in texts)


def _save_byok(client, base_url, key):
    saved = client.post(
        "/api/model-settings",
        json={
            "source": "byok",
            "provider": "openrouter",
            "base_url": base_url,
            "model": "mock-model",
        },
    )
    assert saved.status_code == 200, saved.text
    key_resp = client.post(
        "/api/model-settings/byok-key",
        json={"provider": "openrouter", "key": key},
    )
    assert key_resp.status_code == 200, key_resp.text
    assert key not in key_resp.text


def test_chat_byok_against_mock_provider(private_client):
    demo_client = private_client
    with MockProviderServer() as mock:
        _save_byok(demo_client, mock.url + "/v1", "test-byok-key-not-real")
        settings = demo_client.get("/api/model-settings").json()
        assert settings["has_byok_key"] is True
        assert "test-byok-key-not-real" not in repr(settings)
        resp = demo_client.post("/api/chat", json={"text": "halo model"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["simulated"] is False and body["demo"] is False
        # Mock membalas tool_call tanpa teks: balasan jujur soal itu,
        # usage provider tercatat apa adanya.
        assert "read_file" in body["reply"]["text"]
        assert body["usage"]["input_tokens"] == 10
        assert body["usage"]["output_tokens"] == 20
        assert body["usage"]["model"] == "mock-model"
        # Request benar-benar sampai ke provider dengan key user.
        request = mock.last_request()
        assert request["path"].endswith("/chat/completions")
        assert request["headers"]["authorization"] == "Bearer test-byok-key-not-real"
        sent = request["body"]["messages"]
        assert sent[0]["role"] == "system"
        assert any(m["content"] == "halo model" for m in sent)


def test_chat_stream_sse_status_and_final(private_client):
    demo_client = private_client
    with MockProviderServer() as mock:
        _save_byok(demo_client, mock.url + "/v1", "test-stream-key")
        resp = demo_client.post("/api/chat/stream", json={"text": "halo stream"})
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert '"step": "memanggil_model"' in resp.text
        assert '"type": "final"' in resp.text
        assert "read_file" in resp.text


def test_byok_key_isolated_between_users(private_client, make_user):
    _save_byok(private_client, "http://127.0.0.1:9/v1", "key-user-a-rahasia")
    assert private_client.get("/api/model-settings").json()["has_byok_key"] is True

    # User privat kedua tidak melihat key user A.
    other_user = make_user()
    app = create_app(test_user_id=other_user["user_id"])
    with TestClient(app) as other:
        settings = other.get("/api/model-settings").json()
        assert settings["has_byok_key"] is False
        assert "key-user-a-rahasia" not in repr(settings)


def test_bad_key_error_is_indonesian_not_500(private_client):
    demo_client = private_client
    # Port tertutup -> error jaringan berbahasa Indonesia, bukan 500.
    _save_byok(demo_client, "http://127.0.0.1:9/v1", "key-salah")
    resp = demo_client.post("/api/chat", json={"text": "halo"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error_kind"] in ("network_error", "provider_error")
    assert "key-salah" not in resp.text


def test_provider_error_mapping_401_vs_429():
    from puspa.pwa.demo_backend import provider_error

    kind401, msg401 = provider_error(401, "openrouter")
    kind429, msg429 = provider_error(429, "openrouter")
    assert kind401 == "invalid_key" and "ditolak" in msg401
    assert kind429 == "rate_limited" and "429" in msg429


def test_audit_tamper_detection(demo_client):
    _enter_demo(demo_client)
    demo_client.post("/api/chat", json={"text": "lihat keamanan dan audit ledger"})
    verify = demo_client.get("/api/audit/verify").json()
    assert verify["valid"] is True and verify["entries"] >= 3

    resp = demo_client.post("/api/demo/audit/tamper-test")
    assert resp.status_code == 200
    body = resp.json()
    assert body["simulated"] is True
    assert body["valid_before"] is True
    assert body["valid_after_tamper_on_copy"] is False
    assert body["broken"] == [body["tampered_entry_id"]]
    assert body["original_untouched"] is True
    # Data asli tetap utuh setelah uji.
    assert demo_client.get("/api/audit/verify").json()["valid"] is True


def test_manifest_demo_branding(demo_client):
    manifest = demo_client.get("/manifest.json").json()
    assert manifest["name"] == "PuspaBot"
    assert manifest["theme_color"] == "#D7404D"
    assert manifest["background_color"] == "#FFF5F2"
    icons = {icon["src"]: icon for icon in manifest["icons"]}
    assert icons["/static/icon-512.png"]["sizes"] == "512x512"
    assert icons["/static/icon-maskable-512.png"]["purpose"] == "maskable"


def test_rate_limit_chat(demo_client, monkeypatch):
    _enter_demo(demo_client)
    demo_client.app.state.chat_rate_limiter.limit = 2
    assert demo_client.post("/api/chat", json={"text": "satu"}).status_code == 200
    assert demo_client.post("/api/chat", json={"text": "dua"}).status_code == 200
    limited = demo_client.post("/api/chat", json={"text": "tiga"})
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_get_demo_start_shows_confirmation_not_session(demo_client):
    # GET polos tidak membuat sesi (anti CSRF/prefetch): halaman
    # konfirmasi berisi form POST; POST-nya yang masuk showcase.
    resp = demo_client.get("/demo/start", follow_redirects=False)
    assert resp.status_code == 200
    assert "/demo/start" in resp.text
    _enter_demo(demo_client)
    assert demo_client.get("/chat").status_code == 200


def test_model_test_connection_against_mock(private_client):
    demo_client = private_client
    with MockProviderServer() as mock:
        resp = demo_client.post(
            "/api/model-settings/test-connection",
            json={
                "provider": "openrouter",
                "base_url": mock.url + "/v1",
                "model": "mock-model",
                "key": "test-conn-key-not-real",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["status"] == "success"
        assert body["http_status"] == 200
        assert "test-conn-key-not-real" not in resp.text
        # Panggilan nyata: completion 1 token sampai ke provider.
        request = mock.last_request()
        assert request["path"].endswith("/chat/completions")
        assert request["body"]["max_tokens"] == 1
        assert request["headers"]["authorization"] == "Bearer test-conn-key-not-real"
    # Tanpa key: error Indonesia jelas, bukan 500.
    missing = demo_client.post(
        "/api/model-settings/test-connection",
        json={"provider": "openrouter", "model": "mock-model", "key": ""},
    )
    assert missing.status_code == 400
    assert missing.json()["ok"] is False
    assert "key" in missing.json()["error"].lower()


def test_decide_with_wrong_content_hash_is_rejected_and_stays_pending(demo_client):
    """Fault approval-diubah: hash kiriman klien tidak cocok -> 409,
    kartu tetap pending, lalu hash benar diterima."""
    _enter_demo(demo_client)
    body = demo_client.post("/api/chat", json={"text": "bandingkan harga Sony WF-1000XM5"}).json()
    card = body["approval"]
    wrong = demo_client.post(
        f"/api/demo/approvals/{card['id']}/decide",
        json={"approve": True, "content_hash": "0" * 64},
    )
    assert wrong.status_code == 409
    assert "tidak cocok" in wrong.json()["error"]
    still = demo_client.get(f"/api/demo/approvals/{card['id']}").json()["approval"]
    assert still["status"] == "pending"
    right = demo_client.post(
        f"/api/demo/approvals/{card['id']}/decide",
        json={"approve": True, "content_hash": card["content_hash"]},
    )
    assert right.status_code == 200
    assert right.json()["status"] == "approved"
