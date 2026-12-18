"""Deteksi dan redaksi rahasia (API key, token, password).

Aturan engine: rahasia TIDAK PERNAH masuk memori, trace, config, atau tabel pesan.
Nama modul sengaja bukan `secrets` supaya tidak menimpa modul stdlib.
"""
from __future__ import annotations

import re
from typing import Any, List, Tuple

REDACTED = "[REDACTED]"

_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("sk_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")),
    ("groq_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}", re.I)),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "kv_assign",
        re.compile(
            r"(?i)\b(?:api[_\- ]?key|apikey|kunci api|secret|token|password|passwd|kata sandi|sandi)\b"
            r"[^\S\n]*(?:saya|ku|anda|is|adalah)?[^\S\n]*[:=][^\S\n]*['\"]?[^\s'\"]{8,}"
        ),
    ),
    (
        "kv_word",
        re.compile(
            r"(?i)\b(?:api[_\- ]?key|apikey|kunci api|password|kata sandi)\s+(?:saya|ku|aku|ini)?\s*"
            r"(?:adalah|is)\s+['\"]?[^\s'\"]{8,}"
        ),
    ),
]

_SENSITIVE_KEYS = {
    "api_key", "apikey", "authorization", "password", "passwd", "secret", "token",
    "access_token", "refresh_token", "private_key", "byok", "x-api-key",
}


def find_secrets(text: str) -> List[Tuple[str, int, int]]:
    hits: List[Tuple[str, int, int]] = []
    for name, pat in _PATTERNS:
        for m in pat.finditer(text or ""):
            hits.append((name, m.start(), m.end()))
    return hits


def contains_secret(text: str) -> bool:
    return bool(find_secrets(text))


def redact(text: str) -> str:
    if not text:
        return text
    spans = sorted((s, e) for _, s, e in find_secrets(text))
    if not spans:
        return text
    merged: List[List[int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    out, last = [], 0
    for s, e in merged:
        out.append(text[last:s])
        out.append(REDACTED)
        last = e
    out.append(text[last:])
    return "".join(out)


def redact_obj(obj: Any) -> Any:
    """Redaksi rekursif untuk dict/list/str; nilai pada key sensitif selalu diganti."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        clean = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in _SENSITIVE_KEYS:
                clean[k] = REDACTED
            else:
                clean[k] = redact_obj(v)
        return clean
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v) for v in obj]
    return obj
