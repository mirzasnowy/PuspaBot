"""Tes keamanan demo/showcase (17 Des 2026).

Membuktikan: diagnostics tidak bocor antar user, user demo
deny-by-default (allowlist), error vault jujur tanpa detail
internal, showcase menolak menyimpan BYOK key (instance privat
non-demo tetap bisa), guard SSRF base URL BYOK, dan approval
legacy owner-check + expiry.
"""

import socket
import time

import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app
from puspa.pwa.model_settings import validate_provider_base_url


@pytest.fixture
def demo_app(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("PUSPA_SERVE_MODE", "local")
    monkeypatch.delenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", raising=False)
    return create_app()


@pytest.fixture
def demo_client(demo_app):
    with TestClient(demo_app) as client:
        resp = client.post("/demo/start", follow_redirects=False)
        assert resp.status_code == 303
        yield client


def _second_demo_client(app):
    client = TestClient(app)
    resp = client.post("/demo/start", follow_redirects=False)
    assert resp.status_code == 303
    return client


# ---------------------------------------------------------- 1 diagnostics


def test_diagnostics_guest_403_and_no_other_user_chat(demo_client, demo_app):
    demo_client.post("/api/chat", json={"text": "rahasia-user-a-xyz"})
    other = _second_demo_client(demo_app)
    resp = other.get("/api/diagnostics/export")
    assert resp.status_code == 403
    assert "rahasia-user-a-xyz" not in resp.text
    assert demo_client.get("/api/diagnostics/export").status_code == 403


def test_diagnostics_log_lines_filtered_per_user():
    from puspa.pwa.diagnostics_api import _own_log_lines

    events = [
        {"type": "user_message", "content": {"sender": "user-a", "text": "milik a"}},
        {"type": "user_message", "content": {"sender": "user-b", "text": "milik b"}},
        {"type": "gateway_decision", "content": {"text": "tanpa pemilik"}},
        {"type": "agent_message", "user_id": "user-a", "content": {"text": "balasan a"}},
    ]
    lines = _own_log_lines("user-a", events)
    joined = "\n".join(lines)
    assert "milik a" in joined and "balasan a" in joined
    assert "milik b" not in joined
    assert "tanpa pemilik" not in joined


# ------------------------------------------------- 2 demo deny-by-default


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/computer/allowlist"),
        ("POST", "/api/computer/allowlist"),
        ("DELETE", "/api/computer/allowlist/someapp"),
        ("GET", "/api/computer/stop"),
        ("POST", "/api/computer/stop"),
        ("POST", "/api/computer/stop/clear"),
        ("GET", "/api/admin/config"),
        ("POST", "/api/admin/sessions/revoke-all"),
        ("GET", "/api/operator/status"),
        ("GET", "/admin"),
        ("GET", "/api/diagnostics/export"),
        ("GET", "/api/providers"),
        ("POST", "/api/providers/xai/login/start"),
        ("POST", "/api/konektor/gmail"),
        ("GET", "/api/routing"),
        ("POST", "/api/routing/key"),
        ("GET", "/api/voice/settings"),
        ("POST", "/api/voice/key"),
        ("GET", "/api/telemetry/settings"),
        ("POST", "/api/telemetry/settings"),
        ("POST", "/api/stop-all"),
        ("GET", "/api/autonomy-dial"),
        ("POST", "/api/agen"),
        ("POST", "/api/tugas"),
        ("GET", "/api/rooms"),
        ("POST", "/api/hub/install"),
        ("GET", "/api/missions"),
        ("GET", "/office"),
        ("GET", "/connectors"),
        ("GET", "/diagnostics"),
        ("GET", "/sse"),
    ],
)
def test_demo_user_denied_by_default(demo_client, method, path):
    resp = demo_client.request(method, path, json={})
    assert resp.status_code == 403, f"{method} {path} -> {resp.status_code}"


def test_demo_user_allowed_surface_still_works(demo_client):
    assert demo_client.get("/api/chat/messages").status_code == 200
    assert demo_client.get("/api/demo/status").status_code == 200
    assert demo_client.get("/api/demo/approvals").status_code == 200
    assert demo_client.get("/api/audit/verify").status_code == 200
    assert demo_client.get("/api/audit/entries").status_code == 200
    settings = demo_client.get("/api/model-settings")
    assert settings.status_code == 200
    assert settings.json()["byok_storage_enabled"] is True
    assert demo_client.get("/chat").status_code == 200
    assert demo_client.get("/settings").status_code == 200
    assert demo_client.get("/memory").status_code == 200


