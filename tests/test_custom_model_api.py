import json

import httpx
import pytest

from puspa.pwa.model_settings import get_selection, save_selection
from puspa.router.complete import complete_messages


def test_anthropic_messages_adapter_with_custom_auth_header():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-test",
                "content": [{"type": "text", "text": "Halo dari Anthropic"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 3, "output_tokens": 4},
            },
        )

    result = complete_messages(
        [
            {"role": "system", "content": "Jawab singkat."},
            {"role": "user", "content": "Halo"},
        ],
        model="claude-test",
        provider="custom",
        api_key="test-key-not-real",
        base_url="https://api.example.test/v1",
        api_format="anthropic_messages",
        auth_header="x-custom-key",
        auth_scheme="raw",
        transport=httpx.MockTransport(handler),
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "memory_recall",
                    "description": "Recall",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ],
    )
    assert result.text == "Halo dari Anthropic"
    assert seen["url"] == "https://api.example.test/v1/messages"
    assert seen["headers"]["x-custom-key"] == "test-key-not-real"
    assert seen["headers"]["anthropic-version"] == "2023-06-01"
    assert "authorization" not in seen["headers"]
    assert seen["body"]["system"] == "Jawab singkat."
    assert seen["body"]["tools"][0]["name"] == "memory_recall"
    assert "input_schema" in seen["body"]["tools"][0]


def test_unproven_api_format_is_not_selectable(make_user, test_dsn):
    user = make_user()
    with pytest.raises(ValueError, match="belum tersedia"):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "base_url": "https://api.example.test/v1",
                "model": "m",
                "api_format": "bogus_format",
            },
            dsn=test_dsn,
        )


def test_anthropic_selection_persists_without_key(make_user, test_dsn):
    user = make_user()
    saved = save_selection(
        user["user_id"],
        {
            "source": "byok",
            "provider": "custom",
            "base_url": "https://api.example.test/v1",
            "model": "claude-test",
            "api_format": "anthropic_messages",
            "auth_header": "x-custom-key",
            "auth_scheme": "raw",
        },
        dsn=test_dsn,
    )
    assert saved.api_format == "anthropic_messages"
    loaded = get_selection(user["user_id"], dsn=test_dsn)
    assert loaded.auth_header == "x-custom-key"
    assert loaded.auth_scheme == "raw"
    assert "key" not in loaded.to_public_dict()


