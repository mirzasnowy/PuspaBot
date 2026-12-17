"""Web page identity + target routing for the web bridge.

Split out of ``puspa.computer.web`` (size ratchet): the page value
object and the web-vs-desktop target test, shared by the bridge and
its backends without a circular import.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WebPage:
    """A page the bridge has open: its URL and title."""

    url: str
    title: str = ""

    def to_dict(self) -> dict:
        return {"url": self.url, "title": self.title}


def is_web_target(target: str) -> bool:
    """True when ``target`` names a web page: an http(s) URL, or
    an explicit ``web:`` prefix (``web:https://...``)."""
    text = target.strip()
    return text.startswith(("http://", "https://", "web:http://", "web:https://"))


def _strip_web_prefix(target: str) -> str:
    text = target.strip()
    if text.startswith("web:"):
        return text[len("web:") :]
    return text
