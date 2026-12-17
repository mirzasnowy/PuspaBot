"""Own-model selection for the PWA Settings screen (G33).

A user picks one of three model sources, and the choice is
persisted in Postgres (table ``model_settings``, one row per
user) so it survives a restart. The choice is then wired into
the router's completion path: :func:`complete_with_selection`
resolves the stored selection to the ``base_url`` / ``api_key`` /
``model`` arguments of :func:`puspa.router.complete.complete_messages`
and calls it, so the selected endpoint is really the one that
receives the request — the selection is not just stored.

The three sources (decision locked with Nero, see
``docs/modes-decision.md``):

- ``hosted`` — the Puspa default. No base URL, no key, no model
  override: the router behaves exactly as it does today.
- ``byok`` — bring your own key. The key lives ONLY in the
  existing per-user vault (``puspa.accounts.vault``, entry
  ``byok:<provider>``, envelope-encrypted with the vault master
  key). This module never accepts, stores, logs, or returns a
  key anywhere else: :func:`save_selection` takes no key at all
  and refuses any payload that carries one, and the selection
  row holds no key column. A BYOK key is written only through
  :func:`save_byok_key` and read only through
  :func:`resolve_completion_kwargs` at call time.
- ``local`` — a local OpenAI-compatible model (Ollama default
  ``http://localhost:11434/v1``). The base URL must be a valid
  http(s) URL; a key is not needed, so a fixed dummy key
  (``"ollama"``) is sent, matching the existing BYOK factory's
  local-provider convention. Honest limit: a local model needs
  real hardware; for most users BYOK is the realistic path,
  local is for users with a GPU or patience for CPU.

Base URLs are validated by :func:`validate_base_url`: the scheme
must be http or https, a host must be present, and no userinfo
(``user:password@host``) is allowed, so a key can never be
smuggled into the stored URL.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

from puspa.accounts.ports import _connect, resolve_dsn
from puspa.migrations import apply_migrations

__all__ = [
    "API_FORMATS",
    "BYOK_KEY_PREFIX",
    "DEFAULT_LOCAL_BASE_URL",
    "DEFAULT_LOCAL_MODEL",
    "KNOWN_BYOK_BASE_URLS",
    "LOCAL_DUMMY_KEY",
    "LOCAL_PROVIDERS",
    "SHOWCASE_BYOK_MESSAGE",
    "SOURCES",
    "ModelSelection",
    "byok_strict_context",
    "complete_with_selection",
    "create_schema",
    "delete_byok_key",
    "get_selection",
    "has_byok_key",
    "llm_complete_for_user",
    "pool_quota_bars",
    "resolve_completion_kwargs",
    "save_byok_key",
    "save_custom_headers",
    "save_selection",
    "showcase_byok_blocked",
    "validate_base_url",
    "validate_provider_base_url",
    "vault_ready",
]

#: The three model sources the Settings picker offers.
SOURCES = ("hosted", "byok", "local")

#: Wire formats with a real adapter + mock E2E. Other formats are
#: deliberately not selectable until their adapter is proven.
API_FORMATS = ("openai_chat", "anthropic_messages", "gemini_native", "openai_responses")
#: Official formats per known provider. A custom base URL means a
#: custom gateway, which may speak any proven format.
KNOWN_PROVIDER_FORMATS = {
    "openai": ("openai_chat", "openai_responses"),
    "anthropic": ("anthropic_messages",),
    "gemini": ("gemini_native", "openai_chat"),
    "google": ("gemini_native",),
    "openrouter": ("openai_chat",),
    "deepseek": ("openai_chat",),
    "groq": ("openai_chat",),
    "together": ("openai_chat",),
    "mistral": ("openai_chat",),
    "xai": ("openai_chat",),
}
GEMINI_NATIVE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
AUTH_SCHEMES = ("bearer", "raw", "none")
_FORBIDDEN_AUTH_HEADERS = {
    "host",
    "content-length",
    "content-type",
    "cookie",
    "set-cookie",
    "connection",
    "transfer-encoding",
    "proxy-authorization",
}

#: Default base URL for a local model (Ollama's OpenAI-compatible endpoint).
DEFAULT_LOCAL_BASE_URL = "http://localhost:11434/v1"

#: Default model id asked of a local server when the user names none.
#: The user must have pulled it (``ollama pull llama3.1``); the
#: server, not Puspa, reports when it is missing.
DEFAULT_LOCAL_MODEL = "llama3.1"

#: Dummy key sent to a local server, which needs no real key.
LOCAL_DUMMY_KEY = "ollama"

#: Vault entry prefix for BYOK keys (same ``byok:<provider>``
#: convention as the BYOK factory in ``demo/byok_provider.py``).
BYOK_KEY_PREFIX = "byok:"

#: Known OpenAI-compatible base URLs for BYOK providers, so a
#: user who picks a provider does not have to type its endpoint.
#: A user-supplied base URL on the selection wins over this map.
KNOWN_BYOK_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "together": "https://api.together.xyz/v1",
    "mistral": "https://api.mistral.ai/v1",
    "xai": "https://api.x.ai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "anthropic": "https://api.anthropic.com/v1",
    "google": GEMINI_NATIVE_BASE_URL,
}

#: Provider yang menunjuk model di mesin sendiri (Ollama dsb).
#: Dilarang di konteks demo/hosted: server publik tidak boleh
#: disuruh menghubungi jaringan internalnya sendiri (SSRF).
LOCAL_PROVIDERS = frozenset(
    {"local", "ollama", "lmstudio", "lm-studio", "llamacpp", "llama.cpp", "vllm"}
)

#: Seam operator untuk tes/dev lokal melawan mock provider di
#: loopback. Default MATI; jangan pernah dipasang di deploy publik
#: karena mematikan guard SSRF base URL BYOK.
_ALLOW_LOCAL_BASE_URL_ENV = "PUSPA_BYOK_ALLOW_LOCAL_BASE_URL"

#: Keys a caller must never try to store through the selection
#: path. Any payload carrying one is refused outright, so a key
#: can only ever enter the vault through :func:`save_byok_key`.
_FORBIDDEN_SELECTION_KEYS = ("api_key", "apiKey", "key", "secret", "token", "password")


@dataclass(frozen=True)
class ModelSelection:
    """One user's stored model choice.

    ``source`` is one of ``SOURCES``. ``base_url`` is the local
    server (or BYOK provider override) endpoint; ``model`` is the
    model id to ask for; ``provider`` is the BYOK provider name
    (whose key lives in the vault under ``byok:<provider>``).
    ``has_byok_key`` reports whether that vault entry exists,
    without ever exposing the key.
    """

    source: str = "hosted"
    base_url: str | None = None
    model: str | None = None
    provider: str | None = None
    api_format: str = "openai_chat"
    auth_header: str | None = None
    auth_scheme: str | None = None
    #: Names only; values live in the vault (byok-headers:<provider>).
    custom_header_names: tuple = ()
    has_byok_key: bool = False

    def to_public_dict(self) -> dict:
        """The selection as the Settings screen sees it.

        Contains no key material by construction: the row holds
        no key, and ``has_byok_key`` is a boolean only.
        """
        return {
            "source": self.source,
            "base_url": self.base_url,
            "model": self.model,
            "provider": self.provider,
            "api_format": self.api_format,
            "auth_header": self.auth_header,
            "auth_scheme": self.auth_scheme,
            "custom_header_names": list(self.custom_header_names),
            "has_byok_key": self.has_byok_key,
        }


def validate_base_url(base_url: str) -> str:
    """Validate a model base URL and return it stripped.

    Only http(s) URLs with a host are accepted, and userinfo is
    refused so credentials cannot hide in the URL. Raises
    ``ValueError`` naming the problem for anything else.
    """
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("base URL must be a non-empty string")
    cleaned = base_url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"base URL {cleaned!r} must use http or https, not {parsed.scheme or '(no scheme)'!r}"
        )
    if not parsed.hostname:
        raise ValueError(f"base URL {cleaned!r} has no host")
    if parsed.username or parsed.password:
        raise ValueError("base URL must not contain credentials (userinfo)")
    hostname = (parsed.hostname or "").lower()
    if hostname in ("metadata.google.internal", "metadata"):
        raise ValueError("Base URL tidak boleh menunjuk alamat metadata cloud.")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None and not literal.is_global and not literal.is_loopback:
        # Semua mode, termasuk private non-strict: IP literal private/
        # link-local/metadata ditolak. Loopback eksplisit (Ollama lokal
        # di mesin sendiri) tetap boleh.
        raise ValueError(
            "Base URL tidak boleh menunjuk alamat IP private, "
            "link-local, atau metadata. Loopback lokal tetap boleh."
        )
    return cleaned


def _allow_local_base_url_env() -> bool:
    return os.environ.get(_ALLOW_LOCAL_BASE_URL_ENV, "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def byok_strict_context(user_id=None, dsn=None) -> bool:
    """True bila guard SSRF BYOK wajib ketat (showcase/hosted).

    Satu sumber kebenaran: capability DeploymentMode. Operator
    private self-host lokal tidak ketat: mesin dan jaringan
    lokalnya sendiri adalah pilihannya sendiri."""
    from puspa.pwa.deployment_mode import capabilities_for_user

    return capabilities_for_user(user_id, dsn=dsn).ssrf_strict


def vault_ready() -> bool:
    """True bila vault bisa dipakai (master key terpasang & valid).

    Hanya boolean yang keluar; nilai key tidak pernah dibaca ke
    respons/log. Dipakai status model-settings supaya UI jujur
    sebelum user mencoba menyimpan key."""
    try:
        from puspa.accounts.vault import _master_keys

        return bool(_master_keys())
    except Exception:
        return False


def _host_resolves_public(hostname: str) -> bool:
    """Semua alamat hasil resolusi DNS host harus IP publik global.

    Satu saja private/loopback/link-local/metadata = tolak. DNS
    gagal = tolak (fail-closed). Catatan jujur: ini cek saat
    validasi; rebinding DNS di antara cek dan connect (TOCTOU)
    masih mungkin secara teori dan tidak ditutup di sini."""
    try:
        infos = socket.getaddrinfo(hostname, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    addresses = {info[4][0] for info in infos if info and len(info) > 4 and info[4]}
    if not addresses:
        return False
    for raw in addresses:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            return False
        if not address.is_global:
            return False
    return True


def validate_provider_base_url(
    provider: str | None,
    base_url: str | None,
    *,
    allow_local: bool = False,
) -> str:
    """Guard SSRF untuk base URL BYOK di konteks demo/hosted.

    - Provider dikenal: wajib host resmi provider itu, https,
      port 443/standar. Base URL kosong = endpoint resmi.
    - Provider local/Ollama: hanya bila ``allow_local`` (operator
      self-host non-demo); di demo/hosted ditolak.
    - Provider custom/tidak dikenal: base URL wajib diisi, https
      saja, dan host harus resolve ke IP publik global (private,
      loopback, link-local, dan alamat metadata cloud ditolak).

    Mengembalikan base URL bersih. ``ValueError`` berbahasa
    Indonesia untuk semua penolakan; tidak ada detail internal.
    """
    name = (provider or "").strip().lower()
    raw = (base_url or "").strip()
    if _allow_local_base_url_env():
        # Seam tes/dev operator (mock provider loopback). Default
        # mati; deploy publik tidak memasangnya.
        if raw:
            return validate_base_url(raw)
        if name in KNOWN_BYOK_BASE_URLS:
            return KNOWN_BYOK_BASE_URLS[name]
        raise ValueError("Base URL wajib diisi untuk provider custom atau yang tidak dikenal.")
    if name in LOCAL_PROVIDERS:
        if not allow_local:
            raise ValueError(
                "Provider model lokal (mis. Ollama) tidak tersedia di mode "
                "demo/hosted. Pakai provider BYOK dengan endpoint https resmi."
            )
        return validate_base_url(raw or DEFAULT_LOCAL_BASE_URL)
    if name in KNOWN_BYOK_BASE_URLS:
        official = KNOWN_BYOK_BASE_URLS[name]
        if not raw:
            return official
        cleaned = validate_base_url(raw)
        parsed = urlparse(cleaned)
        official_host = urlparse(official).hostname
        if (
            parsed.scheme != "https"
            or (parsed.hostname or "").lower() != official_host
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                f"Base URL untuk provider {name} harus endpoint resmi "
                f"https://{official_host}. Endpoint lain ditolak demi keamanan."
            )
        return cleaned
    # Custom / tidak dikenal.
    if not raw:
        raise ValueError(
            "Base URL wajib diisi untuk provider custom atau yang tidak "
            "dikenal, dan harus berupa alamat https publik."
        )
    cleaned = validate_base_url(raw)
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.query or parsed.fragment:
        raise ValueError("Base URL provider custom harus https tanpa query/fragment.")
    if (
        not hostname
        or hostname == "localhost"
        or hostname.endswith((".localhost", ".local", ".internal", ".home", ".lan"))
    ):
        raise ValueError("Base URL provider custom tidak boleh menunjuk host lokal/internal.")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            raise ValueError(
                "Base URL provider custom tidak boleh menunjuk alamat IP "
                "private, loopback, atau internal."
            )
    elif not _host_resolves_public(hostname):
        raise ValueError(
            "Host base URL provider custom tidak resolve ke alamat IP "
            "publik, jadi ditolak demi keamanan."
        )
    return cleaned


def ssrf_strict_env(env=None) -> bool:
    """True di showcase/hosted: base URL user wajib https publik.

    Di instance privat, provider lokal (Ollama loopback) sah dan
    guard ini tidak berlaku. Satu definisi untuk model settings,
    capability routing, dan voice settings (P0 18 Dec 2026).
    """
    import os

    source = os.environ if env is None else env
    demo = str(source.get("PUSPA_DEMO_MODE", "")).strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    hosted = str(source.get("PUSPA_SERVE_MODE", "")).strip().lower() == "hosted"
    return demo or hosted


def assert_public_https_url(base_url: str) -> str:
    """Tolak base URL non-https / host lokal / IP non-global.

    Dipakai jalur capability routing + voice di mode strict, yang
    sebelumnya hanya cek scheme/host/userinfo sehingga route
    ``ollama`` bisa menunjuk metadata cloud (P0 18 Dec 2026).
    """
    cleaned = validate_base_url(base_url)
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.query or parsed.fragment:
        raise ValueError("Base URL harus https tanpa query/fragment di mode ini.")
    if (
        not hostname
        or hostname == "localhost"
        or hostname.endswith((".localhost", ".local", ".internal", ".home", ".lan"))
    ):
        raise ValueError("Base URL tidak boleh menunjuk host lokal/internal.")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            raise ValueError(
                "Base URL tidak boleh menunjuk alamat IP private, loopback, atau internal."
            )
    elif not _host_resolves_public(hostname):
        raise ValueError(
            "Host base URL tidak resolve ke alamat IP publik, jadi ditolak demi keamanan."
        )
    return cleaned


def create_schema(dsn=None) -> None:
    """Apply the ``model_settings`` table (migration 0016_model_settings).

    One row per user; the row holds the choice only, never a key.
    """
    apply_migrations(resolve_dsn(dsn), target="0048")


def _byok_vault_name(provider: str) -> str:
    return f"{BYOK_KEY_PREFIX}{provider.strip().lower()}"


def _check_no_key(payload: dict) -> None:
    """Refuse any payload that tries to carry key material."""
    for forbidden in _FORBIDDEN_SELECTION_KEYS:
        if forbidden in payload:
            raise ValueError(
                f"refusing to store {forbidden!r} outside the vault: "
                "a BYOK key is saved only through save_byok_key, "
                "never through the selection"
            )


def save_selection(user_id, selection: ModelSelection | dict, dsn=None) -> ModelSelection:
    """Persist a user's model selection (choice only, never a key).

    Accepts a :class:`ModelSelection` or a plain dict with the
    same fields (``source``, ``base_url``, ``model``,
    ``provider``). Validates the source and, for ``local`` and
    any explicit BYOK base URL, the base URL. A dict carrying
    any key field (``api_key``, ``key``, ...) is refused with
    ``ValueError`` — keys go to the vault only. Returns the
    stored selection (with ``has_byok_key`` filled in).
    """
    custom_headers = None
    if isinstance(selection, dict):
        _check_no_key(selection)
        if "custom_headers" in selection:
            custom_headers = selection.get("custom_headers") or {}
        resolved = ModelSelection(
            source=str(selection.get("source", "hosted")),
            base_url=selection.get("base_url"),
            model=selection.get("model"),
            provider=selection.get("provider"),
            api_format=str(selection.get("api_format") or "openai_chat"),
            auth_header=selection.get("auth_header"),
            auth_scheme=selection.get("auth_scheme"),
            custom_header_names=tuple(selection.get("custom_header_names") or ()),
        )
    elif isinstance(selection, ModelSelection):
        resolved = selection
    else:
        raise ValueError("selection must be a ModelSelection or a dict")
    resolved = _normalize(resolved, strict=byok_strict_context(user_id, dsn=dsn))
    if custom_headers is not None:
        names = save_custom_headers(
            user_id,
            resolved.provider or resolved.source,
            custom_headers,
            auth_header=resolved.auth_header,
            api_format=resolved.api_format,
            dsn=dsn,
        )
        resolved = ModelSelection(
            source=resolved.source,
            base_url=resolved.base_url,
            model=resolved.model,
            provider=resolved.provider,
            api_format=resolved.api_format,
            auth_header=resolved.auth_header,
            auth_scheme=resolved.auth_scheme,
            custom_header_names=tuple(names),
        )
    elif not resolved.custom_header_names and resolved.source in ("byok", "local"):
        # Saving other fields must not silently wipe stored header names
        # for the same provider.
        try:
            existing = get_selection(user_id, dsn=dsn)
        except Exception:
            existing = None
        if existing is not None and (existing.provider or existing.source) == (
            resolved.provider or resolved.source
        ):
            resolved = ModelSelection(
                source=resolved.source,
                base_url=resolved.base_url,
                model=resolved.model,
                provider=resolved.provider,
                api_format=resolved.api_format,
                auth_header=resolved.auth_header,
                auth_scheme=resolved.auth_scheme,
                custom_header_names=tuple(existing.custom_header_names),
            )
    create_schema(dsn)

    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO model_settings"
                " (user_id, source, base_url, model, provider, api_format, auth_header, auth_scheme,"
                " custom_header_names)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (user_id) DO UPDATE SET"
                " source = EXCLUDED.source, base_url = EXCLUDED.base_url,"
                " model = EXCLUDED.model, provider = EXCLUDED.provider,"
                " api_format = EXCLUDED.api_format, auth_header = EXCLUDED.auth_header,"
                " auth_scheme = EXCLUDED.auth_scheme,"
                " custom_header_names = EXCLUDED.custom_header_names, updated_at = now()",
                (
                    user_id,
                    resolved.source,
                    resolved.base_url,
                    resolved.model,
                    resolved.provider,
                    resolved.api_format,
                    resolved.auth_header,
                    resolved.auth_scheme,
                    __import__("json").dumps(list(resolved.custom_header_names)),
                ),
            )
        conn.commit()
    return get_selection(user_id, dsn=dsn)


def _normalize(selection: ModelSelection, *, strict: bool = False) -> ModelSelection:
    """Validate one selection and fill in the per-source defaults.

    ``strict`` = konteks demo/hosted: sumber local ditolak dan base
    URL BYOK melewati guard SSRF :func:`validate_provider_base_url`.
    Operator self-host lokal non-demo tetap bebas menunjuk endpoint
    LAN-nya sendiri."""

    source = selection.source.strip().lower() if isinstance(selection.source, str) else ""
    if source not in SOURCES:
        raise ValueError(f"unknown model source {selection.source!r} (known: {', '.join(SOURCES)})")
    base_url = selection.base_url.strip() if isinstance(selection.base_url, str) else None
    base_url = base_url or None
    model = selection.model.strip() if isinstance(selection.model, str) else None
    model = model or None
    provider = selection.provider.strip().lower() if isinstance(selection.provider, str) else None
    provider = provider or None
    api_format = (selection.api_format or "openai_chat").strip().lower()
    if api_format not in API_FORMATS:
        raise ValueError(
            "Format API itu belum tersedia. Pilih OpenAI Chat, Anthropic "
            "Messages, Gemini, atau OpenAI Responses."
        )
    auth_header = selection.auth_header.strip() if isinstance(selection.auth_header, str) else None
    auth_header = auth_header or None
    if auth_header is not None:
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}", auth_header):
            raise ValueError("Nama header kunci tidak valid.")
        if auth_header.lower() in _FORBIDDEN_AUTH_HEADERS:
            raise ValueError("Header itu tidak boleh dipakai untuk kunci.")
    auth_scheme = (
        selection.auth_scheme.strip().lower() if isinstance(selection.auth_scheme, str) else None
    )
    auth_scheme = auth_scheme or None
    if auth_scheme is not None and auth_scheme not in AUTH_SCHEMES:
        raise ValueError("Cara kirim kunci belum tersedia.")
    from puspa.router.complete import validate_custom_headers

    raw_names = selection.custom_header_names or ()
    if isinstance(raw_names, str):
        raw_names = (raw_names,)
    # Validate names with the router validator (dummy values).
    custom_header_names = tuple(
        validate_custom_headers(
            {str(n): "x" for n in raw_names},
            auth_header=auth_header,
            api_format=api_format,
        )
    )
    if source == "hosted":
        # Hosted means "the current default behaviour": no URL,
        # no model, no provider override is kept.
        return ModelSelection(source="hosted")
    if source == "local":
        if strict and not _allow_local_base_url_env():
            raise ValueError(
                "Model lokal tidak tersedia di mode demo/hosted. "
                "Pakai BYOK dengan key milikmu sendiri."
            )
        return ModelSelection(
            source="local",
            base_url=validate_base_url(base_url) if base_url else DEFAULT_LOCAL_BASE_URL,
            model=model or DEFAULT_LOCAL_MODEL,
            api_format=api_format,
            auth_header=auth_header,
            auth_scheme=auth_scheme,
            custom_header_names=custom_header_names,
        )
    # byok
    if provider is None:
        raise ValueError("Pilihan BYOK butuh nama provider (mis. 'openrouter').")
    if provider in LOCAL_PROVIDERS and strict and not _allow_local_base_url_env():
        raise ValueError("Provider model lokal (mis. Ollama) tidak tersedia di mode demo/hosted.")
    if base_url is not None:
        base_url = (
            validate_provider_base_url(provider, base_url, allow_local=False)
            if strict
            else validate_base_url(base_url)
        )
    elif provider in LOCAL_PROVIDERS:
        base_url = DEFAULT_LOCAL_BASE_URL
    elif provider not in KNOWN_BYOK_BASE_URLS:
        # Semua mode: provider custom tanpa base URL tidak boleh jatuh
        # ke endpoint bawaan mana pun (kunci bisa terkirim ke sana).
        raise ValueError("Base URL wajib diisi untuk provider custom atau yang tidak dikenal.")
    allowed_formats = KNOWN_PROVIDER_FORMATS.get(provider)
    if allowed_formats and api_format not in allowed_formats:
        official_host = urlparse(KNOWN_BYOK_BASE_URLS[provider]).hostname
        if base_url is None or (urlparse(base_url).hostname or "").lower() == official_host:
            raise ValueError(
                f"Provider {provider} tidak memakai format itu di endpoint "
                "resminya. Pilih format resminya, atau pakai provider custom "
                "dengan base URL gateway kamu."
            )
    return ModelSelection(
        source="byok",
        base_url=base_url,
        model=model,
        provider=provider,
        api_format=api_format,
        auth_header=auth_header,
        auth_scheme=auth_scheme,
        custom_header_names=custom_header_names,
    )


def get_selection(user_id, dsn=None) -> ModelSelection:
    """Load a user's stored selection; ``hosted`` when none is stored.

    Never raises for a missing row: a user who never opened the
    picker gets the current default behaviour.
    """
    create_schema(dsn)

    with _connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT source, base_url, model, provider, api_format, auth_header, auth_scheme,"
            " custom_header_names"
            " FROM model_settings WHERE user_id = %s",
            (user_id,),
        )
        row = cur.fetchone()
    if row is None:
        return ModelSelection(source="hosted")
    import json as _json

    try:
        names = tuple(_json.loads(row[7])) if row[7] else ()
    except (ValueError, TypeError):
        names = ()
    selection = ModelSelection(
        source=row[0],
        base_url=row[1],
        model=row[2],
        provider=row[3],
        api_format=row[4] or "openai_chat",
        auth_header=row[5],
        auth_scheme=row[6],
        custom_header_names=names,
    )
    if selection.source == "byok" and selection.provider:
        return ModelSelection(
            source=selection.source,
            base_url=selection.base_url,
            model=selection.model,
            provider=selection.provider,
            api_format=selection.api_format,
            auth_header=selection.auth_header,
            auth_scheme=selection.auth_scheme,
            custom_header_names=selection.custom_header_names,
            has_byok_key=has_byok_key(user_id, selection.provider, dsn=dsn),
        )
    return selection


SHOWCASE_BYOK_MESSAGE = (
    "Showcase demo ini simulasi bersama, jadi key asli tidak disimpan "
    "di sini. Jangan masukkan key apa pun di showcase publik; key "
    "asli hanya dipakai di instance privat milikmu sendiri."
)


def showcase_byok_blocked(user_id=None, dsn=None) -> bool:
    """True di showcase publik: tidak ada key yang boleh tersimpan
    di sana. Instance privat/hosted milik user sendiri boleh.
    Satu sumber kebenaran: capability DeploymentMode."""
    from puspa.pwa.deployment_mode import capabilities_for_user

    return not capabilities_for_user(user_id, dsn=dsn).can_store_byok_key


def save_byok_key(user_id, provider: str, key: str, dsn=None) -> None:
    """Store a BYOK key in the existing per-user vault, and only there.

    The vault entry is ``byok:<provider>`` (envelope-encrypted;
    only ciphertext reaches the database). An empty key is
    refused; the key value is never logged or returned. In the
    public showcase (demo mode / demo user) storing is refused
    outright: a shared simulation must never hold a real key.
    """
    from puspa.accounts.vault import put as vault_put

    if showcase_byok_blocked(user_id, dsn=dsn):
        raise ValueError(SHOWCASE_BYOK_MESSAGE)
    if not isinstance(provider, str) or not provider.strip():
        raise ValueError("Nama provider BYOK wajib diisi.")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("API key BYOK wajib diisi.")
    vault_put(user_id, _byok_vault_name(provider), key, dsn=dsn)


def has_byok_key(user_id, provider: str, dsn=None) -> bool:
    """Whether a BYOK key for ``provider`` exists in the vault."""
    from puspa.accounts.vault import get as vault_get

    try:
        vault_get(user_id, _byok_vault_name(provider), dsn=dsn)
    except (KeyError, Exception):
        return False
    return True


def delete_byok_key(user_id, provider: str, dsn=None) -> None:
    """Remove a BYOK key and its custom-header secrets. Idempotent."""
    from puspa.accounts.vault import delete as vault_delete

    vault_delete(user_id, _byok_vault_name(provider), dsn=dsn)
    vault_delete(user_id, _headers_vault_name(provider), dsn=dsn)


def _headers_vault_name(provider: str) -> str:
    return f"byok-headers:{provider.strip().lower()}"


def save_custom_headers(
    user_id, provider, headers, *, auth_header=None, api_format="openai_chat", dsn=None
) -> list:
    """Store custom non-auth header VALUES in the vault only; returns
    the names. Empty dict clears the entry. Showcase is refused."""
    import json as _json

    from puspa.accounts.vault import delete as vault_delete
    from puspa.accounts.vault import put as vault_put
    from puspa.router.complete import validate_custom_headers

    if showcase_byok_blocked(user_id, dsn=dsn):
        raise ValueError(SHOWCASE_BYOK_MESSAGE)
    clean = validate_custom_headers(headers or {}, auth_header=auth_header, api_format=api_format)
    if not clean:
        vault_delete(user_id, _headers_vault_name(provider), dsn=dsn)
        return []
    vault_put(user_id, _headers_vault_name(provider), _json.dumps(clean), dsn=dsn)
    return list(clean)


def _load_custom_headers(user_id, selection, dsn=None) -> dict:
    """Header values for a call, filtered to the stored names."""
    if not selection.custom_header_names:
        return {}
    import json as _json

    from puspa.accounts.vault import get as vault_get

    provider = selection.provider or selection.source
    try:
        raw = vault_get(user_id, _headers_vault_name(provider), dsn=dsn)
        stored = _json.loads(raw)
    except Exception as exc:
        raise KeyError(
            "Header tambahan belum tersimpan di vault. Simpan ulang di Pengaturan."
        ) from exc
    if not isinstance(stored, dict):
        raise KeyError("Header tambahan di vault tidak valid. Simpan ulang di Pengaturan.")
    return {n: stored[n] for n in selection.custom_header_names if n in stored}


def resolve_completion_kwargs(user_id, selection: ModelSelection | None = None, dsn=None) -> dict:
    """Resolve a stored selection to router completion arguments.

    Returns the keyword arguments to pass to
    :func:`puspa.router.complete.complete_messages` (or
    :func:`complete_detailed` / :func:`complete`):

    - ``hosted``: ``{}`` — the router behaves exactly as today.
    - ``byok``: ``base_url`` (the provider's known endpoint, or
      the user's override), ``api_key`` read from the vault at
      call time, ``model`` when the user named one. Raises
      ``KeyError`` when no vault key exists for the provider.
    - ``local``: ``base_url`` (the stored URL, Ollama default
      when unset), ``api_key`` = the dummy ``"ollama"`` key, and
      ``model`` (the stored model, ``llama3.1`` default), with
      ``provider`` = ``"ollama"`` so the result names the local
      provider instead of OpenRouter.

    The key is returned only as a call argument to the router —
    never logged, never written to a file, never put in the
    selection row.
    """
    if selection is None:
        selection = get_selection(user_id, dsn=dsn)
    if selection.source == "hosted":
        return {}
    strict = byok_strict_context(user_id, dsn=dsn)
    if selection.source == "local":
        if strict and not _allow_local_base_url_env():
            raise ValueError(
                "Model lokal tidak tersedia di mode demo/hosted. "
                "Pakai BYOK dengan key milikmu sendiri."
            )
        return {
            "base_url": selection.base_url or DEFAULT_LOCAL_BASE_URL,
            "api_key": LOCAL_DUMMY_KEY,
            "model": selection.model or DEFAULT_LOCAL_MODEL,
            "provider": "ollama",
            "api_format": selection.api_format,
            "auth_header": selection.auth_header,
            "auth_scheme": selection.auth_scheme,
            "custom_headers": _load_custom_headers(user_id, selection, dsn=dsn),
        }
    if selection.source == "byok":
        from puspa.accounts.vault import get as vault_get

        provider = selection.provider or "openrouter"
        try:
            key = vault_get(user_id, _byok_vault_name(provider), dsn=dsn)
        except KeyError as exc:
            raise KeyError(
                f"no BYOK key stored for provider {provider!r}: "
                "save one in Settings first (it lives in the vault only)"
            ) from exc
        kwargs: dict = {
            "api_key": key,
            "provider": provider,
            "api_format": selection.api_format,
            "auth_header": selection.auth_header,
            "auth_scheme": selection.auth_scheme,
            "custom_headers": _load_custom_headers(user_id, selection, dsn=dsn),
        }
        base_url = selection.base_url or KNOWN_BYOK_BASE_URLS.get(provider)
        if (
            selection.api_format == "gemini_native"
            and provider
            in (
                "gemini",
                "google",
            )
            and (not selection.base_url or selection.base_url.rstrip("/").endswith("/openai"))
        ):
            base_url = GEMINI_NATIVE_BASE_URL
        if strict:
            # Jalur chat BYOK melewati guard yang sama dengan
            # test-connection, termasuk seleksi lama yang tersimpan
            # sebelum guard ada. Provider tak dikenal tanpa base
            # URL = error jelas, bukan diam-diam ke endpoint lain.
            base_url = validate_provider_base_url(provider, base_url, allow_local=False)
        if base_url is not None:
            kwargs["base_url"] = base_url
        if selection.model:
            kwargs["model"] = selection.model
        return kwargs
    raise ValueError(f"unknown model source {selection.source!r}")


def pool_quota_bars(user_id, provider: str, dsn=None) -> dict:
    """Quota-bar data for the Settings screen, for one provider.

    Delegates to the router pool (``puspa.router.pool``): one dict
    per account the user holds for the provider (BYOK keys in the
    vault, OAuth login), each with used fraction and remaining
    tokens per 5h / weekly window, the reset countdown, and
    availability. Empty ``accounts`` when the user has no
    credential for the provider. No credential material is ever
    in the result: the bars show usage, never keys.
    """
    from puspa.router.router import pool_quota_bars as _router_bars

    return _router_bars(provider, user_id, dsn=dsn)


def complete_with_selection(
    prompt: str | None = None,
    *,
    user_id,
    role: str = "reader",
    selection: ModelSelection | None = None,
    dsn=None,
    messages: list[dict] | None = None,
    **kwargs,
):
    """Complete one prompt using the user's stored model selection.

    Thin wrapper over :func:`puspa.router.complete.complete_detailed`:
    the selection resolves to ``base_url`` / ``api_key`` /
    ``model`` / ``provider`` (see :func:`resolve_completion_kwargs`)
    and those are passed through, so the request really goes to
    the selected endpoint with the selected key. Explicit caller
    kwargs win over the resolved selection. Returns the router's
    ``CompletionResult``; same errors as ``complete_detailed``
    (``KeyError`` for a missing BYOK key, ``CompletionError``
    for any call failure).

    With ``messages`` (a full ``{"role", "content"}`` history, e.g.
    the PWA chat thread plus its system context) the call goes
    through ``complete_messages`` instead and ``prompt`` is ignored.
    """
    from puspa.router.complete import complete_detailed, complete_messages

    forbidden = {
        "api_key",
        "provider",
        "api_format",
        "auth_header",
        "auth_scheme",
        "custom_headers",
        "base_url",
    } & set(kwargs)
    if forbidden:
        raise ValueError(
            "Pengaturan model tidak boleh ditimpa pemanggil: " + ", ".join(sorted(forbidden))
        )
    resolved = resolve_completion_kwargs(user_id, selection, dsn=dsn)
    merged = {**resolved, **kwargs}
    if messages is not None:
        return complete_messages(messages, role=role, user_id=user_id, dsn=dsn, **merged)
    if not prompt:
        raise ValueError("complete_with_selection needs a prompt or messages")
    return complete_detailed(prompt, role=role, user_id=user_id, dsn=dsn, **merged)


def llm_complete_for_user(*, user_id, role: str = "reader", dsn=None, **kwargs):
    """Build the ``complete(prompt)`` callable for a user.

    The per-user form of ``default_llm_complete``: the returned
    callable resolves the user's stored selection on every call
    (so a Settings change takes effect without rebuilding it)
    and completes through the selected endpoint. Pass it as
    ``llm_complete`` to the retrieval seams, or resolve the
    string ``"default"`` per user through this function.
    """

    def _complete(prompt: str) -> str:
        return complete_with_selection(prompt, user_id=user_id, role=role, dsn=dsn, **kwargs).text

    return _complete