TOOL = {
    "type": "function",
    "function": {
        "name": "memory_recall",
        "description": "Recall",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}
MSGS = [
    {"role": "system", "content": "Jawab singkat."},
    {"role": "user", "content": "Halo"},
]
KEY = "test-key-not-real"


def _call(handler, api_format, **kw):
    from puspa.router.complete import complete_messages as cm

    return cm(
        kw.pop("messages", MSGS),
        model=kw.pop("model", "m-test"),
        provider="custom",
        api_key=KEY,
        base_url="https://api.example.test/v1",
        api_format=api_format,
        transport=httpx.MockTransport(handler),
        tools=[TOOL],
        **kw,
    )


def _stream(handler, api_format, **kw):
    from puspa.router.complete import stream_messages as sm

    tokens = []
    result = sm(
        kw.pop("messages", MSGS),
        on_token=tokens.append,
        model=kw.pop("model", "m-test"),
        provider="custom",
        api_key=KEY,
        base_url="https://api.example.test/v1",
        api_format=api_format,
        transport=httpx.MockTransport(handler),
        tools=[TOOL],
        **kw,
    )
    return result, tokens


def _sse(lines):
    return httpx.Response(
        200,
        content="\n".join(lines) + "\n",
        headers={"content-type": "text/event-stream"},
    )


def test_gemini_native_tool_loop_and_stream():
    seen = []

    def handler(request):
        seen.append((str(request.url), dict(request.headers), json.loads(request.content)))
        if len(seen) == 1:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {
                                        "functionCall": {
                                            "id": "g1",
                                            "name": "memory_recall",
                                            "args": {"query": "nama"},
                                        },
                                        "thoughtSignature": "sig-1",
                                    }
                                ],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2},
                },
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "Namamu Nero."}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3},
            },
        )

    first = _call(handler, "gemini_native", model="gemini-test")
    assert first.tool_calls[0]["name"] == "memory_recall"
    assert first.tool_calls[0]["thought_signature"] == "sig-1"
    url, headers, body = seen[0]
    assert url == "https://api.example.test/v1/models/gemini-test:generateContent"
    assert headers["x-goog-api-key"] == KEY and "authorization" not in headers
    assert body["systemInstruction"]["parts"][0]["text"] == "Jawab singkat."
    assert body["contents"][0] == {"role": "user", "parts": [{"text": "Halo"}]}
    decl = body["tools"][0]["functionDeclarations"][0]
    assert decl["name"] == "memory_recall"
    assert "additionalProperties" not in decl["parameters"]
    follow = [
        *MSGS,
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "g1",
                    "type": "function",
                    "thought_signature": "sig-1",
                    "function": {"name": "memory_recall", "arguments": '{"query": "nama"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "g1", "content": '{"ok": true, "facts": ["Nero"]}'},
    ]
    second = _call(handler, "gemini_native", model="gemini-test", messages=follow)
    assert second.text == "Namamu Nero." and second.input_tokens == 9
    body2 = seen[1][2]
    model_parts = body2["contents"][1]["parts"]
    assert model_parts[0]["thoughtSignature"] == "sig-1"
    fr = body2["contents"][2]["parts"][0]["functionResponse"]
    assert fr["name"] == "memory_recall" and fr["response"]["facts"] == ["Nero"]

    def stream_handler(request):
        assert ":streamGenerateContent?alt=sse" in str(request.url)
        return _sse(
            [
                'data: {"candidates":[{"content":{"parts":[{"text":"Ha"}]}}]}',
                (
                    'data: {"candidates":[{"content":{"parts":[{"text":"lo"},'
                    '{"functionCall":{"name":"memory_recall","args":{"query":"x"}}}]},'
                    '"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":4,'
                    '"candidatesTokenCount":6}}'
                ),
            ]
        )

    result, tokens = _stream(stream_handler, "gemini_native", model="gemini-test")
    assert tokens == ["Ha", "lo"] and result.text == "Halo"
    assert result.tool_calls[0]["arguments"] == {"query": "x"}
    assert result.output_tokens == 6


def test_openai_responses_tool_loop_and_stream():
    seen = []

    def handler(request):
        seen.append((str(request.url), dict(request.headers), json.loads(request.content)))
        if len(seen) == 1:
            return httpx.Response(
                200,
                json={
                    "id": "resp_1",
                    "status": "completed",
                    "output": [
                        {
                            "type": "function_call",
                            "id": "fc_1",
                            "call_id": "call_1",
                            "name": "memory_recall",
                            "arguments": '{"query": "nama"}',
                        }
                    ],
                    "usage": {"input_tokens": 7, "output_tokens": 3},
                },
            )
        return httpx.Response(
            200,
            json={
                "id": "resp_2",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "Namamu Nero."}],
                    }
                ],
                "usage": {"input_tokens": 11, "output_tokens": 4},
            },
        )

    first = _call(handler, "openai_responses")
    assert first.tool_calls[0] == {
        "id": "call_1",
        "name": "memory_recall",
        "arguments": {"query": "nama"},
    }
    url, headers, body = seen[0]
    assert url == "https://api.example.test/v1/responses"
    assert headers["authorization"] == f"Bearer {KEY}"
    assert body["instructions"] == "Jawab singkat." and body["store"] is False
    assert body["max_output_tokens"] == 1024
    assert body["tools"][0]["name"] == "memory_recall"
    assert body["input"][0]["content"][0] == {"type": "input_text", "text": "Halo"}
    follow = [
        *MSGS,
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "memory_recall", "arguments": '{"query": "nama"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": '{"facts": ["Nero"]}'},
    ]
    second = _call(handler, "openai_responses", messages=follow)
    assert second.text == "Namamu Nero."
    items = seen[1][2]["input"]
    assert {
        "type": "function_call",
        "call_id": "call_1",
        "name": "memory_recall",
        "arguments": '{"query": "nama"}',
    } in items
    assert {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": '{"facts": ["Nero"]}',
    } in items

    def stream_handler(request):
        assert json.loads(request.content)["stream"] is True
        return _sse(
            [
                "event: response.output_text.delta",
                'data: {"type":"response.output_text.delta","delta":"Ha"}',
                "event: response.output_item.added",
                (
                    'data: {"type":"response.output_item.added","output_index":1,'
                    '"item":{"type":"function_call","id":"fc_1","call_id":"call_1",'
                    '"name":"memory_recall","arguments":""}}'
                ),
                (
                    'data: {"type":"response.function_call_arguments.delta",'
                    '"item_id":"fc_1","delta":"{\\"query\\":"}'
                ),
                (
                    'data: {"type":"response.function_call_arguments.done",'
                    '"item_id":"fc_1","arguments":"{\\"query\\": \\"x\\"}"}'
                ),
                (
                    'data: {"type":"response.completed","response":{"usage":'
                    '{"input_tokens":3,"output_tokens":5},"output":[]}}'
                ),
            ]
        )

    result, tokens = _stream(stream_handler, "openai_responses")
    assert tokens == ["Ha"] and result.tool_calls[0]["arguments"] == {"query": "x"}
    assert result.input_tokens == 3 and result.output_tokens == 5


