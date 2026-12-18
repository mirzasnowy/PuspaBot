"""In-memory web backend for tests and demos.

Split out of ``puspa.computer.web`` (size ratchet); re-exported
there as ``FakeWebBackend`` so existing imports keep working.
"""

from __future__ import annotations

from .screenshot import Screenshot
from .vision import VisualElement, VisualFallbackError
from .web_page import WebPage


class FakeWebBackend:
    """In-memory web page.

    ``pages`` maps a URL to a page spec: ``{"title": ...,
    "elements": [{"label": ..., "x": ..., "y": ..., "width": ...,
    "height": ..., "after_click": {...}}],
    "fields": [{"selector": ..., "label": ..., "value": ...}]}``.
    An element spec may carry ``after_click``: ``{"label": ...}``
    renames the element and ``{"removes": True}`` deletes it (a
    dialog that closes). A field spec names one form field by its
    CSS ``selector`` (matched exactly, or by its ``label`` when
    the caller passes the label instead). Clicking outside every
    element returns False.
    """

    name = "fake"

    def __init__(self, pages: dict | None = None) -> None:
        # Deep-copied: clicks mutate the page (after_click), so
        # two backends built from one spec must not share state.
        import copy

        self._pages: dict = copy.deepcopy(pages) if pages is not None else {}
        self._current: str | None = None
        self.opened: list[str] = []
        self.clicks: list[tuple[int, int]] = []
        self.closed = False

    def is_available(self) -> bool:
        return True

    def open(self, url: str) -> WebPage:
        self._current = url
        self.opened.append(url)
        spec = self._pages.get(url, {})
        return WebPage(url=url, title=str(spec.get("title", "")))

    def _elements(self) -> list[dict]:
        if self._current is None:
            return []
        return list(self._pages.get(self._current, {}).get("elements", []))

    def _fields(self) -> list[dict]:
        if self._current is None:
            return []
        return list(self._pages.get(self._current, {}).get("fields", []))

    def read_text(self) -> str:
        """The fake page's visible text: its element labels."""
        return " ".join(str(element.get("label", "")) for element in self._elements())

    def fill(self, selector: str, value: str) -> str:
        """Set the named field's value and return it. The field
        is matched by its ``selector`` first, then by its
        ``label`` (so a caller may pass either)."""
        if self._current is None:
            raise VisualFallbackError("no page is open: call open(url) first")
        want = selector.strip()
        for field in self._fields():
            if want in (str(field.get("selector", "")), str(field.get("label", ""))):
                field["value"] = value
                return value
        raise VisualFallbackError(f"no form field {selector!r} on the open page")

    def find_text(self, query: str) -> VisualElement | None:
        want = query.strip().lower()
        if not want or self._current is None:
            return None
        for element in self._elements():
            label = str(element.get("label", ""))
            if want in label.lower():
                return VisualElement(
                    label=label,
                    x=int(element.get("x", 0)),
                    y=int(element.get("y", 0)),
                    width=int(element.get("width", 0)),
                    height=int(element.get("height", 0)),
                    source="dom",
                )
        return None

    def click_at(self, x: int, y: int) -> bool:
        self.clicks.append((x, y))
        if self._current is None:
            return False
        for element in self._elements():
            left, top = int(element.get("x", 0)), int(element.get("y", 0))
            right, bottom = left + int(element.get("width", 0)), top + int(element.get("height", 0))
            if left <= x < right and top <= y < bottom:
                after = element.get("after_click") or {}
                if "label" in after:
                    element["label"] = after["label"]
                if after.get("removes"):
                    self._pages[self._current]["elements"].remove(element)
                return True
        return False

    def screenshot(self) -> Screenshot:
        return Screenshot(png=b"", width=800, height=600, source=self.name)

    def close(self) -> None:
        self.closed = True
