"""SSRF guard for user-supplied model base URLs.

Split out of ``puspa.pwa.model_settings`` (size ratchet);
re-exported there so existing imports keep working. Known
providers must use their official https host, local providers are
refused in demo/hosted contexts, and custom hosts must resolve to
public IPs only.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

#: Default base URL for a local model (Ollama's OpenAI-compatible endpoint).
DEFAULT_LOCAL_BASE_URL = "http://localhost:11434/v1"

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
    "google": "https://generativelanguage.googleapis.com/v1beta",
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
    if parsed.query or parsed.fragment:
        raise ValueError("base URL must not contain a query or fragment")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("base URL tidak valid") from exc
    from puspa.router.complete import reject_non_global_literal_host

    reject_non_global_literal_host(parsed.hostname)
    hostname = (parsed.hostname or "").lower()
    if hostname in ("metadata.google.internal", "metadata"):
        raise ValueError("Base URL tidak boleh menunjuk alamat metadata cloud.")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None and not literal.is_global and not literal.is_loopback:
        # Semua mode, termasuk private non-strict: IP literal private/
        # link-local/metadata ditolak. Loopback eksplisit tetap boleh.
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
        from puspa.router.complete import _embedded_ipv4

        embedded = _embedded_ipv4(address)
        if embedded is not None and not embedded.is_global:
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
    hostname = (parsed.hostname or "").lower().rstrip(".")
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
    hostname = (parsed.hostname or "").lower().rstrip(".")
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