def test_anthropic_stream_tool_and_openai_stream_custom_auth():
    def anthropic_handler(request):
        assert json.loads(request.content)["stream"] is True
        return _sse(
            [
                "event: message_start",
                (
                    'data: {"type":"message_start","message":{"usage":'
                    '{"input_tokens":8,"output_tokens":1}}}'
                ),
                "event: content_block_delta",
                (
                    'data: {"type":"content_block_delta","index":0,"delta":'
                    '{"type":"text_delta","text":"Cek "}}'
                ),
                "event: content_block_start",
                (
                    'data: {"type":"content_block_start","index":1,"content_block":'
                    '{"type":"tool_use","id":"toolu_1","name":"memory_recall","input":{}}}'
                ),
                (
                    'data: {"type":"content_block_delta","index":1,"delta":'
                    '{"type":"input_json_delta","partial_json":"{\\"query\\":"}}'
                ),
                (
                    'data: {"type":"content_block_delta","index":1,"delta":'
                    '{"type":"input_json_delta","partial_json":" \\"nama\\"}"}}'
                ),
                "event: message_delta",
                (
                    'data: {"type":"message_delta","delta":{"stop_reason":"tool_use"},'
                    '"usage":{"output_tokens":9}}'
                ),
                "event: message_stop",
                'data: {"type":"message_stop"}',
            ]
        )

    result, tokens = _stream(anthropic_handler, "anthropic_messages")
    assert tokens == ["Cek "] and result.input_tokens == 8
    assert result.output_tokens == 9  # cumulative, not summed
    assert result.tool_calls[0]["id"] == "toolu_1"
    assert result.tool_calls[0]["arguments"] == {"query": "nama"}

    seen = {}

    def openai_handler(request):
        seen["headers"] = dict(request.headers)
        return _sse(
            [
                'data: {"choices":[{"delta":{"content":"Ha"}}]}',
                (
                    'data: {"choices":[{"delta":{"content":"lo",'
                    '"tool_calls":[{"index":0,"id":"c1","function":'
                    '{"name":"memory_recall","arguments":"{\\"query\\":\\"x\\"}"}}]},'
                    '"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":2,'
                    '"completion_tokens":4}}'
                ),
                "data: [DONE]",
            ]
        )

    result, tokens = _stream(
        openai_handler,
        "openai_chat",
        auth_header="x-custom-key",
        auth_scheme="raw",
        custom_headers={"X-Tenant": "tenant-secret"},
    )
    assert tokens == ["Ha", "lo"] and result.tool_calls[0]["name"] == "memory_recall"
    assert seen["headers"]["x-custom-key"] == KEY
    assert seen["headers"]["x-tenant"] == "tenant-secret"
    assert "authorization" not in seen["headers"]


def test_p0_redirect_not_followed_and_error_redacted():
    from puspa.router.complete import CompletionError

    calls = []

    def redirect_handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://evil.example.test/"})

    with pytest.raises(CompletionError) as exc:
        _call(redirect_handler, "gemini_native")
    assert exc.value.status == 302 and len(calls) == 1

    def echo_handler(request):
        return httpx.Response(401, json={"error": {"message": f"bad key {KEY} tenant-secret"}})

    with pytest.raises(CompletionError) as exc:
        _call(echo_handler, "openai_responses", custom_headers={"X-Tenant": "tenant-secret"})
    assert KEY not in str(exc.value) and "tenant-secret" not in str(exc.value)
    assert "[redacted]" in str(exc.value)


def test_p0_custom_without_base_url_never_calls_openrouter():
    from puspa.router.complete import complete_messages as cm

    called = []
    with pytest.raises(ValueError, match="Base URL wajib"):
        cm(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            api_format="gemini_native",
            transport=httpx.MockTransport(called.append),
        )
    assert called == []


