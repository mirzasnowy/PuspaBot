"""Live completion through the router's cheapest model for a role.

This is the first live caller of the router: it picks the cheapest
model for a role (``puspa.router.router.choose``), calls it over an
OpenRouter-compatible chat-completions endpoint with httpx, and
returns the model's text. It is the completion function the
retrieval seams plug into: ``LLMTripleJudge`` (HippoRAG 2 triple
filtering) and ``LLMQueryDecomposer`` (query decomposition) both
take a ``complete(prompt)`` callable, and
:func:`default_llm_complete` builds exactly that callable from
this module, bound to a role.

Failure is always loud, never a fake answer. A missing key raises
``KeyError`` with a clear message naming what is missing; an HTTP
or transport failure, a malformed reply, or a reply with no text
raises :class:`CompletionError`. Nothing here invents text, falls
back to a canned answer, or guesses a key.

Keys: an explicit ``api_key`` wins. Otherwise the key comes from
the existing BYOK path (``demo.byok_provider.resolve_key``): for
OpenRouter that is a fresh surrogate (``hsurr:...``) from the
connected credential, swapped for the real key by the runtime
only on requests to ``openrouter.ai``; for other providers it is
the vault entry or the provider env var. The key value is never
printed, logged, or written to a file by this module. Tests inject
a ``key_resolver`` and a fake httpx transport instead, so the
suite never touches the network or the vault.

Proxy note: the sandbox egress proxy breaks httpx's own
environment parsing (bracketed IPv6 entries in ``NO_PROXY`` make
``httpx.Client()`` raise ``InvalidURL`` at construction). The
client built here therefore takes its proxy explicitly from the
``HTTPS_PROXY`` / ``HTTP_PROXY`` env vars and sets
``trust_env=False``, so ``NO_PROXY`` is never parsed. A caller
that passes its own ``client`` or ``transport`` owns that choice
instead.

TLS note: the egress proxy terminates TLS with the sandbox's own
CA ("Hatch Sandbox Egress CA"), which lives in the system trust
store (curl trusts it) but not in httpx's bundled certifi store.
The client built here therefore verifies against the system
default trust store (``ssl.create_default_context()``) instead
of certifi. Verification stays on: this only changes *which*
trust store is used, it never disables it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from .complete_parse import CompletionError, _parse_reply
from .fallback import CallResult
from .http_client import _build_client, proxy_for_url
from .router import CATALOG, ChoiceModel, choose, compute_cost

__all__ = [
    "API_FORMATS",
    "OPENROUTER_API_BASE",
    "ROLE_ALIASES",
    "STREAM_API_FORMATS",
    "CompletionError",
    "CompletionResult",
    "api_auth_headers",
    "api_endpoint_url",
    "complete",
    "complete_detailed",
    "complete_messages",
    "default_llm_complete",
    "make_call_fn",
    "proxy_for_url",
    "reject_non_global_literal_host",
    "resolve_api_key",
    "resolve_llm_complete",
    "resolve_role",
    "stream_messages",
    "validate_auth",
    "validate_custom_headers",
]

#: OpenRouter chat-completions base URL. The runtime swaps the
#: BYOK surrogate for the real key only on this host.
OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"

#: English role names accepted by ``complete`` (and by
#: ``default_llm_complete``), mapped to the router catalog's role
#: names. The catalog's own names pass through unchanged.
ROLE_ALIASES = {
    "reader": "pembaca",
    "searcher": "pencari",
    "planner": "perencana",
    "presenter": "penyaji",
    "checker": "pemeriksa",
    "vision": "vision",
}

#: Roles the router catalog knows, for the error message.
_KNOWN_ROLES = tuple(sorted(set(ROLE_ALIASES) | set(ROLE_ALIASES.values())))


@dataclass
class CompletionResult:
    """One completed call: the text plus what it cost.

    ``cost_rp`` is None when the model is not in the router
    catalog, because then its rates are unknown and no cost is
    invented. Token counts are 0 when the provider reports no
    usage.
    """

    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_rp: int | None = None
    #: Tool calls the model requested (``{"id", "name",
    #: "arguments"}`` dicts, arguments already parsed to a dict).
    #: Empty when the model answered with text only. A reply with
    #: tool calls and no text has ``text == ""`` — that is a tool
    #: turn, not an empty completion.
    tool_calls: list[dict] = field(default_factory=list)
    #: The provider's finish reason (``"stop"``, ``"tool_calls"``,
    #: ``"length"``, ...), or None when the reply carried none.
    finish_reason: str | None = None


def resolve_role(role: str) -> str:
    """Map an English role alias (or a catalog role) to a catalog role.

    Raises ``ValueError`` naming the known roles for anything else,
    so a typo fails here instead of silently picking a model for
    the wrong job.
    """
    if not isinstance(role, str) or not role:
        raise ValueError(f"unknown role: {role!r} (known: {', '.join(_KNOWN_ROLES)})")
    mapped = ROLE_ALIASES.get(role, role)
    if mapped not in ("perencana", "penyaji", "pembaca", "pencari", "pemeriksa", "vision"):
        raise ValueError(f"unknown role: {role!r} (known: {', '.join(_KNOWN_ROLES)})")
    return mapped


def _catalog_choice(provider: str, model: str) -> ChoiceModel | None:
    """The catalog entry for a model, or None when it is not listed."""
    for row in CATALOG:
        if row[0] == provider and row[1] == model:
            return ChoiceModel(
                provider=row[0],
                model=row[1],
                family=row[2],
                rp_per_1k_input=row[3],
                rp_per_1k_output=row[4],
                vision=row[5],
            )
    return None


def _resolve_choice(role: str, model: str | None, provider: str | None = None) -> ChoiceModel:
    """The model to call: the role's cheapest, or an explicit model.

    An explicit model keeps the catalog rates when it is listed
    there; when it is not listed, the rates are 0 and the cost
    stays unknown (``cost_rp=None`` on the result) instead of a
    guessed rate. ``provider`` names the provider for an
    unlisted model (G33: a local Ollama model is not an
    OpenRouter model, so its result must not be labelled
    ``openrouter``); it is ignored for a catalogued model, whose
    provider comes from the catalog.
    """
    if model is not None:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model must be a non-empty string")
        model = model.strip()
        catalogued = _catalog_choice("openrouter", model)
        if catalogued is not None:
            return catalogued
        return ChoiceModel(
            provider=provider or "openrouter",
            model=model,
            family="",
            rp_per_1k_input=0,
            rp_per_1k_output=0,
            vision=False,
        )
    choice = choose(resolve_role(role))
    if choice is None:
        raise ValueError(f"no model in the router catalog for role {role!r}")
    return choice


def resolve_api_key(
    provider: str,
    *,
    api_key: str | None = None,
    user_id=None,
    dsn: str | None = None,
    key_resolver=None,
) -> str:
    """Find the API key for one provider, without ever printing it.

    Order: an injected ``key_resolver(provider)`` (tests), an
    explicit ``api_key``, then the existing BYOK path
    (``demo.byok_provider.resolve_key``: a fresh OpenRouter
    surrogate from the connected credential, else the vault entry
    or the provider env var). Raises ``KeyError`` with a clear
    message when no key can be found; a key is never invented.
    """
    if key_resolver is not None:
        key = key_resolver(provider)
        if not key or not str(key).strip():
            raise KeyError(
                f"no API key for provider {provider!r}: the injected key resolver returned nothing"
            )
        return str(key)
    if api_key:
        return str(api_key)
    import sys
    from pathlib import Path

    demo_dir = Path(__file__).resolve().parent.parent.parent.parent / "demo"
    if str(demo_dir) not in sys.path:
        sys.path.insert(0, str(demo_dir))
    from demo.byok_provider import resolve_key

    key = resolve_key(provider, None, user_id=user_id, dsn=dsn)
    if not key:
        raise KeyError(f"no API key for provider {provider!r}: the BYOK path returned nothing")
    return key


def _proxy_from_env() -> str | None:
    """Egress proxy for the client, read explicitly from the env.

    httpx's own env parsing is not used (see the module docstring:
    the sandbox ``NO_PROXY`` breaks it), so the proxy is taken
    from ``HTTPS_PROXY`` / ``HTTP_PROXY`` directly. None means
    direct egress.
    """
    return (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
        or None
    )


def proxy_for_url(url: str | None) -> str | None:
    """Egress proxy for one target URL, honouring NO_PROXY safely.

    Local targets (localhost / 127.0.0.1 / ::1 — a local Ollama or a
    mock provider) and hosts listed in ``NO_PROXY``/``no_proxy``
    bypass the proxy; everything else uses it. NO_PROXY is parsed
    here, entry by entry, so the sandbox's bracketed-IPv6 entries
    that break httpx's own parsing are simply skipped.
    """
    if url:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            return None
        no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
        for raw_entry in no_proxy.split(","):
            entry = raw_entry.strip().lower().lstrip(".")
            if not entry or entry.startswith("["):
                continue
            if host == entry or host.endswith("." + entry):
                return None
    return _proxy_from_env()


def _build_client(*, transport=None, timeout: float, url: str | None = None) -> httpx.Client:
    """Build the HTTP client for one completion call.

    A caller-supplied transport (tests use ``httpx.MockTransport``)
    is honoured. Otherwise the client gets the egress proxy
    explicitly (bypassed for local/NO_PROXY targets, see
    :func:`proxy_for_url`) and ``trust_env=False`` so httpx never
    parses the sandbox ``NO_PROXY``, and verifies TLS against the
    system default trust store (see the module docstring: the
    egress proxy's CA lives there, not in httpx's certifi bundle).
    """
    if transport is not None:
        return httpx.Client(transport=transport, timeout=timeout, follow_redirects=False)
    return httpx.Client(
        proxy=proxy_for_url(url),
        trust_env=False,
        verify=ssl.create_default_context(),
        timeout=timeout,
        follow_redirects=False,
    )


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


# ---------------------------------------------------------------------------
# Custom API formats: OpenAI Chat, Anthropic Messages, Gemini native,
# OpenAI Responses. Canonical internal shape stays OpenAI-chat messages /
# function tools; each adapter translates request, response, stream events
# and tool-result turns. Only formats with mock E2E are selectable.
# ---------------------------------------------------------------------------

API_FORMATS = ("openai_chat", "anthropic_messages", "gemini_native", "openai_responses")

#: Formats whose SSE streaming adapter is proven; stream entry points
#: reject anything else instead of silently sending OpenAI-shaped SSE.
STREAM_API_FORMATS = API_FORMATS
AUTH_SCHEMES = ("bearer", "raw", "none")

_DEFAULT_AUTH = {
    "openai_chat": ("Authorization", "bearer"),
    "anthropic_messages": ("x-api-key", "raw"),
    "gemini_native": ("x-goog-api-key", "raw"),
    "openai_responses": ("Authorization", "bearer"),
}
_FORBIDDEN_HEADERS = {
    "host",
    "content-length",
    "content-type",
    "cookie",
    "set-cookie",
    "connection",
    "transfer-encoding",
    "proxy-authorization",
    "te",
    "trailer",
    "upgrade",
    "keep-alive",
    "accept-encoding",
    "anthropic-version",
}


def _check_header_name(name, *, what="header"):
    import re as _re

    if not isinstance(name, str) or not _re.fullmatch(
        r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}", name.strip()
    ):
        raise ValueError(f"Nama {what} tidak valid.")
    cleaned = name.strip()
    if cleaned.lower() in _FORBIDDEN_HEADERS:
        raise ValueError(f"Header {cleaned} tidak boleh dipakai.")
    return cleaned


def validate_auth(auth_header=None, auth_scheme=None, *, api_format="openai_chat"):
    """THE shared auth validator: save-selection, test-connection and
    every completion/stream call go through here, so a forbidden
    header (Host/Cookie/Content-Length/Proxy-Authorization/...) or an
    unknown scheme is rejected on every path, never treated as raw.
    Returns ``(header|None, scheme|None)`` normalised; ``None`` means
    "use the format default". Non-string values are rejected, not
    silently dropped to the default (which would send the key)."""
    if api_format not in API_FORMATS:
        raise ValueError("api_format is not available yet")
    if auth_header is None or (isinstance(auth_header, str) and not auth_header.strip()):
        header = None
    else:
        header = _check_header_name(auth_header, what="header kunci")
    if auth_scheme is None or (isinstance(auth_scheme, str) and not auth_scheme.strip()):
        scheme = None
    elif isinstance(auth_scheme, str) and auth_scheme.strip().lower() in AUTH_SCHEMES:
        scheme = auth_scheme.strip().lower()
    else:
        raise ValueError("auth_scheme is not available yet")
    return header, scheme


def _inet_aton_literal(hostname: str):
    """Decode inet_aton-style IPv4 literals (``2852039166``,
    ``0xa9fea9fe``, ``0251.0376.0251.0376``, ``169.254.43518``) that
    ``ipaddress`` rejects but the system resolver happily connects
    to. Returns an IPv4Address or None when not such a literal."""
    import ipaddress as _ip

    parts = hostname.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    values = []
    for part in parts:
        if not part:
            return None
        try:
            if part.lower().startswith("0x"):
                value = int(part, 16)
            elif len(part) > 1 and part.startswith("0") and part.isdigit():
                value = int(part, 8)
            elif part.isdigit():
                value = int(part, 10)
            else:
                return None
        except ValueError:
            return None
        values.append(value)
    # inet_aton: leading parts are single bytes, the last part fills
    # the remaining bytes.
    if any(v > 255 for v in values[:-1]):
        return None
    last_bits = 8 * (5 - len(values))
    if values[-1] >= 1 << last_bits:
        return None
    packed = 0
    for value in values[:-1]:
        packed = (packed << 8) | value
    packed = (packed << last_bits) | values[-1]
    return _ip.IPv4Address(packed)


def _embedded_ipv4(address):
    """IPv4 embedded in an IPv6 literal (mapped / 6to4 / Teredo /
    NAT64 well-known prefix), else None."""
    import ipaddress as _ip

    if not isinstance(address, _ip.IPv6Address):
        return None
    if address.ipv4_mapped is not None:
        return address.ipv4_mapped
    if address.sixtofour is not None:
        return address.sixtofour
    if address.teredo is not None:
        return address.teredo[1]
    if address in _ip.IPv6Network("64:ff9b::/96"):
        return _ip.IPv4Address(int(address) & 0xFFFFFFFF)
    return None


def reject_non_global_literal_host(hostname) -> None:
    """Reject literal metadata/link-local/private/non-global hosts in
    EVERY mode (incl. private non-strict): canonical IPs, inet_aton
    encodings, IPv4-mapped/embedded IPv6, zone ids, trailing dots and
    metadata hostnames. Explicit loopback (127.0.0.0/8, ::1, and its
    mapped form) stays allowed for a local Ollama. Hostnames that are
    not literals pass here; strict modes additionally require public
    DNS resolution."""
    import ipaddress as _ip

    host = str(hostname or "").strip().lower().rstrip(".")
    if host in ("metadata.google.internal", "metadata"):
        raise ValueError("Base URL tidak boleh menunjuk alamat metadata cloud.")
    literal = None
    candidate = host.split("%", 1)[0]  # strip IPv6 zone id (%25eth0)
    try:
        literal = _ip.ip_address(candidate)
    except ValueError:
        literal = _inet_aton_literal(candidate)
    if literal is None:
        return
    embedded = _embedded_ipv4(literal)
    effective = embedded if embedded is not None else literal
    if effective.is_loopback:
        return
    if not effective.is_global or not literal.is_global:
        raise ValueError(
            "Base URL tidak boleh menunjuk alamat IP private, "
            "link-local, atau metadata. Loopback lokal tetap boleh."
        )


def validate_custom_headers(custom_headers, *, auth_header=None, api_format="openai_chat"):
    """Validate non-auth custom headers; returns a clean dict. Values
    live only in memory/vault, never logged. Max 8, no CRLF/NUL, no
    case-insensitive duplicates, never overrides auth/content-type."""
    if custom_headers is None:
        return {}
    if isinstance(custom_headers, (list, tuple)):
        items = []
        for entry in custom_headers:
            if isinstance(entry, dict):
                items.append((entry.get("name"), entry.get("value")))
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                items.append((entry[0], entry[1]))
            else:
                raise ValueError("Header tambahan tidak valid.")
    elif isinstance(custom_headers, dict):
        items = list(custom_headers.items())
    else:
        raise ValueError("Header tambahan tidak valid.")
    if len(items) > 8:
        raise ValueError("Header tambahan maksimal 8.")
    clean_auth_header, _ = validate_auth(auth_header, None, api_format=api_format)
    default_header = _DEFAULT_AUTH[api_format][0]
    reserved = {
        (clean_auth_header or default_header).lower(),
        "authorization",
        "x-api-key",
        "x-goog-api-key",
    }
    out, seen = {}, set()
    for name, value in items:
        cleaned = _check_header_name(name, what="header tambahan")
        low = cleaned.lower()
        if low in seen:
            raise ValueError("Header tambahan duplikat.")
        if low in reserved:
            raise ValueError("Header tambahan tidak boleh menimpa header kunci.")
        if not isinstance(value, str) or len(value) > 1024 or any(c in value for c in "\r\n\x00"):
            raise ValueError("Nilai header tambahan tidak valid.")
        seen.add(low)
        out[cleaned] = value
    return out


def api_auth_headers(
    api_key,
    *,
    api_format="openai_chat",
    auth_header=None,
    auth_scheme=None,
    custom_headers=None,
):
    """Headers for one call: content-type, custom, then auth last.
    Scheme ``none`` sends no key header at all (the header name is
    still validated, so ``none`` + ``Host`` is rejected, not sent)."""
    clean_header, clean_scheme = validate_auth(auth_header, auth_scheme, api_format=api_format)
    default_header, default_scheme = _DEFAULT_AUTH[api_format]
    header = clean_header or default_header
    scheme = clean_scheme or default_scheme
    headers = {"Content-Type": "application/json"}
    if api_format == "anthropic_messages":
        headers["anthropic-version"] = "2023-06-01"
    headers.update(
        validate_custom_headers(custom_headers, auth_header=header, api_format=api_format)
    )
    if scheme != "none":
        headers[header] = f"Bearer {api_key}" if scheme == "bearer" else str(api_key)
    return headers


def api_endpoint_url(base_url, *, api_format="openai_chat", model="", stream=False):
    """Endpoint URL for a format; suffix never doubled. Gemini model is
    one quoted path segment (no /, ?, #, whitespace, traversal)."""
    from urllib.parse import quote

    base = str(base_url or "").rstrip("/")
    if api_format == "openai_chat":
        return base if base.endswith("/chat/completions") else base + "/chat/completions"
    if api_format == "anthropic_messages":
        return base if base.endswith("/messages") else base + "/messages"
    if api_format == "openai_responses":
        return base if base.endswith("/responses") else base + "/responses"
    if api_format == "gemini_native":
        base = base.removesuffix("/openai")
        action = "streamGenerateContent" if stream else "generateContent"
        for suffix in (":generateContent", ":streamGenerateContent"):
            if base.endswith(suffix):
                url = base[: -len(suffix)] + ":" + action
                break
        else:
            if not model or any(c in str(model) for c in "/?# \t\r\n") or ".." in str(model):
                raise ValueError("Nama model tidak valid untuk Gemini.")
            url = f"{base}/models/{quote(str(model), safe='.-_')}:{action}"
        if stream:
            url += ("&" if "?" in url else "?") + "alt=sse"
        return url
    raise ValueError("api_format is not available yet")


def _redact(text, secrets):
    """Strip key/custom-header values (exact, Bearer-prefixed, and
    generic credential patterns a provider might echo back) from any
    provider error detail before it reaches a caller or a log."""
    import re as _re

    out = str(text or "")
    for secret in secrets or []:
        if secret and len(str(secret)) >= 2:
            out = out.replace(f"Bearer {secret}", "Bearer [redacted]")
            out = out.replace(str(secret), "[redacted]")
    out = _re.sub(r"(?i)\bBearer\s+\S+", "Bearer [redacted]", out)
    out = _re.sub(
        r"(?i)\b(authorization|x-api-key|x-goog-api-key|api[_-]?key|cookie)"
        r"(\s*[:=]\s*)\S+",
        r"\1\2[redacted]",
        out,
    )
    return out[:300]


def _text_of(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            p.get("text", "")
            for p in content
            if isinstance(p, dict) and p.get("type") in ("text", "input_text", "output_text")
        )
    return str(content)


def _args_dict(arguments, *, provider, model, name=""):
    import json as _json

    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            parsed = _json.loads(arguments) if arguments.strip() else {}
        except ValueError as exc:
            raise CompletionError(
                f"{provider}/{model} returned unparsable tool arguments for {name!r}"
            ) from exc
        if isinstance(parsed, dict):
            return parsed
    raise CompletionError(
        f"{provider}/{model} returned tool arguments that are not an object for {name!r}"
    )


def _tool_name_map(messages):
    names = {}
    for m in messages:
        for call in m.get("tool_calls") or []:
            if isinstance(call, dict) and call.get("id"):
                fn = call.get("function") or {}
                if fn.get("name"):
                    names[str(call["id"])] = fn["name"]
    return names


def _image_parts(content):
    if isinstance(content, str) or content is None:
        if content:
            yield ("text", content)
        return
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                yield ("text", str(part))
                continue
            if part.get("type") in ("text", "input_text", "output_text"):
                yield ("text", part.get("text", ""))
            elif part.get("type") == "image_url":
                iu = part.get("image_url") or {}
                yield ("image", iu.get("url", "") if isinstance(iu, dict) else "")


def _gemini_schema(schema):
    if isinstance(schema, dict):
        return {
            k: _gemini_schema(v)
            for k, v in schema.items()
            if k not in ("additionalProperties", "$schema", "examples")
        }
    if isinstance(schema, list):
        return [_gemini_schema(v) for v in schema]
    return schema


def _function_tools(tools):
    return [
        t.get("function") or {}
        for t in tools or []
        if isinstance(t, dict) and t.get("type") == "function"
    ]


def _build_body(canonical, api_format, *, stream=False):
    import json as _json

    messages = canonical["messages"]
    tools = canonical.get("tools")
    tool_choice = canonical.get("tool_choice")
    if api_format == "openai_chat":
        body = dict(canonical)
        if stream:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        return body
    if api_format == "anthropic_messages":
        from .translate import translate_request

        body_in = dict(canonical)
        if stream:
            body_in["stream"] = True
        return translate_request(body_in, source="openai", target="anthropic").payload
    system = "\n\n".join(
        _text_of(m.get("content"))
        for m in messages
        if m.get("role") in ("system", "developer") and _text_of(m.get("content"))
    )
    names = _tool_name_map(messages)
    if api_format == "openai_responses":
        items = []
        for m in messages:
            role = m.get("role")
            if role in ("system", "developer"):
                continue
            if role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": str(m.get("tool_call_id") or ""),
                        "output": _text_of(m.get("content")),
                    }
                )
                continue
            parts = []
            for kind, value in _image_parts(m.get("content")):
                if kind == "text" and value:
                    parts.append(
                        {
                            "type": "output_text" if role == "assistant" else "input_text",
                            "text": value,
                        }
                    )
                elif kind == "image" and value:
                    parts.append({"type": "input_image", "image_url": value})
            if parts:
                items.append({"role": role, "content": parts})
            for call in m.get("tool_calls") or []:
                fn = call.get("function") or {}
                args = fn.get("arguments")
                items.append(
                    {
                        "type": "function_call",
                        "call_id": str(call.get("id") or ""),
                        "name": fn.get("name", ""),
                        "arguments": args
                        if isinstance(args, str)
                        else _json.dumps(args or {}, ensure_ascii=False),
                    }
                )
        body = {
            "model": canonical["model"],
            "input": items,
            "temperature": canonical.get("temperature", 0.0),
            "max_output_tokens": canonical.get("max_tokens", 1024),
            "store": False,
        }
        if system:
            body["instructions"] = system
        if tools is not None:
            body["tools"] = [
                {
                    "type": "function",
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                }
                for fn in _function_tools(tools)
            ]
        if tool_choice is not None:
            if isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
                body["tool_choice"] = {
                    "type": "function",
                    "name": (tool_choice.get("function") or {}).get("name", ""),
                }
            else:
                body["tool_choice"] = tool_choice
        if stream:
            body["stream"] = True
        return body
    # gemini_native
    contents = []
    for m in messages:
        role = m.get("role")
        if role in ("system", "developer"):
            continue
        if role == "tool":
            name = m.get("name") or names.get(str(m.get("tool_call_id") or ""), "")
            if not name:
                raise ValueError(
                    "Hasil alat untuk Gemini butuh nama alat dari panggilan sebelumnya."
                )
            raw = _text_of(m.get("content"))
            try:
                parsed = _json.loads(raw)
                response = parsed if isinstance(parsed, dict) else {"result": parsed}
            except ValueError:
                response = {"result": raw}
            fr = {"name": name, "response": response}
            if m.get("tool_call_id"):
                fr["id"] = str(m["tool_call_id"])
            contents.append({"role": "user", "parts": [{"functionResponse": fr}]})
            continue
        parts = []
        for kind, value in _image_parts(m.get("content")):
            if kind == "text" and value:
                parts.append({"text": value})
            elif kind == "image" and value:
                if value.startswith("data:") and "," in value:
                    header, data = value[5:].split(",", 1)
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": header.split(";")[0] or "image/png",
                                "data": data,
                            }
                        }
                    )
                else:
                    parts.append({"fileData": {"fileUri": value}})
        for call in m.get("tool_calls") or []:
            fn = call.get("function") or {}
            fc = {
                "name": fn.get("name", ""),
                "args": _args_dict(
                    fn.get("arguments", {}),
                    provider="gemini",
                    model=canonical["model"],
                    name=fn.get("name", ""),
                ),
            }
            if call.get("id"):
                fc["id"] = str(call["id"])
            part = {"functionCall": fc}
            sig = call.get("thought_signature") or call.get("thoughtSignature")
            if sig:
                part["thoughtSignature"] = sig
            parts.append(part)
        contents.append(
            {
                "role": "model" if role == "assistant" else "user",
                "parts": parts or [{"text": ""}],
            }
        )
    body = {
        "contents": contents,
        "generationConfig": {
            "temperature": canonical.get("temperature", 0.0),
            "maxOutputTokens": canonical.get("max_tokens", 1024),
        },
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if tools is not None:
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": fn.get("name", ""),
                        "description": fn.get("description", ""),
                        "parameters": _gemini_schema(
                            fn.get("parameters") or {"type": "object", "properties": {}}
                        ),
                    }
                    for fn in _function_tools(tools)
                ]
            }
        ]
    if tool_choice is not None:
        mode, allowed = "AUTO", None
        if tool_choice == "none":
            mode = "NONE"
        elif tool_choice == "required":
            mode = "ANY"
        elif isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
            mode = "ANY"
            allowed = [(tool_choice.get("function") or {}).get("name", "")]
        cfg = {"mode": mode}
        if allowed:
            cfg["allowedFunctionNames"] = allowed
        body["toolConfig"] = {"functionCallingConfig": cfg}
    return body


