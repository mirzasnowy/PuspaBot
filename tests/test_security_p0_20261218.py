"""Regresi audit P0 18 Dec 2026: gate Google, demo fail-closed,
SSRF strict, CSRF Origin, ownership operator, batas upload."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app


def test_google_login_rejected_in_showcase(monkeypatch):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("PUSPA_GOOGLE_CLIENT_ID", "x")
    app = create_app(test_user_id=None)
    with TestClient(app) as client:
        assert client.get("/auth/google", follow_redirects=False).status_code == 403
        assert (
            client.get("/auth/google/callback?code=a&state=b", follow_redirects=False).status_code
            == 403
        )


def test_is_demo_user_raises_on_db_error(monkeypatch):
    from puspa.pwa import demo_backend
    from puspa.pwa.demo_backend import DemoCheckError, is_demo_user

    def boom(dsn=None):
        raise OSError("db down")

    monkeypatch.setattr(demo_backend, "ensure_demo_schema", boom)
    with pytest.raises(DemoCheckError):
        is_demo_user("u1")


def test_capability_route_ssrf_strict_in_demo(monkeypatch):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    from puspa.pwa.capability_routing import validate_base_url as cap_validate
    from puspa.pwa.voice_settings import validate_base_url as voice_validate

    for validate in (cap_validate, voice_validate):
        with pytest.raises(ValueError):
            validate("http://169.254.169.254/latest/meta-data/")
        with pytest.raises(ValueError):
            validate("https://127.0.0.1:11434")


def test_csrf_cross_origin_mutation_rejected(make_user):
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        resp = client.post("/api/logout", headers={"Origin": "https://evil.example"})
        assert resp.status_code == 403
        resp = client.post("/api/logout", headers={"Sec-Fetch-Site": "same-site"})
        assert resp.status_code == 403


def test_body_too_large_rejected(make_user):
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat",
            content=b"x" * (33 * 1024 * 1024),
            headers={"Content-Type": "text/plain"},
        )
        assert resp.status_code == 413


def test_docs_openapi_closed_and_friendly_404(monkeypatch):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    app = create_app(test_user_id=None)
    with TestClient(app) as client:
        for path in ("/docs", "/redoc", "/openapi.json", "/metrics"):
            assert client.get(path).status_code == 404, path
        page = client.get("/halaman-tidak-ada")
        assert page.status_code == 404
        assert "tidak ditemukan" in page.text.lower()
        api = client.get("/api/tidak-ada")
        assert api.status_code == 404
        assert "tidak ditemukan" in api.json()["error"].lower()
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["deployment_mode"] == "showcase"
        assert "observability" not in body
        assert "serve_mode" not in body
        assert "embedding" not in body


def test_demo_status_label_matches_deployment_mode(monkeypatch):
    monkeypatch.delenv("PUSPA_DEMO_MODE", raising=False)
    app = create_app(test_user_id=None)
    with TestClient(app) as client:
        body = client.get("/api/demo/status").json()
        assert body["deployment_mode"] == "private"
        assert body["demo_mode"] is False
        assert "Mode Demo" not in body["label"]
        assert "Privat" in body["label"]
