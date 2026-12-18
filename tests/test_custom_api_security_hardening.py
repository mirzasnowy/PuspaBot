"""Regresi pengerasan custom API (18 Des 2026): validator auth bersama,
streaming hormati auth/scheme, literal IP non-global semua mode, dan
fail-closed BYOK (tanpa jatuh ke OpenRouter, redirect tidak diikuti,
error teredaksi, override caller ditolak)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app
from puspa.pwa.model_settings import (
    ModelSelection,
    complete_with_selection,
    resolve_completion_kwargs,
    save_selection,
    validate_base_url,
)
from puspa.router.complete import (
    CompletionError,
    api_auth_headers,
    complete_messages,
    stream_messages,
    validate_auth,
)

KEY = "SECRETKEY-12345"
MSGS = [{"role": "user", "content": "halo"}]
FORBIDDEN = ["Host", "Cookie", "Content-Length", "Proxy-Authorization", "host", "COOKIE"]


def _ok(request):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": "halo"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        },
    )


def _sse_ok(request):
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text='data: {"choices":[{"delta":{"content":"ha"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n',
    )


# ------------------------------------------------- 1 validator bersama


@pytest.mark.parametrize("header", FORBIDDEN)
def test_forbidden_auth_header_rejected_everywhere(header, make_user, test_dsn):
    with pytest.raises(ValueError):
        validate_auth(header, "raw")
    with pytest.raises(ValueError):
        api_auth_headers(KEY, auth_header=header, auth_scheme="raw")
    called = []
    with pytest.raises(ValueError):
        complete_messages(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://api.example.test/v1",
            auth_header=header,
            auth_scheme="raw",
            transport=httpx.MockTransport(lambda r: called.append(r) or _ok(r)),
        )
    assert called == []
    user = make_user()
    with pytest.raises(ValueError):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "base_url": "https://api.example.test/v1",
                "model": "m",
                "auth_header": header,
                "auth_scheme": "raw",
            },
            dsn=test_dsn,
        )


@pytest.mark.parametrize("scheme", ["digest", "basic", "", "BEARERX", 123, ["raw"]])
def test_unknown_auth_scheme_rejected_not_raw(scheme, make_user, test_dsn):
    if scheme == "":
        assert validate_auth("x-k", scheme) == ("x-k", None)
        return
    with pytest.raises(ValueError):
        validate_auth("x-k", scheme)
    called = []
    with pytest.raises(ValueError):
        complete_messages(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://api.example.test/v1",
            auth_header="x-k",
            auth_scheme=scheme,
            transport=httpx.MockTransport(lambda r: called.append(r) or _ok(r)),
        )
    assert called == []
    user = make_user()
    with pytest.raises(ValueError):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "base_url": "https://api.example.test/v1",
                "model": "m",
                "auth_scheme": scheme,
            },
            dsn=test_dsn,
        )


def test_non_string_auth_header_rejected_on_save(make_user, test_dsn):
    user = make_user()
    with pytest.raises(ValueError):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "base_url": "https://api.example.test/v1",
                "model": "m",
                "auth_header": 123,
            },
            dsn=test_dsn,
        )


def test_test_connection_forbidden_header_and_unknown_scheme(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("PUSPA_SERVE_MODE", "local")
    with TestClient(create_app()) as client:
        assert client.post("/demo/start", follow_redirects=False).status_code == 303
        for payload in (
            {"auth_header": "Host", "auth_scheme": "raw"},
            {"auth_header": "Cookie", "auth_scheme": "raw"},
            {"auth_header": "x-k", "auth_scheme": "digest"},
        ):
            resp = client.post(
                "/api/model-settings/test-connection",
                json={
                    "provider": "custom",
                    "base_url": "https://api.example.test/v1",
                    "model": "m",
                    "key": KEY,
                    **payload,
                },
            )
            assert resp.status_code == 400, payload
            assert KEY not in resp.text


# ------------------------------------------------- 2 streaming auth


def test_stream_scheme_none_sends_no_key_and_custom_header_honoured():
    from puspa.pwa.demo_backend import stream_completion

    seen = {}

    def handler(request):
        seen["headers"] = dict(request.headers)
        return _sse_ok(request)

    out = stream_completion(
        {
            "provider": "custom",
            "model": "m",
            "api_key": KEY,
            "base_url": "https://api.example.test/v1",
            "api_format": "openai_chat",
            "auth_header": "x-custom-key",
            "auth_scheme": "none",
            "transport": httpx.MockTransport(handler),
        },
        MSGS,
        on_token=lambda piece: None,
    )
    assert out["text"] == "ha"
    assert KEY not in str(seen["headers"])
    assert "authorization" not in seen["headers"]
    assert "x-custom-key" not in seen["headers"]

    seen.clear()

    def handler2(request):
        seen["headers"] = dict(request.headers)
        return _sse_ok(request)

    stream_completion(
        {
            "provider": "custom",
            "model": "m",
            "api_key": KEY,
            "base_url": "https://api.example.test/v1",
            "auth_header": "x-custom-key",
            "auth_scheme": "raw",
            "transport": httpx.MockTransport(handler2),
        },
        MSGS,
        on_token=lambda piece: None,
    )
    assert seen["headers"]["x-custom-key"] == KEY
    assert "authorization" not in seen["headers"]


def test_stream_rejects_unknown_format_and_forbidden_header():
    from puspa.pwa.demo_backend import stream_completion

    called = []
    for kwargs in (
        {"api_format": "cohere_chat"},
        {"auth_header": "Host", "auth_scheme": "raw"},
        {"auth_scheme": "digest"},
    ):
        with pytest.raises(ValueError):
            stream_completion(
                {
                    "provider": "custom",
                    "model": "m",
                    "api_key": KEY,
                    "base_url": "https://api.example.test/v1",
                    "transport": httpx.MockTransport(lambda r: called.append(r) or _sse_ok(r)),
                    **kwargs,
                },
                MSGS,
                on_token=lambda piece: None,
            )
    assert called == []
    with pytest.raises(ValueError):
        stream_messages(
            MSGS,
            on_token=lambda piece: None,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://api.example.test/v1",
            api_format="cohere_chat",
            transport=httpx.MockTransport(_sse_ok),
        )


def test_complete_scheme_none_needs_and_sends_no_key():
    seen = {}

    def handler(request):
        seen["headers"] = dict(request.headers)
        return _ok(request)

    result = complete_messages(
        MSGS,
        model="m",
        provider="custom",
        base_url="http://127.0.0.1:11434/v1",
        auth_scheme="none",
        transport=httpx.MockTransport(handler),
    )
    assert result.text == "halo"
    assert "authorization" not in seen["headers"]


# ------------------------------------------------- 3 literal IP semua mode


@pytest.mark.parametrize(
    "url",
    [
        "https://169.254.169.254/v1",
        "https://169.254.169.254./v1",
        "https://2852039166/v1",
        "https://0xa9fea9fe/v1",
        "https://0251.0376.0251.0376/v1",
        "https://169.254.43518/v1",
        "https://10.0.0.5/v1",
        "https://192.168.1.1/v1",
        "https://100.64.0.1/v1",
        "https://0.0.0.0/v1",
        "https://[::ffff:169.254.169.254]/v1",
        "https://[64:ff9b::a9fe:a9fe]/v1",
        "https://[fe80::1%25eth0]/v1",
        "https://[fd00:ec2::254]/v1",
        "https://metadata.google.internal./v1",
        "https://metadata/v1",
    ],
)
def test_non_global_literal_rejected_all_paths(url, make_user, test_dsn):
    with pytest.raises(ValueError):
        validate_base_url(url)
    called = []
    with pytest.raises(ValueError):
        complete_messages(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url=url,
            transport=httpx.MockTransport(lambda r: called.append(r) or _ok(r)),
        )
    assert called == []
    user = make_user()
    with pytest.raises(ValueError):
        save_selection(
            user["user_id"],
            {"source": "byok", "provider": "custom", "base_url": url, "model": "m"},
            dsn=test_dsn,
        )
    # Legacy stored row, private non-strict: still rejected at resolve.
    with pytest.raises(ValueError):
        resolve_completion_kwargs(
            user["user_id"],
            ModelSelection(source="byok", provider="custom", base_url=url, model="m"),
            dsn=test_dsn,
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434/v1",
        "http://127.0.0.2:11434/v1",
        "http://localhost:11434/v1",
        "http://[::1]:11434/v1",
    ],
)
def test_explicit_loopback_ollama_still_allowed(url):
    assert validate_base_url(url) == url


# ------------------------------------------------- 4 fail-closed BYOK


@pytest.mark.parametrize(
    "kwargs",
    [
        {"provider": "custom"},
        {"provider": "unknown-thing"},
        {"api_format": "anthropic_messages"},
        {"auth_header": "x-custom-key", "auth_scheme": "raw"},
        {"custom_headers": {"X-Tenant": "t"}},
    ],
)
def test_custom_without_base_url_never_falls_to_openrouter(kwargs):
    called = []
    with pytest.raises(ValueError, match="Base URL wajib"):
        complete_messages(
            MSGS,
            model="m",
            api_key=KEY,
            transport=httpx.MockTransport(lambda r: called.append(r) or _ok(r)),
            **kwargs,
        )
    assert called == []


def test_resolve_custom_without_base_url_fails_before_vault(make_user, test_dsn):
    user = make_user()
    with pytest.raises(ValueError, match="Base URL wajib"):
        resolve_completion_kwargs(
            user["user_id"],
            ModelSelection(source="byok", provider="custom", model="m"),
            dsn=test_dsn,
        )


def test_redirect_not_followed_even_with_caller_client_and_error_redacted():
    calls = []

    def redirect(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example.test/"})

    client = httpx.Client(transport=httpx.MockTransport(redirect), follow_redirects=True)
    with pytest.raises(CompletionError) as exc:
        complete_messages(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://api.example.test/v1",
            custom_headers={"X-Tenant": "tenant-secret"},
            client=client,
        )
    assert exc.value.status == 302 and len(calls) == 1

    def echo(request):
        return httpx.Response(
            401,
            json={"error": {"message": f"bad Bearer {KEY} x-tenant: tenant-secret api_key={KEY}"}},
        )

    with pytest.raises(CompletionError) as exc:
        complete_messages(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://api.example.test/v1",
            custom_headers={"X-Tenant": "tenant-secret"},
            transport=httpx.MockTransport(echo),
        )
    assert KEY not in str(exc.value)
    assert "tenant-secret" not in str(exc.value)


def test_stream_plain_json_error_redacted():
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"error": {"message": f"bad key {KEY}"}},
        )

    with pytest.raises(CompletionError) as exc:
        stream_messages(
            MSGS,
            on_token=lambda piece: None,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://api.example.test/v1",
            api_format="openai_responses",
            transport=httpx.MockTransport(handler),
        )
    assert KEY not in str(exc.value)


def test_caller_override_key_resolver_rejected_with_selection(make_user, test_dsn):
    user = make_user()
    save_selection(
        user["user_id"],
        {"source": "local", "base_url": "http://127.0.0.1:11434/v1", "model": "llama3.1"},
        dsn=test_dsn,
    )
    with pytest.raises(ValueError, match="tidak boleh ditimpa"):
        complete_with_selection(
            user_id=user["user_id"],
            dsn=test_dsn,
            messages=MSGS,
            key_resolver=lambda provider: "attacker-key",
        )