def _parse_gemini(payload, *, provider, model):
    if not isinstance(payload, dict):
        raise CompletionError(f"{provider}/{model} returned a reply that is not a JSON object")
    feedback = payload.get("promptFeedback") or {}
    candidates = payload.get("candidates") or []
    if not candidates:
        reason = feedback.get("blockReason") if isinstance(feedback, dict) else None
        raise CompletionError(
            f"{provider}/{model} returned no candidates"
            + (f" (blocked: {reason})" if reason else "")
        )
    cand = candidates[0] if isinstance(candidates[0], dict) else {}
    parts = ((cand.get("content") or {}).get("parts")) or []
    text, calls = "", []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str):
            text += part["text"]
        fc = part.get("functionCall")
        if isinstance(fc, dict) and fc.get("name"):
            call = {
                "id": str(fc.get("id") or f"gemini-call-{len(calls)}"),
                "name": fc["name"],
                "arguments": fc.get("args") if isinstance(fc.get("args"), dict) else {},
            }
            if part.get("thoughtSignature"):
                call["thought_signature"] = part["thoughtSignature"]
            calls.append(call)
    finish_raw = cand.get("finishReason")
    if not text.strip() and not calls:
        raise CompletionError(
            f"{provider}/{model} returned an empty completion"
            + (f" (finishReason: {finish_raw})" if finish_raw else "")
        )
    usage = payload.get("usageMetadata") or {}
    finish = {"STOP": "stop", "MAX_TOKENS": "length"}.get(finish_raw, "stop")
    if calls:
        finish = "tool_calls"
    return (
        text,
        int(usage.get("promptTokenCount") or 0),
        int(usage.get("candidatesTokenCount") or 0),
        calls,
        finish,
    )


