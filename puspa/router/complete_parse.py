"""Parsing provider completion replies into text + tool calls.

Split out of ``puspa.router.complete`` (size ratchet);
``CompletionError`` and the parsers are re-exported there. Strict:
a malformed reply or unparsable tool arguments raise
``CompletionError``, never an invented answer.
"""

from __future__ import annotations


class CompletionError(RuntimeError):
    """A live completion failed: transport, HTTP status, or bad reply.

    ``status`` is the provider HTTP status when known (None for a
    transport error or an unparsable reply). The message always
    names the provider, the model, and what went wrong, so the
    caller can tell a rate limit from a bad request from a dead
    network without guessing.
    """

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status

    def __str__(self) -> str:
        if self.status is not None:
            return f"{self.message} (HTTP {self.status})"
        return self.message


def _parse_reply(
    payload: dict, *, provider: str, model: str
) -> tuple[str, int, int, list, str | None]:
    """Pull the text, usage, tool calls, and finish reason out of a
    chat-completions reply.

    Strict: the reply must be a JSON object with a non-empty
    ``choices`` list whose first choice carries a message. The
    message must carry non-empty text OR at least one tool call:
    a textless reply that asks for no tool is a
    ``CompletionError``, never an empty string passed off as an
    answer. Tool-call arguments must be a JSON object; an
    unparsable arguments string raises ``CompletionError`` instead
    of inventing arguments.
    """
    if not isinstance(payload, dict):
        raise CompletionError(f"{provider}/{model} returned a reply that is not a JSON object")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise CompletionError(f"{provider}/{model} returned no choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise CompletionError(f"{provider}/{model} returned a choice that is not an object")
    message = first.get("message")
    if not isinstance(message, dict):
        raise CompletionError(f"{provider}/{model} returned a choice with no message")
    content = message.get("content")
    if content is None:
        content = ""
    if not isinstance(content, str):
        raise CompletionError(f"{provider}/{model} returned a message content that is not text")
    tool_calls = _parse_tool_calls(message.get("tool_calls"), provider=provider, model=model)
    if content.strip() == "" and not tool_calls:
        raise CompletionError(f"{provider}/{model} returned an empty completion")
    usage = payload.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    input_tokens = usage.get("prompt_tokens") or 0
    output_tokens = usage.get("completion_tokens") or 0
    try:
        input_tokens = int(input_tokens)
        output_tokens = int(output_tokens)
    except (TypeError, ValueError) as exc:
        raise CompletionError(f"{provider}/{model} returned unusable token counts") from exc
    finish_reason = first.get("finish_reason")
    if finish_reason is not None and not isinstance(finish_reason, str):
        finish_reason = str(finish_reason)
    return content, max(0, input_tokens), max(0, output_tokens), tool_calls, finish_reason


def _parse_tool_calls(raw, *, provider: str, model: str) -> list[dict]:
    """Parse an OpenAI ``tool_calls`` list into ``{"id", "name",
    "arguments"}`` dicts with parsed arguments.

    Returns ``[]`` when the reply carries no tool calls. A call
    with a missing name or unparsable arguments raises
    ``CompletionError``: the turn loop cannot dispatch a tool it
    cannot name, and inventing arguments would be worse than
    failing loudly.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CompletionError(f"{provider}/{model} returned tool_calls that are not a list")
    import json

    parsed: list[dict] = []
    for index, call in enumerate(raw):
        if not isinstance(call, dict):
            raise CompletionError(f"{provider}/{model} returned a tool call that is not an object")
        function = call.get("function")
        if not isinstance(function, dict) or not function.get("name"):
            raise CompletionError(f"{provider}/{model} returned a tool call with no function name")
        arguments = function.get("arguments", "{}")
        if isinstance(arguments, dict):
            arguments_dict = arguments
        elif isinstance(arguments, str):
            try:
                arguments_dict = json.loads(arguments) if arguments.strip() else {}
            except ValueError as exc:
                raise CompletionError(
                    f"{provider}/{model} returned unparsable tool arguments "
                    f"for {function.get('name')!r}"
                ) from exc
            if not isinstance(arguments_dict, dict):
                raise CompletionError(
                    f"{provider}/{model} returned tool arguments that are not "
                    f"an object for {function.get('name')!r}"
                )
        else:
            raise CompletionError(
                f"{provider}/{model} returned tool arguments of an unknown "
                f"type for {function.get('name')!r}"
            )
        parsed.append(
            {
                "id": call.get("id") or f"call_{index}",
                "name": function["name"],
                "arguments": arguments_dict,
            }
        )
    return parsed
