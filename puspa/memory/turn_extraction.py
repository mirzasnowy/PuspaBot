"""Conservative turn extraction: what one turn produced, in plain words.

The turn committer records what a turn produced. Deciding that from
history is done conservatively on purpose: only the last user
message is read (older turns committed themselves when they ran),
only sentences with an explicit marker become items, and every item
is ``user_stated`` — the user said it in so many words. Nothing is
inferred into an active fact here; inference stays a proposal
through the working-memory promotion path. A greeting, a question,
or plain chat extracts nothing, and that is the correct result: the
turn still commits its outcome, it just invents no facts.

The marker rules reuse the noise gates from
``puspa.memory.extraction`` (filler, questions, memorable check).
"""

from __future__ import annotations

import re

from .extraction import _SENTENCE_SPLIT_RE, _is_question, is_memorable

__all__ = ["MAX_TURN_ITEMS", "extract_turn_items", "last_user_text"]


#: Most items one turn may extract (plus the outcome the committer adds).
MAX_TURN_ITEMS = 3

#: Sentence length bounds for an extracted item.
MIN_ITEM_CHARS = 8
MAX_ITEM_CHARS = 500

# Explicit markers per entry class, Indonesian and English. Order is
# priority: a sentence matching several classes takes the first.
_TURN_MARKERS = (
    (
        "correction",
        re.compile(
            r"\b(bukan\b.{1,80}?\btapi\b|yang benar\b|koreksi\b|correction\b|"
            r"actually,?\s+(?:it'?s|the)\b|not\b.{1,60}?\bbut\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "preference",
        re.compile(
            r"\b((?:saya|aku|gw|gue|i)\s+(?:lebih\s+)?"
            r"(?:suka|senang|gemar|benci|tidak suka|prefer|like|love|hate|"
            r"don'?t like|do not like)\b|favorit(?:nya)?\s+(?:saya|aku)\b|"
            r"my favorite\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "commitment",
        re.compile(
            r"\b(ingatkan saya\b|remind me\b|(?:saya|aku|i)\s+(?:akan|will|janji)\b|"
            r"janji\b|deadline\b|tenggat\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "decision",
        re.compile(
            r"\b(kita putuskan\b|diputuskan\b|keputusan(?:nya)?\s*:|"
            r"we decided\b|decision\s*:)",
            re.IGNORECASE,
        ),
    ),
    (
        "fact",
        re.compile(
            r"\b(nama saya\b|my name is\b|(?:saya|aku)\s+tinggal di\b|"
            r"i live in\b|pekerjaan saya\b|i work as\b|(?:saya|aku)\s+bekerja\b|"
            r"umur saya\b|i am \d+ years\b)",
            re.IGNORECASE,
        ),
    ),
)

# Stable fact keys for the self-statements whose key must not drift,
# so a later correction supersedes the same fact instead of piling up.
_STABLE_FACT_KEYS = (
    (re.compile(r"\b(nama saya|my name is)\b", re.IGNORECASE), "fact:name"),
    (re.compile(r"\b(tinggal di|i live in)\b", re.IGNORECASE), "fact:home"),
    (re.compile(r"\b(pekerjaan saya|i work as|bekerja)\b", re.IGNORECASE), "fact:work"),
    (re.compile(r"\b(umur saya|i am \d+ years)\b", re.IGNORECASE), "fact:age"),
)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _item_slug(text):
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")
    return "-".join(slug.split("-")[:6])[:60] or "item"


def _message_text(message):
    """(role, text) from a history entry of any shape the loop passes.

    Accepts ``InternalMessage`` objects (``role`` + text blocks),
    wire dicts (``{"role", "content"}``), and PWA chat dicts
    (``{"sender", "text"}``). Anything else reads as (None, "").
    """
    if message is None:
        return None, ""
    if isinstance(message, dict):
        role = message.get("role") or message.get("sender")
        content = message.get("content")
        if isinstance(content, str) and content:
            return role, content
        text = message.get("text")
        return role, text if isinstance(text, str) else ""
    role = getattr(message, "role", None)
    blocks = getattr(message, "blocks", None) or []
    parts = [
        str(block.get("text") or "")
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    return role, " ".join(part for part in parts if part).strip()


def last_user_text(history):
    """The last user message's text in ``history``, or ""."""
    for message in reversed(list(history or [])):
        role, text = _message_text(message)
        if role in ("user", "users") and text.strip():
            return text.strip()
    return ""


def extract_turn_items(history, *, max_items=MAX_TURN_ITEMS):
    """Conservative items from one turn's last user message.

    Returns turn-commit item dicts (``entry_class``, ``key``,
    ``text``, ``source="user_stated"``, ``origin="user"``), at most
    ``max_items``, one per sentence, duplicates folded. Only
    explicit markers extract (see ``_TURN_MARKERS``); questions,
    greetings and unmarked chat extract nothing. The trust gate in
    ``commit_turn`` still runs over every item, so a secret or an
    instruction-shaped sentence is refused there, never stored.
    """
    text = last_user_text(history)
    if not text:
        return []
    items = []
    seen = set()
    for chunk in _SENTENCE_SPLIT_RE.split(text):
        sentence = " ".join(chunk.split()).strip(" .")
        if not (MIN_ITEM_CHARS <= len(sentence) <= MAX_ITEM_CHARS):
            continue
        if _is_question(sentence) or not is_memorable(sentence):
            continue
        for entry_class, marker in _TURN_MARKERS:
            if not marker.search(sentence):
                continue
            key = f"{entry_class}:{_item_slug(sentence)}"
            if entry_class == "fact":
                for pattern, stable_key in _STABLE_FACT_KEYS:
                    if pattern.search(sentence):
                        key = stable_key
                        break
            if key in seen:
                break
            seen.add(key)
            items.append(
                {
                    "entry_class": entry_class,
                    "key": key,
                    "text": sentence,
                    "source": "user_stated",
                    "origin": "user",
                }
            )
            break
        if len(items) >= max_items:
            break
    return items
