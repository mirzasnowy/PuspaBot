"""Generate downloadable txt/md/csv files from a chat request.

Exact-content requests ("buatkan file txt berisi halo") never need a
model: the bytes are exactly what the user typed. Topic requests
("buatkan file md tentang kucing") carry no content here; the chat
turn asks the user's real model and stores its reply as the file.
Nothing is invented when no model is available.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["FileRequest", "parse_file_request", "clean_model_file_content"]

_EXT_MIME = {
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
}
_VERB = r"(?:buat(?:kan)?|bikin(?:kan)?|generate|create|make|tulis(?:kan)?|hasilkan)"
_FILE_WORD = r"(?:file|berkas|dokumen|document)"
_EXT = r"(txt|md|markdown|csv)"
_REQUEST_RE = re.compile(
    rf"\b{_VERB}\b[^.\n]{{0,80}}?\b{_FILE_WORD}\b[^.\n]{{0,40}}?\b{_EXT}\b",
    re.IGNORECASE,
)
_FILENAME_RE = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9._-]{0,60}\.(?:txt|md|csv))\b", re.IGNORECASE)
_CONTENT_RE = re.compile(
    r"(?:berisi|isinya|dengan isi|isi(?:nya)?\s*:|content\s*:|containing)\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_TOPIC_RE = re.compile(
    r"(?:tentang|mengenai|about|on the topic of)\s+(.+)$", re.IGNORECASE | re.DOTALL
)
_QUOTED_RE = re.compile(r"[\"“]([^\"”]{1,20000})[\"”]", re.DOTALL)


@dataclass(frozen=True)
class FileRequest:
    extension: str
    filename: str
    mime_type: str
    content: str | None
    topic: str | None


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48].strip("-")
    return slug or "puspa-file"


def parse_file_request(text: str) -> FileRequest | None:
    """Return the file request in ``text``, or None for normal chat."""
    raw = (text or "").strip()
    if not raw:
        return None
    match = _REQUEST_RE.search(raw)
    filename_match = _FILENAME_RE.search(raw)
    # "buatkan laporan.txt ..." without the word file also counts.
    if not match and not (
        filename_match and re.search(rf"\b{_VERB}\b", raw, re.IGNORECASE)
    ):
        return None
    if filename_match:
        filename = filename_match.group(1)
        extension = filename.rsplit(".", 1)[1].lower()
    else:
        extension = match.group(1).lower()  # type: ignore[union-attr]
        if extension == "markdown":
            extension = "md"
        filename = ""
    content = None
    content_match = _CONTENT_RE.search(raw)
    if content_match:
        content = content_match.group(1).strip().strip("\"“”")
    else:
        quoted = _QUOTED_RE.search(raw)
        # A quoted block after the file words is exact content, unless
        # it is just the filename itself.
        if quoted and quoted.group(1).strip() != filename:
            content = quoted.group(1).strip()
    topic = None
    if not content:
        topic_match = _TOPIC_RE.search(raw)
        if topic_match:
            topic = topic_match.group(1).strip().rstrip(".")
    if not filename:
        filename = f"{_slug(topic or 'puspa-file')}.{extension}"
    if content is not None:
        if not content.endswith("\n"):
            content += "\n"
        if len(content) > 200_000:
            content = content[:200_000]
    return FileRequest(
        extension=extension,
        filename=filename,
        mime_type=_EXT_MIME[extension],
        content=content,
        topic=topic,
    )


def clean_model_file_content(text: str, request: FileRequest) -> str:
    """Model reply -> file bytes text: unwrap a lone code fence."""
    content = (text or "").strip()
    fence = re.fullmatch(r"```(?:txt|text|md|markdown|csv)?\s*\n(.*?)\n?```", content, re.DOTALL)
    if fence:
        content = fence.group(1).strip()
    if request.extension == "md" and request.topic and not content.startswith("#"):
        content = f"# {request.topic.strip().rstrip('.')}\n\n{content}"
    return content + "\n" if content and not content.endswith("\n") else content
