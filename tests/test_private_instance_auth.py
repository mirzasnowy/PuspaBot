"""Private Instance: register/login password HTTP, approval card dari
chat private + model mock, dan memory edit terbukti lewat HTTP.

Membuktikan end state: Argon2id di DB (bukan plaintext), register
hanya bootstrap pemilik di mode private (showcase/hosted menolak,
demo user kena deny-by-default), login generik, BYOK mock di private
melahirkan kartu approval exact-content yang bisa diputuskan pemilik
saja, dan fakta memori dibuat -> diedit -> terbaca versi baru +
masuk konteks model.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))

from mock_provider_server import MockProviderServer

from puspa.pwa.app import create_app

EMAIL = "pemilik@contoh.id"
PASSWORD = "password-pemilik-kuat"


@pytest.fixture
def private_app(monkeypatch, vault_master_key, test_dsn):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.delenv("PUSPA_ALLOW_REGISTRATION", raising=False)
    monkeypatch.setenv("PUSPA_SERVE_MODE", "local")
    monkeypatch.setenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", "1")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    return create_app()


def _register(client, email=EMAIL, password=PASSWORD):
    return client.post("/api/auth/register", json={"email": email, "password": password})


def _owner_client(app):
    client = TestClient(app)
    resp = _register(client)
    assert resp.status_code == 201, resp.text
    return client


# ------------------------------------------------------------------ auth


def test_register_bootstrap_then_login_logout(private_app, test_dsn):
    with TestClient(private_app) as client:
        assert client.get("/api/chat/messages").status_code == 401
        status = client.get("/api/demo/status").json()
        assert status["deployment_mode"] == "private"
        assert status["password_auth_enabled"] is True
        assert status["registration_open"] is True

        resp = _register(client)
        assert resp.status_code == 201, resp.text
        assert PASSWORD not in resp.text
        cookie = resp.headers.get("set-cookie", "")
        assert "puspa_sesi=" in cookie and "httponly" in cookie.lower()
        assert client.get("/api/chat/messages").status_code == 200
        assert client.get("/api/demo/status").json()["registration_open"] is False

    # Hash Argon2id di DB, bukan plaintext.
    from puspa.accounts.ports import _connect

    with _connect(test_dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM users WHERE email = %s", (EMAIL,))
        (password_hash,) = cur.fetchone()
    assert password_hash.startswith("$argon2id$")
    assert PASSWORD not in password_hash

    # Register kedua (orang asing) tertutup setelah ada pemilik.
    with TestClient(private_app) as stranger:
        resp = _register(stranger, email="asing@contoh.id")
        assert resp.status_code == 403
        assert resp.json()["error_kind"] == "registration_closed"
        assert stranger.get("/api/chat/messages").status_code == 401

        # Login salah vs email tidak dikenal: jawaban generik sama.
        wrong = stranger.post(
            "/api/auth/login", json={"email": EMAIL, "password": "password-salah-123"}
        )
        unknown = stranger.post(
            "/api/auth/login",
            json={"email": "tidak-ada@contoh.id", "password": "password-salah-123"},
        )
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()

        ok = stranger.post("/api/auth/login", json={"email": EMAIL.upper(), "password": PASSWORD})
        assert ok.status_code == 200, ok.text
        assert stranger.get("/api/chat/messages").status_code == 200
        assert stranger.post("/api/auth/logout").status_code == 200
        assert stranger.get("/api/chat/messages").status_code == 401


def test_register_validation_and_csrf_guards(private_app):
    with TestClient(private_app) as client:
        assert _register(client, email="bukan-email").status_code == 400
        assert _register(client, password="pendek").status_code == 400
        assert _register(client, email="demo-x@demo.puspabot.local").status_code == 400
        # Form sederhana (login-CSRF) ditolak: JSON saja.
        form = client.post("/api/auth/register", data={"email": EMAIL, "password": PASSWORD})
        assert form.status_code == 415
        # Origin lintas host ditolak.
        cross = client.post(
            "/api/auth/register",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"origin": "https://jahat.example"},
        )
        assert cross.status_code == 403
        # Tidak ada akun yang lahir dari percobaan di atas.
        assert client.get("/api/demo/status").json()["registration_open"] is True


def test_allow_registration_env_opens_second_account(private_app, monkeypatch):
    owner = _owner_client(private_app)
    monkeypatch.setenv("PUSPA_ALLOW_REGISTRATION", "1")
    with TestClient(private_app) as second:
        assert _register(second, email="kedua@contoh.id").status_code == 201
        dup = TestClient(private_app)
        assert _register(dup, email="kedua@contoh.id").status_code == 409
    owner.close()


def test_showcase_and_hosted_refuse_password_auth(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("PUSPA_SERVE_MODE", "local")
    app = create_app()
    with TestClient(app) as client:
        # Stranger di showcase tidak bisa membuat akun password.
        assert _register(client).status_code == 403
        login = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert login.status_code == 403
        # User demo pun kena deny-by-default untuk jalur auth.
        assert client.post("/demo/start", follow_redirects=False).status_code == 303
        assert _register(client).status_code == 403
        assert (
            client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code
            == 403
        )
        # BYOK tetap ditolak di showcase.
        assert (
            client.post(
                "/api/model-settings/byok-key",
                json={"provider": "openrouter", "key": "sk-jangan-simpan"},
            ).status_code
            == 403
        )

    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.setenv("PUSPA_SERVE_MODE", "hosted")
    hosted = create_app()
    with TestClient(hosted) as client:
        assert _register(client).status_code == 403
        assert client.get("/api/demo/status").json()["password_auth_enabled"] is False


def test_showcase_never_uses_preseeded_byok_key(monkeypatch, vault_master_key, make_user, test_dsn):
    """Key yang terlanjur ada di vault tidak dipakai chat showcase."""
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.delenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", raising=False)
    from puspa.accounts.vault import put as vault_put
    from puspa.pwa.model_settings import ModelSelection, save_selection

    user = make_user()
    vault_put(user["user_id"], "byok:openrouter", "sk-lama-di-vault", dsn=test_dsn)
    save_selection(
        user["user_id"],
        ModelSelection(
            source="byok",
            provider="openrouter",
            base_url="https://openrouter.ai/api/v1",
            model="mock-model",
        ),
        dsn=test_dsn,
    )
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        body = client.post("/api/chat", json={"text": "halo apa kabar"}).json()
        assert body["needs_key"] is True
        assert "showcase" in body["reply"]["text"].lower()


# ------------------------------------------------- approval dari chat mock


def _save_byok_mock(client, mock):
    saved = client.post(
        "/api/model-settings",
        json={
            "source": "byok",
            "provider": "openrouter",
            "base_url": mock.url + "/v1",
            "model": "mock-model",
        },
    )
    assert saved.status_code == 200, saved.text
    key = client.post(
        "/api/model-settings/byok-key",
        json={"provider": "openrouter", "key": "test-private-key-not-real"},
    )
    assert key.status_code == 200, key.text


def test_private_chat_mock_tool_call_births_approval_card(private_app, monkeypatch):
    owner = _owner_client(private_app)
    with MockProviderServer() as mock:
        _save_byok_mock(owner, mock)
        # Teks netral: regex aksi-sensitif chat ("baca file ...")
        # membuat kartu read_file sendiri sebelum model dipanggil;
        # tes ini membuktikan kartu dari tool_call model.
        resp = owner.post("/api/chat", json={"text": "halo model"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["demo"] is False and body["simulated"] is False
        card = body["approval"]
        assert card is not None
        assert card["kind"] == "model_tool_call"
        assert card["target"] == "read_file"
        assert card["status"] == "pending"
        assert card["demo"] is False and card["simulated"] is False
        assert card["content"]["tool"] == "read_file"
        assert card["content"]["arguments"] == {"path": "/tmp/contoh.txt"}
        assert len(card["content_hash"]) == 64
        assert "read_file" in body["reply"]["text"]

        # Kartu terbaca dari daftar approval milik pemilik.
        listed = owner.get("/api/demo/approvals").json()["approvals"]
        assert [c["id"] for c in listed] == [card["id"]]

        # User lain tidak bisa melihat/memutuskan kartu ini.
        monkeypatch.setenv("PUSPA_ALLOW_REGISTRATION", "1")
        with TestClient(private_app) as other:
            assert _register(other, email="kedua@contoh.id").status_code == 201
            assert other.get(f"/api/demo/approvals/{card['id']}").status_code == 404
            assert (
                other.post(
                    f"/api/demo/approvals/{card['id']}/decide", json={"approve": True}
                ).status_code
                == 404
            )

        # Hash salah ditolak, kartu tetap pending; hash benar diterima.
        wrong = owner.post(
            f"/api/demo/approvals/{card['id']}/decide",
            json={"approve": True, "content_hash": "0" * 64},
        )
        assert wrong.status_code == 409
        decided = owner.post(
            f"/api/demo/approvals/{card['id']}/decide",
            json={"approve": True, "content_hash": card["content_hash"]},
        )
        assert decided.status_code == 200, decided.text
        approval = decided.json()["approval"]
        # Setuju menjalankan executor aman: read_file path server
        # (/tmp/contoh.txt) ditolak jujur sebagai failed, bukan
        # mengaku selesai dan bukan diam di approved.
        assert approval["status"] == "failed"
        assert approval["execution"]["executed"] is False
        assert approval["execution"]["money_moved"] is False
        assert approval["execution"]["simulated"] is False
        assert owner.get("/api/audit/verify").json()["valid"] is True
    owner.close()


# ------------------------------------------------------------ memory edit


def test_private_memory_create_edit_read_and_model_context(private_app, monkeypatch):
    owner = _owner_client(private_app)
    created = owner.post(
        "/api/memory/facts",
        json={"key": "domisili", "content": "Tinggal di Tangerang."},
    )
    assert created.status_code == 200, created.text
    fact = created.json()["fact"]
    assert fact["key"] == "domisili"
    assert fact["content"] == "Tinggal di Tangerang."
    assert fact["status"] == "active"

    edited = owner.patch(
        f"/api/memory/facts/{fact['id']}",
        json={"content": "Tinggal di Tangerang Selatan."},
    )
    assert edited.status_code == 200, edited.text
    new_fact = edited.json()["fact"]
    assert new_fact["id"] != fact["id"]
    assert new_fact["content"] == "Tinggal di Tangerang Selatan."

    listed = owner.get("/api/memory").json()["facts"]
    contents = [f["content"] for f in listed]
    assert "Tinggal di Tangerang Selatan." in contents
    assert "Tinggal di Tangerang." not in contents

    detail = owner.get(f"/api/memory/facts/{new_fact['id']}").json()
    history = {f["content"]: f["status"] for f in detail["history"]}
    assert history["Tinggal di Tangerang."] == "superseded"
    assert history["Tinggal di Tangerang Selatan."] == "active"

    # User lain tidak bisa membaca/mengedit fakta pemilik.
    monkeypatch.setenv("PUSPA_ALLOW_REGISTRATION", "1")
    with TestClient(private_app) as other:
        assert _register(other, email="kedua@contoh.id").status_code == 201
        assert other.get(f"/api/memory/facts/{new_fact['id']}").status_code == 404
        assert (
            other.patch(
                f"/api/memory/facts/{new_fact['id']}", json={"content": "dibajak"}
            ).status_code
            == 404
        )
        assert other.get("/api/memory").json()["facts"] == []

    # Fakta hasil edit masuk konteks system model (chat private+mock).
    with MockProviderServer() as mock:
        _save_byok_mock(owner, mock)
        resp = owner.post("/api/chat", json={"text": "saya tinggal di mana?"})
        assert resp.status_code == 200, resp.text
        sent = mock.last_request()["body"]["messages"]
        system = sent[0]["content"]
        assert "Tinggal di Tangerang Selatan." in system
        assert "Tinggal di Tangerang.\n" not in system
    owner.close()


def test_auth_rate_limit_and_trust_proxy_opt_out(private_app, monkeypatch):
    owner = _owner_client(private_app)
    owner.post("/api/auth/logout")
    private_app.state.auth_rate_limiter.limit = 2
    private_app.state.auth_rate_limiter._hits.clear()
    # XFF dipalsukan berganti-ganti: tanpa opt-out tiap IP palsu lolos,
    # dengan PUSPA_TRUST_PROXY=0 semuanya dihitung dari IP koneksi.
    monkeypatch.setenv("PUSPA_TRUST_PROXY", "0")
    with TestClient(private_app) as client:
        for i in range(2):
            resp = client.post(
                "/api/auth/login",
                json={"email": EMAIL, "password": "password-salah-123"},
                headers={"x-forwarded-for": f"203.0.113.{i}"},
            )
            assert resp.status_code == 401
        limited = client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"x-forwarded-for": "203.0.113.99"},
        )
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers
    owner.close()


def test_private_chat_executes_offered_memory_recall_and_returns_result(private_app, monkeypatch):
    owner = _owner_client(private_app)
    created = owner.post(
        "/api/memory/facts",
        json={"key": "domisili", "content": "Tinggal di Tangerang Selatan."},
    )
    assert created.status_code == 200, created.text
    saved = owner.post(
        "/api/model-settings",
        json={"source": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "mock"},
    )
    assert saved.status_code == 200, saved.text

    calls = []

    class Result:
        provider = "mock"
        model = "mock"
        input_tokens = 1
        output_tokens = 1
        cost_rp = None

        def __init__(self, text="", tool_calls=None):
            self.text = text
            self.tool_calls = tool_calls or []

    def fake_complete(**kwargs):
        calls.append(kwargs)
        assert kwargs["tools"][0]["function"]["name"] == "memory_recall"
        if len(calls) == 1:
            return Result(
                tool_calls=[
                    {
                        "id": "call-memory-1",
                        "name": "memory_recall",
                        "arguments": {"query": "Tangerang Selatan domisili"},
                    }
                ]
            )
        tool_messages = [m for m in kwargs["messages"] if m["role"] == "tool"]
        assert len(tool_messages) == 1
        assert "Tinggal di Tangerang Selatan." in tool_messages[0]["content"]
        return Result(text="Kamu tinggal di Tangerang Selatan.")

    monkeypatch.setattr("puspa.pwa.model_settings.complete_with_selection", fake_complete)
    resp = owner.post("/api/chat", json={"text": "saya tinggal di mana?"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["reply"]["text"] == "Kamu tinggal di Tangerang Selatan."
    assert len(calls) == 2
    owner.close()
