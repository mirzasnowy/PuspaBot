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
                "api_format": "gemini_native",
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