# ------------------------------------------------------- 3 vault + showcase


def test_showcase_saves_byok_key_for_session_only(demo_client, monkeypatch):
    saved = demo_client.post(
        "/api/model-settings",
        json={
            "source": "byok",
            "provider": "groq",
            "base_url": "https://api.groq.com/openai/v1",
            "model": "openai/gpt-oss-20b",
        },
    )
    assert saved.status_code == 200, saved.text
    resp = demo_client.post(
        "/api/model-settings/byok-key",
        json={"provider": "groq", "key": "sk-rahasia-sesi"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["session_only"] is True
    assert "sk-rahasia-sesi" not in resp.text
    settings = demo_client.get("/api/model-settings").json()
    assert settings["has_byok_key"] is True
    assert settings["byok_storage_enabled"] is True
    assert settings["byok_session_only"] is True
    assert "sk-rahasia-sesi" not in repr(settings)
    status = demo_client.get("/api/demo/status").json()
    assert status["byok_storage_enabled"] is True
    assert status["has_byok_key"] is True
    assert status["model_ready"] is True

    # Chat memakai key sesi itu ke model asli (provider dimock di
    # batas jaringan saja; alur app/session/key nyata).
    from puspa.router.complete import CompletionResult

    seen = {}

    def fake_complete(messages, **kwargs):
        seen.update(kwargs)
        return CompletionResult(
            text="Halo, saya Puspa.",
            provider=kwargs.get("provider") or "groq",
            model=kwargs.get("model") or "openai/gpt-oss-20b",
            input_tokens=3,
            output_tokens=4,
            cost_rp=0,
            tool_calls=[],
        )

    monkeypatch.setattr("puspa.router.complete.complete_messages", fake_complete)
    chat = demo_client.post("/api/chat", json={"text": "halo"})
    assert chat.status_code == 200, chat.text
    assert chat.json()["reply"]["text"] == "Halo, saya Puspa."
    assert seen["api_key"] == "sk-rahasia-sesi"
    assert "sk-rahasia-sesi" not in chat.text


def test_showcase_test_connection_uses_session_key(demo_client, monkeypatch):
    demo_client.post(
        "/api/model-settings/byok-key",
        json={"provider": "groq", "key": "sk-sekali-pakai"},
    )
    from puspa.router.complete import CompletionResult

    seen = {}

    def fake_complete(messages, **kwargs):
        seen.update(kwargs)
        return CompletionResult(
            text="OK",
            provider="groq",
            model=kwargs.get("model") or "openai/gpt-oss-20b",
            input_tokens=1,
            output_tokens=1,
            cost_rp=0,
            tool_calls=[],
        )

    monkeypatch.setattr("puspa.router.complete.complete_messages", fake_complete)
    resp = demo_client.post(
        "/api/model-settings/test-connection",
        json={
            "provider": "groq",
            "base_url": "https://api.groq.com/openai/v1",
            "model": "openai/gpt-oss-20b",
            "key": "",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    assert seen["api_key"] == "sk-sekali-pakai"
    assert "sk-sekali-pakai" not in resp.text


def test_private_non_demo_can_save_byok_key(monkeypatch, make_user, vault_master_key):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.setenv("PUSPA_SERVE_MODE", "local")
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        resp = client.post(
            "/api/model-settings/byok-key",
            json={"provider": "openrouter", "key": "sk-privat-milik-sendiri"},
        )
        assert resp.status_code == 200, resp.text
        assert "sk-privat-milik-sendiri" not in resp.text
        saved = client.post(
            "/api/model-settings",
            json={"source": "byok", "provider": "openrouter", "model": "mock-model"},
        )
        assert saved.status_code == 200
        settings = client.get("/api/model-settings").json()
        assert settings["has_byok_key"] is True
        assert settings["vault_ready"] is True
        assert settings["byok_storage_enabled"] is True
        assert "sk-privat-milik-sendiri" not in repr(settings)


def test_vault_not_ready_error_is_honest_without_internal_detail(monkeypatch, make_user):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.delenv("PUSPA_VAULT_MASTER_KEY", raising=False)
    monkeypatch.delenv("PUSPA_VAULT_MASTER_KEY_FILE", raising=False)
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        settings = client.get("/api/model-settings")
        assert settings.status_code == 200
        assert settings.json()["vault_ready"] is False
        resp = client.post(
            "/api/model-settings/byok-key",
            json={"provider": "openrouter", "key": "sk-apa-pun"},
        )
        assert resp.status_code == 503
        body = resp.json()
        assert body["error_kind"] == "vault_not_ready"
        assert body["vault_ready"] is False
        assert "belum siap" in body["error"]
        assert "PUSPA_VAULT" not in resp.text
        assert "master key" not in resp.text.lower()
        assert "sk-apa-pun" not in resp.text
        deleted = client.delete("/api/model-settings/byok-key?provider=openrouter")
        assert deleted.status_code == 503
        assert "PUSPA_VAULT" not in deleted.text


# ------------------------------------------------------------------ 4 SSRF


def test_ssrf_known_provider_requires_official_https_host(monkeypatch):
    monkeypatch.delenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", raising=False)
    assert validate_provider_base_url("openrouter", "") == "https://openrouter.ai/api/v1"
    assert validate_provider_base_url("anthropic", "") == "https://api.anthropic.com/v1"
    assert (
        validate_provider_base_url("openrouter", "https://openrouter.ai/api/v1")
        == "https://openrouter.ai/api/v1"
    )
    for bad in (
        "http://127.0.0.1:8000/v1",
        "https://127.0.0.1/v1",
        "http://openrouter.ai/api/v1",
        "https://openrouter.ai.evil.example/v1",
        "https://evil.example/v1",
        "https://openrouter.ai:8443/api/v1",
    ):
        with pytest.raises(ValueError):
            validate_provider_base_url("openrouter", bad)


def test_ssrf_custom_requires_https_public_host(monkeypatch):
    monkeypatch.delenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", raising=False)
    for bad in (
        "",
        "http://api.example.com/v1",
        "https://127.0.0.1/v1",
        "https://10.0.0.5/v1",
        "https://192.168.1.1/v1",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/v1",
        "https://localhost/v1",
        "https://metadata.google.internal/v1",
    ):
        with pytest.raises(ValueError):
            validate_provider_base_url("custom-provider", bad)

    def fake_public(host, port, proto=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public)
    assert (
        validate_provider_base_url("custom-provider", "https://api.example.com/v1")
        == "https://api.example.com/v1"
    )

    def fake_mixed(host, port, proto=0):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", port)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_mixed)
    with pytest.raises(ValueError):
        validate_provider_base_url("custom-provider", "https://api.example.com/v1")


def test_ssrf_local_provider_denied_in_demo_context(monkeypatch):
    monkeypatch.delenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", raising=False)
    with pytest.raises(ValueError):
        validate_provider_base_url("ollama", "http://localhost:11434/v1", allow_local=False)
    assert (
        validate_provider_base_url("ollama", "http://localhost:11434/v1", allow_local=True)
        == "http://localhost:11434/v1"
    )


def test_ssrf_test_connection_loopback_rejected_in_demo(demo_client):
    resp = demo_client.post(
        "/api/model-settings/test-connection",
        json={
            "provider": "openrouter",
            "base_url": "http://127.0.0.1:8000/v1",
            "model": "mock-model",
            "key": "sk-apa-pun",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error_kind"] == "invalid_base_url"
    # Provider tak dikenal tanpa base URL: error jelas, bukan probe.
    resp = demo_client.post(
        "/api/model-settings/test-connection",
        json={"provider": "provider-aneh", "key": "sk-apa-pun"},
    )
    assert resp.status_code == 400
    assert "Base URL wajib" in resp.json()["error"]


def test_ssrf_chat_completion_path_also_guarded(monkeypatch, make_user, vault_master_key):
    """Seleksi lama berisi base URL loopback tidak boleh lolos ke
    jalur chat completion di konteks demo."""
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.delenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", raising=False)
    from puspa.accounts.vault import put as vault_put
    from puspa.pwa.model_settings import ModelSelection, resolve_completion_kwargs

    user = make_user()
    vault_put(user["user_id"], "byok:openrouter", "sk-lama")
    selection = ModelSelection(
        source="byok",
        provider="openrouter",
        base_url="http://127.0.0.1:8000/v1",
        model="mock-model",
    )
    with pytest.raises(ValueError):
        resolve_completion_kwargs(user["user_id"], selection)


def test_demo_cannot_save_local_model_selection(demo_client):
    resp = demo_client.post(
        "/api/model-settings",
        json={"source": "local", "base_url": "http://localhost:11434/v1"},
    )
    assert resp.status_code == 400
    resp = demo_client.post(
        "/api/model-settings",
        json={
            "source": "byok",
            "provider": "openrouter",
            "base_url": "http://127.0.0.1:8000/v1",
        },
    )
    assert resp.status_code == 400


# ----------------------------------------------------- 5 legacy approval


def test_legacy_approval_owner_check(demo_client, demo_app):
    owner_id = next(iter(demo_app.state.demo_user_ids))
    card = demo_app.state.approval_store.create(
        owner_id,
        kind="test",
        target="test",
        amount_rp=0,
        content={"action": "test"},
    )
    demo_app.state.approval[card["id"]] = {
        "request_id": card["id"],
        "user_id": owner_id,
        "status": "pending",
        "content_hash": card["content_hash"],
        "presented_at": time.time(),
        "expires_at": time.time() + 3600,
    }
    other = _second_demo_client(demo_app)
    resp = other.post(f"/api/persetujuan/{card['id']}", data={"approve": "ya"})
    assert resp.status_code == 404
    # Kartu tetap pending untuk pemiliknya.
    fetched = demo_client.get(f"/api/demo/approvals/{card['id']}").json()["approval"]
    assert fetched["status"] == "pending"
    # Pemilik bisa memutuskan lewat jalur legacy.
    decided = demo_client.post(
        f"/api/persetujuan/{card['id']}",
        data={"approve": "ya", "content_hash": card["content_hash"]},
    )
    assert decided.status_code == 200
    # kind "test" tidak punya executor aman: Setuju berakhir failed
    # jujur (tidak dijalankan), bukan approved menggantung.
    assert decided.json()["status"] == "failed"
    assert decided.json()["approval"]["execution"]["executed"] is False


def test_legacy_approval_expiry_and_no_owner(demo_client, demo_app):
    owner_id = next(iter(demo_app.state.demo_user_ids))
    demo_app.state.approval["legacy-expired"] = {
        "request_id": "legacy-expired",
        "user_id": owner_id,
        "status": "pending",
        "presented_at": time.time() - 90000,
        "expires_at": time.time() - 10,
    }
    resp = demo_client.post("/api/persetujuan/legacy-expired", data={"approve": "ya"})
    assert resp.status_code == 409
    assert "kedaluwarsa" in resp.json()["error"]

    demo_app.state.approval["legacy-no-owner"] = {
        "request_id": "legacy-no-owner",
        "status": "pending",
        "presented_at": time.time(),
    }
    resp = demo_client.post("/api/persetujuan/legacy-no-owner", data={"approve": "ya"})
    assert resp.status_code == 404


# ------------------------------------------------------------ bonus fixes


def test_get_demo_start_is_confirmation_not_session(demo_app):
    with TestClient(demo_app) as client:
        resp = client.get("/demo/start", follow_redirects=False)
        assert resp.status_code == 200
        assert 'method="post"' in resp.text
        assert 'action="/demo/start"' in resp.text
        assert "puspa_sesi" not in resp.headers.get("set-cookie", "")
        # Belum masuk: API tetap tertutup.
        assert client.get("/api/chat/messages").status_code == 401


def test_logout_revokes_session(demo_client):
    assert demo_client.get("/api/chat/messages").status_code == 200
    assert demo_client.post("/api/logout").status_code == 200
    assert demo_client.get("/api/chat/messages").status_code == 401


def test_security_headers_present(demo_client):
    resp = demo_client.get("/health")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "same-origin"
    assert "frame-ancestors 'self'" in resp.headers["content-security-policy"]


def test_audit_payload_capped_at_500_chars():
    from puspa.pwa.demo_backend import _cap_audit_value

    capped = _cap_audit_value({"text": "x" * 2000, "nested": {"y": "z" * 900}})
    assert len(capped["text"]) == 500
    assert len(capped["nested"]["y"]) == 500


def test_rate_limit_uses_first_forwarded_for(demo_app):
    demo_app.state.demo_rate_limiter.limit = 1
    with TestClient(demo_app) as first:
        resp = first.post(
            "/demo/start",
            headers={"x-forwarded-for": "203.0.113.7, 10.0.0.1"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
    with TestClient(demo_app) as second:
        resp = second.post(
            "/demo/start",
            headers={"x-forwarded-for": "203.0.113.7, 10.0.0.2"},
            follow_redirects=False,
        )
        assert resp.status_code == 429
    with TestClient(demo_app) as third:
        resp = third.post(
            "/demo/start",
            headers={"x-forwarded-for": "203.0.113.8"},
            follow_redirects=False,
        )
        assert resp.status_code == 303


def test_session_expiry_server_side(demo_client, demo_app, test_dsn):
    from puspa.accounts.ports import _connect

    with _connect(test_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sessions SET created_at = %s",
                ("2020-01-01T00:00:00+00:00",),
            )
        conn.commit()
    assert demo_client.get("/api/chat/messages").status_code == 401


def test_deployment_mode_capabilities_single_source():
    from puspa.pwa.deployment_mode import (
        DeploymentMode,
        capabilities_for,
        resolve_deployment_mode,
    )

    assert resolve_deployment_mode(demo_mode=True, serve_mode="local") is DeploymentMode.SHOWCASE
    assert (
        resolve_deployment_mode(demo_mode=False, serve_mode="local", is_demo_user=True)
        is DeploymentMode.SHOWCASE
    )
    assert resolve_deployment_mode(demo_mode=False, serve_mode="hosted") is DeploymentMode.HOSTED
    assert resolve_deployment_mode(demo_mode=False, serve_mode="local") is DeploymentMode.PRIVATE

    showcase = capabilities_for(DeploymentMode.SHOWCASE)
    assert showcase.can_chat and showcase.can_demo_approvals and showcase.can_own_audit
    assert not showcase.can_store_byok_key
    assert showcase.can_test_byok_key
    assert showcase.can_use_session_byok_key
    assert not showcase.can_diagnostics
    assert not showcase.can_computer
    assert not showcase.can_operator_admin
    assert showcase.ssrf_strict and not showcase.local_model_allowed

    private = capabilities_for(DeploymentMode.PRIVATE)
    assert private.can_store_byok_key and private.can_diagnostics and private.can_computer
    assert not private.ssrf_strict and private.local_model_allowed

    hosted = capabilities_for(DeploymentMode.HOSTED)
    assert hosted.can_store_byok_key and hosted.can_diagnostics
    assert not hosted.can_computer and hosted.ssrf_strict


def test_startup_config_problems_by_mode():
    from puspa.pwa.deployment_mode import startup_config_problems

    # Showcase tanpa vault key boleh jalan (key ditolak di sana).
    assert (
        startup_config_problems(demo_mode=True, serve_mode="local", vault_ready=False, env={}) == []
    )
    # Private tanpa vault key: masalah jelas untuk operator.
    problems = startup_config_problems(
        demo_mode=False, serve_mode="local", vault_ready=False, env={}
    )
    assert len(problems) == 1 and "Vault belum siap" in problems[0]
    # Showcase + seam matikan guard SSRF = fatal.
    problems = startup_config_problems(
        demo_mode=True,
        serve_mode="local",
        vault_ready=True,
        env={"PUSPA_BYOK_ALLOW_LOCAL_BASE_URL": "1"},
    )
    assert problems and problems[0].startswith("FATAL:")


def test_startup_refuses_showcase_with_ssrf_seam(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("PUSPA_BYOK_ALLOW_LOCAL_BASE_URL", "1")
    with pytest.raises(RuntimeError, match="menolak start"):
        create_app()


def test_startup_private_without_vault_logs_problem_and_require_fails(monkeypatch):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    monkeypatch.delenv("PUSPA_VAULT_MASTER_KEY", raising=False)
    monkeypatch.delenv("PUSPA_VAULT_MASTER_KEY_FILE", raising=False)
    monkeypatch.delenv("PUSPA_REQUIRE_VAULT_KEY", raising=False)
    app = create_app()
    assert app.state.config_problems
    assert "Vault belum siap" in app.state.config_problems[0]
    monkeypatch.setenv("PUSPA_REQUIRE_VAULT_KEY", "1")
    with pytest.raises(RuntimeError, match="menolak start"):
        create_app()
