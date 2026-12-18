"""Utilitas umum: waktu, id, JSON aman, tokenisasi ringan ID+EN, vektor, hash."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
import uuid
from array import array
from typing import Any, List, Sequence

log = logging.getLogger("puspa")


def now() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def jdumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def jloads(raw: Any, default: Any = None) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


STOP_ID = {
    "yang", "dan", "di", "ke", "dari", "ini", "itu", "untuk", "pada", "dengan", "atau", "adalah",
    "saya", "aku", "kamu", "anda", "kita", "kami", "dia", "mereka", "nya", "akan", "sudah", "belum",
    "ada", "tidak", "bukan", "juga", "saja", "lagi", "mau", "bisa", "tolong", "dong", "ya", "sih",
    "apa", "siapa", "kapan", "mana", "bagaimana", "berapa", "kenapa", "mengapa", "dalam", "oleh",
    "agar", "supaya", "jadi", "karena", "sebuah", "para", "pun", "lah", "kah", "se", "sebagai",
    "tentang", "seperti", "bahwa", "kalau", "jika", "ke", "yg", "gak", "ga", "nggak", "udah",
}
STOP_EN = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "was", "were",
    "be", "been", "i", "you", "he", "she", "it", "we", "they", "my", "your", "this", "that", "these",
    "those", "do", "does", "did", "have", "has", "had", "will", "would", "can", "could", "should",
    "what", "who", "when", "where", "why", "how", "please", "at", "by", "from", "as", "about", "me",
    "not", "no", "yes", "if", "so", "but", "than", "then", "there", "here", "am",
}
STOPWORDS = STOP_ID | STOP_EN

_WORD = re.compile(r"[0-9A-Za-z_\u00C0-\u024F]+")


def plain_tokens(text: str) -> List[str]:
    return [t.lower() for t in _WORD.findall(text or "")]


def light_stem(tok: str) -> str:
    for suf in ("nya", "lah", "kah", "pun"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[: -len(suf)]
    return tok


def tokenize(text: str) -> List[str]:
    out: List[str] = []
    for t in plain_tokens(text):
        if t in STOPWORDS:
            continue
        t = light_stem(t)
        if len(t) >= 2 or t.isdigit():
            out.append(t)
    return out


def normalize_text(text: str) -> str:
    return " ".join(plain_tokens(text))


def content_hash(text: str) -> str:
    return hashlib.sha1(normalize_text(text).encode("utf-8")).hexdigest()


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


def l2_normalize(vec: List[float]) -> List[float]:
    n = math.sqrt(sum(v * v for v in vec))
    if n == 0:
        return vec
    return [v / n for v in vec]


def pack_vec(vec: Sequence[float]) -> bytes:
    return array("f", vec).tobytes()


def unpack_vec(blob: bytes) -> List[float]:
    arr = array("f")
    arr.frombytes(blob)
    return list(arr)


def clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: max(0, n - 1)] + "…"