def test_selection_four_formats_custom_headers_vault_and_override_lock(
    make_user, test_dsn, vault_master_key
):
    from puspa.pwa.model_settings import (
        complete_with_selection,
        resolve_completion_kwargs,
    )

    user = make_user()
    for fmt in ("openai_chat", "anthropic_messages", "gemini_native", "openai_responses"):
        saved = save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "base_url": "https://api.example.test/v1",
                "model": "m",
                "api_format": fmt,
                "custom_headers": {"X-Tenant": "tenant-secret"},
            },
            dsn=test_dsn,
        )
        assert saved.api_format == fmt
        assert saved.custom_header_names == ("X-Tenant",)
        public = saved.to_public_dict()
        assert public["custom_header_names"] == ["X-Tenant"]
        assert "tenant-secret" not in json.dumps(public)
    with pytest.raises(ValueError, match="Base URL wajib"):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "model": "m",
                "api_format": "gemini_native",
            },
            dsn=test_dsn,
        )
    with pytest.raises(ValueError, match="tidak memakai format"):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "openai",
                "model": "m",
                "api_format": "anthropic_messages",
            },
            dsn=test_dsn,
        )
    # vault-backed header values resolve at call time only
    from puspa.pwa.model_settings import save_byok_key

    save_byok_key(user["user_id"], "custom", KEY, dsn=test_dsn)
    kwargs = resolve_completion_kwargs(user["user_id"], dsn=test_dsn)
    assert kwargs["custom_headers"] == {"X-Tenant": "tenant-secret"}
    assert kwargs["api_format"] == "openai_responses"
    for override in (
        {"api_key": "x"},
        {"provider": "openai"},
        {"api_format": "openai_chat"},
        {"auth_header": "x-a"},
        {"auth_scheme": "raw"},
        {"custom_headers": {}},
        {"base_url": "https://api.example.test/v1"},
    ):
        with pytest.raises(ValueError, match="tidak boleh ditimpa"):
            complete_with_selection(
                user_id=user["user_id"], dsn=test_dsn, messages=MSGS, **override
            )


def test_capability_routing_preserves_format_auth(make_user, test_dsn, vault_master_key):
    from puspa.pwa.capability_routing import resolve_chat_kwargs
    from puspa.pwa.model_settings import save_byok_key

    user = make_user()
    save_selection(
        user["user_id"],
        {
            "source": "byok",
            "provider": "custom",
            "base_url": "https://api.example.test/v1",
            "model": "m",
            "api_format": "gemini_native",
            "auth_header": "x-custom-key",
            "auth_scheme": "raw",
            "custom_headers": {"X-Tenant": "tenant-secret"},
        },
        dsn=test_dsn,
    )
    save_byok_key(user["user_id"], "custom", KEY, dsn=test_dsn)
    kwargs = resolve_chat_kwargs(user["user_id"], dsn=test_dsn)
    assert kwargs["api_format"] == "gemini_native"
    assert kwargs["auth_header"] == "x-custom-key"
    assert kwargs["auth_scheme"] == "raw"
    assert kwargs["custom_headers"] == {"X-Tenant": "tenant-secret"}


def test_metadata_literal_ip_rejected_all_modes_loopback_ok(make_user, test_dsn):
    from puspa.pwa.model_settings import validate_base_url
    from puspa.router.complete import complete_messages as cm

    for url in (
        "https://169.254.169.254/v1",
        "https://10.0.0.5/v1",
        "https://192.168.1.1/v1",
        "https://[fd00:ec2::254]/v1",
        "https://metadata.google.internal/v1",
    ):
        with pytest.raises(ValueError):
            validate_base_url(url)
    assert validate_base_url("http://127.0.0.1:11434/v1")
    assert validate_base_url("http://localhost:11434/v1")
    assert validate_base_url("http://[::1]:11434/v1")
    user = make_user()
    with pytest.raises(ValueError):
        save_selection(
            user["user_id"],
            {
                "source": "byok",
                "provider": "custom",
                "base_url": "https://169.254.169.254/v1",
                "model": "m",
                "api_format": "gemini_native",
            },
            dsn=test_dsn,
        )
    called = []
    with pytest.raises(ValueError):
        cm(
            MSGS,
            model="m",
            provider="custom",
            api_key=KEY,
            base_url="https://169.254.169.254/v1",
            api_format="gemini_native",
            transport=httpx.MockTransport(called.append),
        )
    assert called == []
