"""Server-side safe Markdown rendering (no raw HTML passthrough).

Chat/LLM output is untrusted: a model (or a pasted prompt) can emit
``<script>``, ``javascript:`` links, or event-handler attributes.
This renderer therefore escapes *everything* first and only then
re-introduces a small, fixed set of tags it generates itself:

- headings ``#``..``######``, paragraphs, ``**bold**``, ``*italic*``,
  ``~~strike~~``, inline ``code``, fenced code blocks, blockquotes,
  unordered/ordered lists, horizontal rules, pipe tables;
- links only for ``https://``, ``http://`` and ``mailto:`` targets,
  always with ``rel="noopener noreferrer nofollow"``;
- images only for ``https://`` sources, ``loading="lazy"`` and
  ``referrerpolicy="no-referrer"``.

Anything else (``javascript:``, ``data:``, protocol-relative
``//host``, raw HTML, attribute injection through a link title)
renders as plain escaped text. No third-party dependency, so the
allowlist above is the whole surface.
"""

from __future__ import annotations

import html
import re

__all__ = ["MAX_MARKDOWN_CHARS", "render_markdown_safe"]

MAX_MARKDOWN_CHARS = 200_000

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_UL_RE = re.compile(r"^[-*+]\s+(.*)$")
_OL_RE = re.compile(r"^\d{1,9}[.)]\s+(.*)$")
_HR_RE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")
_FENCE_RE = re.compile(r"^```([A-Za-z0-9_-]{0,20})\s*$")
_TABLE_SEP_RE = re.compile(r"^\|?[\s:|-]+\|?$")
# Inline patterns run on already-escaped text. A link target may not
# contain whitespace, quotes, or parentheses, so it cannot break out
# of the href attribute we generate.
_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_IMAGE_RE = re.compile(r"!\[([^\]\n]*)\]\((https://[^\s()\"'<>]+)\)")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(((?:https?://|mailto:)[^\s()\"'<>]+)\)")
_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_STRIKE_RE = re.compile(r"~~([^~\n]+)~~")
_ITALIC_RE = re.compile(r"(?<![*\w])\*([^*\n]+)\*(?!\w)")
_PLACEHOLDER_RE = re.compile("\x00(\\d+)\x00")


def _inline(escaped: str) -> str:
    """Inline formatting on text that is already HTML-escaped."""
    stash: list[str] = []

    def keep(rendered: str) -> str:
        stash.append(rendered)
        return f"\x00{len(stash) - 1}\x00"

    # Code spans first: their content gets no further formatting.
    text = _CODE_SPAN_RE.sub(lambda m: keep(f"<code>{m.group(1)}</code>"), escaped)
    text = _IMAGE_RE.sub(
        lambda m: keep(
            f'<img src="{m.group(2)}" alt="{m.group(1)}" '
            'loading="lazy" referrerpolicy="no-referrer">'
        ),
        text,
    )
    text = _LINK_RE.sub(
        lambda m: keep(
            f'<a href="{m.group(2)}" rel="noopener noreferrer nofollow">{m.group(1)}</a>'
        ),
        text,
    )
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    text = _STRIKE_RE.sub(r"<del>\1</del>", text)
    text = _ITALIC_RE.sub(r"<em>\1</em>", text)
    return _PLACEHOLDER_RE.sub(lambda m: stash[int(m.group(1))], text)


def _render_line(text: str) -> str:
    return _inline(html.escape(text, quote=True))


def _split_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def render_markdown_safe(text: str, *, max_chars: int = MAX_MARKDOWN_CHARS) -> str:
    """Render untrusted Markdown to safe HTML (see module docstring)."""
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if len(text) > max_chars:
        raise ValueError(f"markdown exceeds {max_chars} characters")
    # NUL is our placeholder sentinel; it must never come from input.
    lines = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").split("\n")

    out: list[str] = []
    list_tag: str | None = None
    paragraph: list[str] = []

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = None

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{'<br>'.join(_render_line(part) for part in paragraph)}</p>")
            paragraph.clear()

    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        stripped = line.strip()
        index += 1

        fence = _FENCE_RE.match(stripped)
        if fence:
            flush_paragraph()
            close_list()
            code: list[str] = []
            while index < len(lines) and not _FENCE_RE.match(lines[index].strip()):
                code.append(lines[index])
                index += 1
            index += 1  # closing fence (or past EOF: unclosed block still renders)
            lang = fence.group(1)
            cls = f' class="language-{lang}"' if lang else ""
            body = html.escape("\n".join(code), quote=True)
            out.append(f"<pre><code{cls}>{body}</code></pre>")
            continue

        if not stripped:
            flush_paragraph()
            close_list()
            continue

        # Pipe table: header row + separator row + body rows.
        if (
            "|" in stripped
            and index < len(lines)
            and _TABLE_SEP_RE.match(lines[index].strip())
            and "-" in lines[index]
        ):
            flush_paragraph()
            close_list()
            header = _split_table_row(stripped)
            index += 1  # separator
            rows: list[list[str]] = []
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                rows.append(_split_table_row(lines[index]))
                index += 1
            head = "".join(f"<th>{_render_line(cell)}</th>" for cell in header)
            body_rows = []
            for row in rows:
                cells = (row + [""] * len(header))[: len(header)]
                body_rows.append(
                    "<tr>" + "".join(f"<td>{_render_line(cell)}</td>" for cell in cells) + "</tr>"
                )
            out.append(
                f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"
            )
            continue

        heading = _HEADING_RE.match(stripped)
        if heading:
            flush_paragraph()
            close_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_render_line(heading.group(2))}</h{level}>")
            continue

        if _HR_RE.match(stripped):
            flush_paragraph()
            close_list()
            out.append("<hr>")
            continue

        if stripped.startswith(">"):
            flush_paragraph()
            close_list()
            out.append(f"<blockquote>{_render_line(stripped.lstrip('>').strip())}</blockquote>")
            continue

        item = _UL_RE.match(stripped)
        tag = "ul"
        if item is None:
            item = _OL_RE.match(stripped)
            tag = "ol"
        if item is not None:
            flush_paragraph()
            if list_tag != tag:
                close_list()
                out.append(f"<{tag}>")
                list_tag = tag
            out.append(f"<li>{_render_line(item.group(1))}</li>")
            continue

        close_list()
        paragraph.append(stripped)

    flush_paragraph()
    close_list()
    return "\n".join(out)