def _parse_responses(payload, *, provider, model):
    if not isinstance(payload, dict):
        raise CompletionError(f"{provider}/{model} returned a reply that is not a JSON object")
    if payload.get("error"):
        err = payload["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise CompletionError(f"{provider}/{model} rejected the request: {msg}")
    text, calls = "", []
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") in ("output_text", "text"):
                    text += part.get("text", "")
        elif item.get("type") == "function_call" and item.get("name"):
            calls.append(
                {
                    "id": str(item.get("call_id") or item.get("id") or f"call_{len(calls)}"),
                    "name": item["name"],
                    "arguments": _args_dict(
                        item.get("arguments", "{}"),
                        provider=provider,
                        model=model,
                        name=item["name"],
                    ),
                }
            )
    if not text and isinstance(payload.get("output_text"), str):
        text = payload["output_text"]
    if not text.strip() and not calls:
        raise CompletionError(f"{provider}/{model} returned an empty completion")
    usage = payload.get("usage") or {}
    incomplete = (payload.get("incomplete_details") or {}).get("reason")
    finish = "tool_calls" if calls else ("length" if incomplete == "max_output_tokens" else "stop")
    return (
        text,
        int(usage.get("input_tokens") or 0),
        int(usage.get("output_tokens") or 0),
        calls,
        finish,
    )


def _parse_payload(payload, api_format, *, provider, model):
    if api_format == "anthropic_messages":
        from .translate import translate_response

        payload = translate_response(payload, source="anthropic", target="openai").payload
        return _parse_reply(payload, provider=provider, model=model)
    if api_format == "gemini_native":
        return _parse_gemini(payload, provider=provider, model=model)
    if api_format == "openai_responses":
        return _parse_responses(payload, provider=provider, model=model)
    return _parse_reply(payload, provider=provider, model=model)


def _prepare(
    messages,
    *,
    role,
    model,
    api_key,
    user_id,
    dsn,
    temperature,
    max_tokens,
    base_url,
    key_resolver,
    tools,
    tool_choice,
    provider,
    api_format,
    auth_header,
    auth_scheme,
    custom_headers,
    stream=False,
):
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty list")
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or "role" not in m or "content" not in m:
            raise ValueError(f"messages[{i}] must be a dict with 'role' and 'content'")
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")
    if stream and api_format not in STREAM_API_FORMATS:
        raise ValueError("api_format is not available for streaming yet")
    # Shared validator first: forbidden header / unknown scheme is
    # rejected before any key is resolved or any request is built.
    clean_auth_header, clean_auth_scheme = validate_auth(
        auth_header, auth_scheme, api_format=api_format
    )
    clean_custom = validate_custom_headers(
        custom_headers, auth_header=clean_auth_header, api_format=api_format
    )
    provider_name = provider.strip().lower() if isinstance(provider, str) else ""
    if provider is not None and not isinstance(provider, str):
        raise ValueError("provider tidak valid")
    # Fail-closed endpoint: the OpenRouter default is ONLY for the
    # hosted/OpenRouter path in plain OpenAI-chat shape. A custom
    # provider, a non-OpenAI format, or custom auth/headers without a
    # base URL must never fall through to it with a key attached.
    if not base_url and (
        provider_name not in ("", "openrouter", "hosted")
        or api_format != "openai_chat"
        or clean_auth_header is not None
        or clean_auth_scheme not in (None, "bearer")
        or clean_custom
    ):
        raise ValueError(
            "Base URL wajib diisi untuk provider ini; kunci tidak dikirim ke endpoint bawaan."
        )
    if base_url:
        from urllib.parse import urlparse as _urlparse

        if not isinstance(base_url, str):
            raise ValueError("Base URL tidak valid.")
        _parsed = _urlparse(base_url.strip())
        if _parsed.scheme not in ("http", "https") or not _parsed.hostname:
            raise ValueError("Base URL harus http(s) dengan host yang jelas.")
        if _parsed.username or _parsed.password or _parsed.query or _parsed.fragment:
            raise ValueError("Base URL tidak boleh berisi kredensial, query, atau fragment.")
        try:
            _ = _parsed.port
        except ValueError as exc:
            raise ValueError("Base URL tidak valid.") from exc
        reject_non_global_literal_host(_parsed.hostname)
    choice = _resolve_choice(role, model, provider)
    if clean_auth_scheme == "none":
        # No key is sent, so none is resolved/read either.
        key = ""
    else:
        key = resolve_api_key(
            choice.provider,
            api_key=api_key,
            user_id=user_id,
            dsn=dsn,
            key_resolver=key_resolver,
        )
    base = (
        base_url.strip() if isinstance(base_url, str) and base_url.strip() else OPENROUTER_API_BASE
    ).rstrip("/")
    canonical = {
        "model": choice.model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools is not None:
        canonical["tools"] = tools
    if tool_choice is not None:
        canonical["tool_choice"] = tool_choice
    body = _build_body(canonical, api_format, stream=stream)
    url = api_endpoint_url(base, api_format=api_format, model=choice.model, stream=stream)
    headers = api_auth_headers(
        key,
        api_format=api_format,
        auth_header=clean_auth_header,
        auth_scheme=clean_auth_scheme,
        custom_headers=clean_custom,
    )
    secrets = [key, api_key, *clean_custom.values()]
    return choice, key, url, body, headers, secrets


def _result(choice, parsed):
    text, in_tok, out_tok, calls, finish = parsed
    catalogued = _catalog_choice(choice.provider, choice.model)
    return CompletionResult(
        text=text,
        provider=choice.provider,
        model=choice.model,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_rp=compute_cost(catalogued, in_tok, out_tok) if catalogued else None,
        tool_calls=calls,
        finish_reason=finish,
    )


def _http_error(choice, response, secrets):
    detail = ""
    try:
        data = response.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            detail = err.get("message", "")
        elif isinstance(err, str):
            detail = err
        detail = detail or (data.get("message", "") if isinstance(data, dict) else "")
    except ValueError:
        detail = response.text[:300]
    detail = _redact(detail, secrets)
    return CompletionError(
        f"{choice.provider}/{choice.model} rejected the request"
        + (f": {detail}" if detail else ""),
        status=response.status_code,
    )


def complete_messages(
    messages: list[dict],
    *,
    role: str = "reader",
    model: str | None = None,
    api_key: str | None = None,
    user_id=None,
    dsn: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    timeout: float = 60.0,
    base_url: str | None = None,
    transport=None,
    client: httpx.Client | None = None,
    key_resolver=None,
    tools: list[dict] | None = None,
    tool_choice=None,
    provider: str | None = None,
    api_format: str = "openai_chat",
    auth_header: str | None = None,
    auth_scheme: str | None = None,
    custom_headers=None,
) -> CompletionResult:
    """Complete a full message list in any proven ``API_FORMATS`` wire
    format. Canonical messages/tools are OpenAI-chat shaped; adapters
    translate request/response/tool turns per format. Redirects are
    never followed; provider error detail is redacted of key/header
    values."""
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    choice, _key, url, body, headers, secrets = _prepare(
        messages,
        role=role,
        model=model,
        api_key=api_key,
        user_id=user_id,
        dsn=dsn,
        temperature=temperature,
        max_tokens=max_tokens,
        base_url=base_url,
        key_resolver=key_resolver,
        tools=tools,
        tool_choice=tool_choice,
        provider=provider,
        api_format=api_format,
        auth_header=auth_header,
        auth_scheme=auth_scheme,
        custom_headers=custom_headers,
    )
    own_client = client is None
    http = (
        client
        if client is not None
        else _build_client(transport=transport, timeout=timeout, url=url)
    )
    try:
        try:
            response = http.post(
                url,
                json=body,
                headers=headers,
                timeout=timeout,
                follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise CompletionError(
                f"{choice.provider}/{choice.model} timed out after {timeout}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise CompletionError(
                _redact(
                    f"{choice.provider}/{choice.model} request failed: {type(exc).__name__}: {exc}",
                    secrets,
                )
            ) from exc
        if response.status_code < 200 or response.status_code >= 300:
            raise _http_error(choice, response, secrets)
        try:
            payload = response.json()
        except ValueError as exc:
            raise CompletionError(
                f"{choice.provider}/{choice.model} returned a reply that is not valid JSON"
            ) from exc
        try:
            parsed = _parse_payload(
                payload, api_format, provider=choice.provider, model=choice.model
            )
        except CompletionError as exc:
            raise CompletionError(_redact(exc.message, secrets), status=exc.status) from exc
        return _result(choice, parsed)
    finally:
        if own_client:
            http.close()


def stream_messages(
    messages: list[dict],
    *,
    on_token=None,
    role: str = "reader",
    model: str | None = None,
    api_key: str | None = None,
    user_id=None,
    dsn: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    timeout: float = 60.0,
    base_url: str | None = None,
    transport=None,
    client: httpx.Client | None = None,
    key_resolver=None,
    tools: list[dict] | None = None,
    tool_choice=None,
    provider: str | None = None,
    api_format: str = "openai_chat",
    auth_header: str | None = None,
    auth_scheme: str | None = None,
    custom_headers=None,
) -> CompletionResult:
    """Streaming completion for every proven format. ``on_token`` gets
    each text piece as it arrives; the result carries full text, usage,
    and tool calls (arguments parsed). A plain-JSON answer to a stream
    request is parsed as a normal reply, text delivered once. Stream
    errors and empty streams raise CompletionError, redacted."""
    import json as _json

    if timeout <= 0:
        raise ValueError("timeout must be positive")
    choice, _key, url, body, headers, secrets = _prepare(
        messages,
        role=role,
        model=model,
        api_key=api_key,
        user_id=user_id,
        dsn=dsn,
        temperature=temperature,
        max_tokens=max_tokens,
        base_url=base_url,
        key_resolver=key_resolver,
        tools=tools,
        tool_choice=tool_choice,
        provider=provider,
        api_format=api_format,
        auth_header=auth_header,
        auth_scheme=auth_scheme,
        custom_headers=custom_headers,
        stream=True,
    )
    own_client = client is None
    http = (
        client
        if client is not None
        else _build_client(transport=transport, timeout=timeout, url=url)
    )
    text_parts, calls_map, usage = [], {}, {"in": 0, "out": 0}
    finish = [None]
    counter = [0]

    def emit(piece):
        if piece:
            text_parts.append(piece)
            if on_token:
                on_token(piece)

    def call_slot(key):
        return calls_map.setdefault(key, {"id": "", "name": "", "arguments": ""})

    def next_key():
        counter[0] += 1
        return f"slot-{counter[0]}"

    try:
        try:
            with http.stream(
                "POST",
                url,
                json=body,
                headers=headers,
                timeout=timeout,
                follow_redirects=False,
            ) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    response.read()
                    raise _http_error(choice, response, secrets)
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    response.read()
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise CompletionError(
                            f"{choice.provider}/{choice.model} returned a reply "
                            "that is not valid JSON"
                        ) from exc
                    try:
                        parsed = _parse_payload(
                            payload, api_format, provider=choice.provider, model=choice.model
                        )
                    except CompletionError as exc:
                        raise CompletionError(
                            _redact(exc.message, secrets), status=exc.status
                        ) from exc
                    if parsed[0]:
                        emit(parsed[0])
                    return _result(choice, parsed)
                event_name = ""
                for line in response.iter_lines():
                    if line.startswith("event:"):
                        event_name = line[6:].strip()
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = _json.loads(data)
                    except ValueError as exc:
                        raise CompletionError(
                            f"{choice.provider}/{choice.model} sent a broken stream chunk"
                        ) from exc
                    if isinstance(chunk, dict):
                        _stream_chunk(
                            chunk,
                            event_name,
                            api_format,
                            emit,
                            call_slot,
                            next_key,
                            usage,
                            finish,
                            choice,
                            secrets,
                        )
                    event_name = ""
        except CompletionError:
            raise
        except httpx.TimeoutException as exc:
            raise CompletionError(
                f"{choice.provider}/{choice.model} timed out after {timeout}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise CompletionError(
                _redact(
                    f"{choice.provider}/{choice.model} request failed: {type(exc).__name__}: {exc}",
                    secrets,
                )
            ) from exc
    finally:
        if own_client:
            http.close()
    calls = []
    for slot in calls_map.values():
        if not slot["name"]:
            continue
        call = {
            "id": slot["id"] or f"call_{len(calls)}",
            "name": slot["name"],
            "arguments": _args_dict(
                slot["arguments"] or "{}",
                provider=choice.provider,
                model=choice.model,
                name=slot["name"],
            ),
        }
        if slot.get("thought_signature"):
            call["thought_signature"] = slot["thought_signature"]
        calls.append(call)
    text = "".join(text_parts)
    if not text.strip() and not calls:
        raise CompletionError(f"{choice.provider}/{choice.model} returned an empty completion")
    return _result(
        choice,
        (text, usage["in"], usage["out"], calls, "tool_calls" if calls else (finish[0] or "stop")),
    )


def _stream_chunk(
    chunk, event_name, api_format, emit, call_slot, next_key, usage, finish, choice, secrets
):
    kind = chunk.get("type") or event_name
    if kind == "error" or (chunk.get("error") and api_format != "openai_responses"):
        err = chunk.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise CompletionError(
            _redact(f"{choice.provider}/{choice.model} stream error: {msg}", secrets)
        )
    if api_format == "openai_chat":
        u = chunk.get("usage") or {}
        usage["in"] = int(u.get("prompt_tokens") or usage["in"])
        usage["out"] = int(u.get("completion_tokens") or usage["out"])
        for ch in chunk.get("choices") or []:
            if ch.get("finish_reason"):
                finish[0] = ch["finish_reason"]
            delta = ch.get("delta") or {}
            emit(delta.get("content") or "")
            for raw in delta.get("tool_calls") or []:
                slot = call_slot(raw.get("index", 0))
                if raw.get("id"):
                    slot["id"] = raw["id"]
                fn = raw.get("function") or {}
                slot["name"] += fn.get("name") or ""
                slot["arguments"] += fn.get("arguments") or ""
    elif api_format == "anthropic_messages":
        if kind == "message_start":
            u = (chunk.get("message") or {}).get("usage") or {}
            usage["in"] = int(u.get("input_tokens") or 0)
            usage["out"] = int(u.get("output_tokens") or 0)
        elif kind == "content_block_start":
            block = chunk.get("content_block") or {}
            if block.get("type") == "tool_use":
                slot = call_slot(chunk.get("index", 0))
                slot["id"] = block.get("id") or slot["id"]
                slot["name"] = block.get("name") or slot["name"]
        elif kind == "content_block_delta":
            delta = chunk.get("delta") or {}
            if delta.get("type") == "text_delta":
                emit(delta.get("text") or "")
            elif delta.get("type") == "input_json_delta":
                call_slot(chunk.get("index", 0))["arguments"] += delta.get("partial_json") or ""
        elif kind == "message_delta":
            u = chunk.get("usage") or {}
            if u.get("output_tokens") is not None:
                usage["out"] = int(u["output_tokens"])  # cumulative
            stop = (chunk.get("delta") or {}).get("stop_reason")
            finish[0] = {
                "end_turn": "stop",
                "tool_use": "tool_calls",
                "max_tokens": "length",
                "stop_sequence": "stop",
            }.get(stop, finish[0])
    elif api_format == "gemini_native":
        u = chunk.get("usageMetadata") or {}
        usage["in"] = int(u.get("promptTokenCount") or usage["in"])
        usage["out"] = int(u.get("candidatesTokenCount") or usage["out"])
        for cand in chunk.get("candidates") or []:
            if cand.get("finishReason"):
                finish[0] = {"STOP": "stop", "MAX_TOKENS": "length"}.get(
                    cand["finishReason"], "stop"
                )
            for part in ((cand.get("content") or {}).get("parts")) or []:
                if isinstance(part.get("text"), str):
                    emit(part["text"])
                fc = part.get("functionCall")
                if isinstance(fc, dict) and fc.get("name"):
                    import json as _json

                    slot = call_slot(next_key())  # one whole call per part
                    slot["id"] = str(fc.get("id") or "")
                    slot["name"] = fc["name"]
                    slot["arguments"] = _json.dumps(fc.get("args") or {})
                    if part.get("thoughtSignature"):
                        slot["thought_signature"] = part["thoughtSignature"]
    elif api_format == "openai_responses":
        if kind == "response.output_text.delta":
            emit(chunk.get("delta") or "")
        elif kind == "response.output_item.added":
            item = chunk.get("item") or {}
            if item.get("type") == "function_call":
                slot = call_slot(item.get("id") or chunk.get("output_index", 0))
                slot["id"] = item.get("call_id") or slot["id"]
                slot["name"] = item.get("name") or slot["name"]
                if item.get("arguments"):
                    slot["arguments"] = item["arguments"]
        elif kind == "response.function_call_arguments.delta":
            call_slot(chunk.get("item_id") or chunk.get("output_index", 0))["arguments"] += (
                chunk.get("delta") or ""
            )
        elif kind == "response.function_call_arguments.done":
            slot = call_slot(chunk.get("item_id") or chunk.get("output_index", 0))
            if chunk.get("arguments"):
                slot["arguments"] = chunk["arguments"]
            if chunk.get("name"):
                slot["name"] = chunk["name"]
        elif kind in ("response.completed", "response.incomplete"):
            resp = chunk.get("response") or {}
            u = resp.get("usage") or {}
            usage["in"] = int(u.get("input_tokens") or usage["in"])
            usage["out"] = int(u.get("output_tokens") or usage["out"])
            for item in resp.get("output") or []:
                if isinstance(item, dict) and item.get("type") == "function_call":
                    slot = call_slot(item.get("id") or item.get("call_id"))
                    slot["id"] = item.get("call_id") or slot["id"]
                    slot["name"] = item.get("name") or slot["name"]
                    if item.get("arguments"):
                        slot["arguments"] = item["arguments"]
        elif kind in ("response.failed", "response.error", "error"):
            resp = chunk.get("response") or {}
            err = resp.get("error") or chunk.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise CompletionError(
                _redact(f"{choice.provider}/{choice.model} stream error: {msg}", secrets)
            )


def complete_detailed(
    prompt: str,
    *,
    role: str = "reader",
    model: str | None = None,
    api_key: str | None = None,
    user_id=None,
    dsn: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    timeout: float = 60.0,
    base_url: str | None = None,
    transport=None,
    client: httpx.Client | None = None,
    key_resolver=None,
    provider: str | None = None,
    api_format: str = "openai_chat",
    auth_header: str | None = None,
    auth_scheme: str | None = None,
    custom_headers=None,
) -> CompletionResult:
    """Complete one prompt through the router's cheapest model.

    ``role`` picks the model (see ``ROLE_ALIASES``); ``model``
    overrides the choice with one explicit model id. ``prompt``
    is sent as a single user message. ``temperature`` defaults
    to 0: the judge and decomposer prompts ask for JSON, and a
    deterministic reply is what they need. ``transport`` takes
    an httpx transport (tests pass ``httpx.MockTransport``);
    ``client`` takes a caller-owned ``httpx.Client`` (not
    closed here). ``key_resolver`` takes a ``provider -> key``
    callable (tests inject a fake key); without it the key comes
    from the BYOK path.

    Raises ``KeyError`` when no key can be found and
    ``CompletionError`` on any transport, HTTP, or reply failure.
    """
    if not isinstance(prompt, str) or prompt == "":
        raise ValueError("prompt must be a non-empty string")
    return complete_messages(
        [{"role": "user", "content": prompt}],
        role=role,
        model=model,
        api_key=api_key,
        user_id=user_id,
        dsn=dsn,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        base_url=base_url,
        transport=transport,
        client=client,
        key_resolver=key_resolver,
        provider=provider,
        api_format=api_format,
        auth_header=auth_header,
        auth_scheme=auth_scheme,
        custom_headers=custom_headers,
    )


def complete(
    prompt: str,
    *,
    role: str = "reader",
    model: str | None = None,
    api_key: str | None = None,
    user_id=None,
    dsn: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1024,
    timeout: float = 60.0,
    base_url: str | None = None,
    transport=None,
    client: httpx.Client | None = None,
    key_resolver=None,
    provider: str | None = None,
    api_format: str = "openai_chat",
    auth_header: str | None = None,
    auth_scheme: str | None = None,
    custom_headers=None,
) -> str:
    """Complete one prompt and return the model's text.

    Thin wrapper over :func:`complete_detailed`: same arguments,
    same errors (``KeyError`` for a missing key,
    ``CompletionError`` for any call failure), just the text.
    This is the ``complete(prompt)`` callable the retrieval seams
    take.
    """
    return complete_detailed(
        prompt,
        role=role,
        model=model,
        api_key=api_key,
        user_id=user_id,
        dsn=dsn,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        base_url=base_url,
        transport=transport,
        client=client,
        key_resolver=key_resolver,
        provider=provider,
        api_format=api_format,
        auth_header=auth_header,
        auth_scheme=auth_scheme,
        custom_headers=custom_headers,
    ).text


def default_llm_complete(*, role: str = "reader", **kwargs):
    """Build the ``complete(prompt)`` callable for a role.

    The explicit opt-in seam for the retrieval modules: pass the
    returned callable as ``llm_complete`` to ``HippoRAGRetriever``
    or ``retrieve_with_decomposition`` (or pass the string
    ``"default"`` there and let them resolve it). Building the
    callable makes no network call and needs no key; the key is
    resolved (and a missing key reported) on the first call.
    Extra keyword arguments are passed through to :func:`complete`
    (``model=``, ``api_key=``, ``transport=``, ``key_resolver=``,
    ...), so tests can bind a fake transport here once.
    """

    def _complete(prompt: str) -> str:
        return complete(prompt, role=role, **kwargs)

    return _complete


def resolve_llm_complete(llm_complete, *, role: str = "reader", **kwargs):
    """Resolve an ``llm_complete`` seam value to a callable or None.

    ``None`` stays None (the caller runs its deterministic path).
    A callable passes through unchanged. The string ``"default"``
    resolves to :func:`default_llm_complete` for the role: the
    explicit opt-in to the router's live completion. Anything
    else raises ``ValueError`` instead of being silently treated
    as no LLM.
    """
    if llm_complete is None:
        return None
    if callable(llm_complete):
        return llm_complete
    if isinstance(llm_complete, str) and llm_complete == "default":
        return default_llm_complete(role=role, **kwargs)
    raise ValueError(
        f'llm_complete must be a callable, the string "default", or None, not {llm_complete!r}'
    )


def make_call_fn(prompt: str, **kwargs):
    """Build a ``call_fn(entry)`` for ``fallback.call_with_fallback``.

    The returned function calls :func:`complete_detailed` with
    the chain entry's model and wraps the result in a
    ``CallResult`` (text plus token counts), so the fallback
    executor can charge the call and fall through to the next
    tier on a retryable failure. ``prompt`` and the keyword
    arguments (``api_key=``, ``transport=``, ``key_resolver=``,
    ...) are bound at build time; only the model comes from the
    entry.
    """
    if not isinstance(prompt, str) or prompt == "":
        raise ValueError("prompt must be a non-empty string")

    def call_fn(entry) -> CallResult:
        result = complete_detailed(prompt, model=entry.model, **kwargs)
        return CallResult(
            value=result.text, input_tokens=result.input_tokens, output_tokens=result.output_tokens
        )

    return call_fn
