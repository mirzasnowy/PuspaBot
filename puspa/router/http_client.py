"""HTTP client construction for router completions.

Split out of ``puspa.router.complete`` (size ratchet); re-exported
there. The egress proxy is read explicitly from the environment and
``trust_env=False`` is set, so httpx never parses the sandbox
``NO_PROXY`` (whose bracketed-IPv6 entries break its parser), and
TLS verifies against the system trust store.
"""

from __future__ import annotations

import os
import ssl

import httpx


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
