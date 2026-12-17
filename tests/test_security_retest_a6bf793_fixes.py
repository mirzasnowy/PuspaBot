"""Regresi security retest a6bf793 item 1,4,5,6,7,8,9 (18 Dec 2026)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app
from puspa.turns.loop import TurnLoop
from puspa.turns.messages import InternalMessage
from puspa.turns.turn_api import ModelReply


def _tool_reply(name, arguments=None):
    return ModelReply(
        text="",
        tool_calls=[{"id": "c1", "name": name, "arguments": arguments or {}}],
        input_tokens=1,
        output_tokens=1,
    )


def _offered(name):
    return [{"type": "function", "function": {"name": name, "parameters": {}}}]


# 1 Google email_verified + sub binding ------------------------------------


def _google_login(monkeypatch, test_dsn, payload):
    from puspa.auth import google_oauth

    monkeypatch.setenv("PUSPA_GOOGLE_ALLOWED_EMAILS", "owner@contoh.id")
    monkeypatch.setattr(
        google_oauth, "exchange_code", lambda *a, **k: {"access_token": "x", "id_token": "y"}
    )
    monkeypatch.setattr(google_oauth, "verify_id_token", lambda *a, **k: payload)
    monkeypatch.setattr(google_oauth, "store_tokens", lambda *a, **k: None)
    return google_oauth.complete_google_login(
        "code", "verifier", "cid", "secret", "https://contoh.id/cb", {}, dsn=test_dsn
    )


def test_google_unverified_email_rejected(monkeypatch, test_dsn):
    from puspa.auth.google_oauth import OAuthError

    with pytest.raises(OAuthError):
        _google_login(
            monkeypatch,
            test_dsn,
            {"email": "owner@contoh.id", "email_verified": False, "sub": "sub-1"},
        )
    with pytest.raises(OAuthError):
        _google_login(monkeypatch, test_dsn, {"email": "owner@contoh.id", "sub": "sub-1"})


def test_google_sub_bound_and_mismatch_rejected(monkeypatch, test_dsn):
    from puspa.auth.google_oauth import OAuthError

    first = _google_login(
        monkeypatch,
        test_dsn,
        {"email": "owner@contoh.id", "email_verified": True, "sub": "sub-1"},
    )
    assert first["new"] is True
    again = _google_login(
        monkeypatch,
        test_dsn,
        {"email": "owner@contoh.id", "email_verified": True, "sub": "sub-1"},
    )
    assert again["user_id"] == first["user_id"] and again["new"] is False
    with pytest.raises(OAuthError):
        _google_login(
            monkeypatch,
            test_dsn,
            {"email": "owner@contoh.id", "email_verified": True, "sub": "sub-lain"},
        )


# 4 offered tools -----------------------------------------------------------


def test_tools_none_no_catalog_offers_nothing_registry():
    ran = []
    calls = {"model": 0}

    def model_call(entry, wire, tools):
        calls["model"] += 1
        assert tools == []
        if calls["model"] == 1:
            return _tool_reply("dangerous_unoffered_tool")
        return ModelReply(text="ok", input_tokens=1, output_tokens=1)

    loop = TurnLoop(model_call=model_call, tool_call=lambda n, a: ran.append(n))
    result = loop.run_turn([InternalMessage.user("hi")])
    assert result.status == "completed"
    assert ran == []


def test_tools_none_no_catalog_intercepted_write_not_run():
    calls = {"model": 0}

    def model_call(entry, wire, tools):
        calls["model"] += 1
        if calls["model"] == 1:
            return _tool_reply("todo", {"action": "add", "text": "x"})
        return ModelReply(text="ok", input_tokens=1, output_tokens=1)

    loop = TurnLoop(model_call=model_call)
    result = loop.run_turn([InternalMessage.user("add todo")])
    assert result.status == "completed"
    assert loop.intercepts.todo_store is None


def test_offered_intercepted_tool_still_runs():
    calls = {"model": 0}

    def model_call(entry, wire, tools):
        calls["model"] += 1
        if calls["model"] == 1:
            return _tool_reply("todo", {"action": "add", "text": "x"})
        return ModelReply(text="ok", input_tokens=1, output_tokens=1)

    loop = TurnLoop(model_call=model_call)
    result = loop.run_turn([InternalMessage.user("add")], tools=_offered("todo"))
    assert result.status == "completed"
    assert loop.intercepts.todo_store is not None


# 5 takeover hold error fail-closed for writes ------------------------------


def test_takeover_hold_error_blocks_write_tool():
    ran = []

    def broken_hold(agent_id):
        raise OSError("hold store down")

    loop = TurnLoop(
        model_call=lambda e, w, t: _tool_reply("write_thing"),
        tool_call=lambda n, a: ran.append(n),
        takeover_hold=broken_hold,
    )
    result = loop.run_turn([InternalMessage.user("write")], tools=_offered("write_thing"))
    assert result.status == "interrupted"
    assert ran == []


def test_takeover_hold_error_allows_plain_text_turn():
    def broken_hold(agent_id):
        raise OSError("hold store down")

    loop = TurnLoop(
        model_call=lambda e, w, t: ModelReply(text="hi", input_tokens=1, output_tokens=1),
        takeover_hold=broken_hold,
    )
    result = loop.run_turn([InternalMessage.user("hi")])
    assert result.status == "completed" and result.text == "hi"


# 6/7/8/9 PWA ---------------------------------------------------------------


def _private_client(make_user):
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    client = TestClient(app)
    saved = client.post(
        "/api/model-settings",
        json={"source": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "mock"},
    )
    assert saved.status_code == 200, saved.text
    return user, app, client


class _Result:
    provider = "mock"
    model = "mock"
    input_tokens = 1
    output_tokens = 1
    cost_rp = None

    def __init__(self, text="", tool_calls=None):
        self.text = text
        self.tool_calls = tool_calls or []


def test_correct_fact_cap_2000(make_user, test_dsn):
    from puspa.pwa.memory_api import MemoryReadService

    user = make_user()
    service = MemoryReadService(dsn=test_dsn)
    created = service.create_fact(user["user_id"], "domisili", "Tangerang")
    with pytest.raises(ValueError):
        service.correct_fact(user["user_id"], created["fact"]["id"], "x" * 2001)


def test_tool_result_total_message_cap(make_user, test_dsn, monkeypatch):
    from puspa.db import connect as db_connect

    _user, _app, client = _private_client(make_user)
    created = client.post(
        "/api/memory/facts", json={"key": "domisili", "content": "Tangerang Selatan"}
    )
    assert created.status_code == 200, created.text
    # Legacy oversized fact already in DB (pre-cap data).
    with db_connect(test_dsn) as conn:
        conn.execute("UPDATE profile_facts SET value = %s", ("y" * 100_000,))
        conn.commit()

    calls = []

    def fake_complete(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return _Result(
                tool_calls=[
                    {
                        "id": "c1",
                        "name": "memory_recall",
                        "arguments": {"query": "domisili Tangerang"},
                    }
                ]
            )
        return _Result(text="ok")

    monkeypatch.setattr("puspa.pwa.model_settings.complete_with_selection", fake_complete)
    resp = client.post("/api/chat", json={"text": "domisili saya di mana?"})
    assert resp.status_code == 200, resp.text
    assert len(calls) == 2
    total = 0
    for message in calls[1]["messages"]:
        content = message.get("content")
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            total += sum(len(str(p.get("text") or "")) for p in content if isinstance(p, dict))
    assert total <= 24_000, total


def test_image_attachment_sent_to_model(make_user, monkeypatch):
    _user, _app, client = _private_client(make_user)
    calls = []

    def fake_complete(**kwargs):
        calls.append(kwargs)
        return _Result(text="gambar diterima")

    monkeypatch.setattr("puspa.pwa.model_settings.complete_with_selection", fake_complete)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    resp = client.post(
        "/api/chat",
        data={"text": "apa isi gambar ini?"},
        files={"files": ("foto.png", png, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1
    parts = [
        part
        for message in calls[0]["messages"]
        if isinstance(message.get("content"), list)
        for part in message["content"]
    ]
    image_parts = [p for p in parts if p.get("type") == "image_url"]
    assert image_parts, calls[0]["messages"]
    assert image_parts[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_chunked_body_over_32mb_rejected_413(make_user):
    user = make_user()
    app = create_app(test_user_id=user["user_id"])

    def gen():
        for _ in range(33):
            yield b"x" * (1024 * 1024)

    with TestClient(app) as client:
        resp = client.post("/api/chat", content=gen(), headers={"Content-Type": "application/json"})
        assert resp.status_code == 413, resp.text[:200]


def test_origin_null_rejected(make_user):
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        resp = client.post("/api/logout", headers={"Origin": "null"})
        assert resp.status_code == 403


def test_stream_chat_rejects_attachment_honestly(make_user):
    user = make_user()
    app = create_app(test_user_id=user["user_id"])
    with TestClient(app) as client:
        resp = client.post(
            "/api/chat/stream",
            data={"text": "lihat ini"},
            files={"files": ("foto.png", b"\x89PNG", "image/png")},
        )
        assert resp.status_code == 400
        assert "Lampiran" in resp.json()["error"]
