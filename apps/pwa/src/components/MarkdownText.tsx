import type { ReactNode } from "react";

/**
 * Small, safe Markdown renderer for chat bubbles.
 *
 * It deliberately builds React nodes instead of injecting HTML, so model
 * output such as `<img onerror=...>` stays inert text. Only http(s),
 * mailto, in-app absolute paths, and fragments become links.
 */

const INLINE_PATTERN =
  /(`[^`\n]+`)|(\[[^\]\n]+\]\([^)\s]+(?:\s+"[^"]*")?\))|(\*\*[^*\n]+?\*\*)|(__[^_\n]+?__)|(~~[^~\n]+?~~)|(\*[^*\n]+?\*)|(_[^_\n]+?_)|(https?:\/\/[^\s<>()]+)/;

function safeHref(raw: string): string | null {
  const href = raw.trim().replace(/^<|>$/g, "");
  if (/^(https?:\/\/|mailto:|\/|#)/i.test(href)) return href;
  return null;
}

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  // Fresh regex per call: renderInline recurses for bold/link labels,
  // and a shared global regex would have its lastIndex clobbered.
  const inlineRe = new RegExp(INLINE_PATTERN.source, "g");

  while ((match = inlineRe.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    const key = `${keyPrefix}-${match.index}`;

    if (match[1]) {
      nodes.push(<code key={key}>{token.slice(1, -1)}</code>);
    } else if (match[2]) {
      const link = /^\[([^\]]+)\]\(([^)\s]+)(?:\s+"[^"]*")?\)$/.exec(token);
      const href = link ? safeHref(link[2]) : null;
      if (link && href) {
        nodes.push(
          <a key={key} href={href} target="_blank" rel="noopener noreferrer">
            {renderInline(link[1], key)}
          </a>,
        );
      } else {
        // Unsafe/unknown scheme: show the label, never a live link.
        nodes.push(link ? link[1] : token);
      }
    } else if (match[3] || match[4]) {
      nodes.push(<strong key={key}>{renderInline(token.slice(2, -2), key)}</strong>);
    } else if (match[5]) {
      nodes.push(<s key={key}>{renderInline(token.slice(2, -2), key)}</s>);
    } else if (match[6] || match[7]) {
      nodes.push(<em key={key}>{renderInline(token.slice(1, -1), key)}</em>);
    } else if (match[8]) {
      const href = token.replace(/[.,;:!?]+$/, "");
      const trailing = token.slice(href.length);
      nodes.push(
        <a key={key} href={href} target="_blank" rel="noopener noreferrer">
          {href}
        </a>,
      );
      if (trailing) nodes.push(trailing);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

const FENCE_RE = /^```([\w-]+)?\s*$/;
const HEADING_RE = /^(#{1,6})\s+(.+)$/;
const UL_RE = /^(\s*)[-*+]\s+(.+)$/;
const OL_RE = /^(\s*)\d+[.)]\s+(.+)$/;
const QUOTE_RE = /^>\s?(.*)$/;
const HR_RE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;

function isBlockStart(line: string): boolean {
  return (
    FENCE_RE.test(line) ||
    HEADING_RE.test(line) ||
    UL_RE.test(line) ||
    OL_RE.test(line) ||
    QUOTE_RE.test(line) ||
    HR_RE.test(line) ||
    line.includes("|")
  );
}

/** Split one markdown table row, honoring escaped pipes. */
function tableCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\||\|$/g, "");
  return trimmed.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
}

function tableAlignments(line: string): ("left" | "center" | "right")[] | null {
  if (!line.includes("-")) return null;
  const cells = tableCells(line);
  if (cells.length < 1 || !cells.every((c) => /^:?-{1,}:?$/.test(c))) return null;
  return cells.map((c) =>
    c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : "left",
  );
}

/** Mermaid flowchart lines -> simple flow boxes, no raw code shown. */
function mermaidSteps(code: string[]): string[] | null {
  const label = (raw: string) =>
    raw
      .trim()
      .replace(/^[A-Za-z0-9_]+\s*[\[({>]+/, "")
      .replace(/[\])}]+$/, "")
      .replace(/^"|"$/g, "")
      .trim();
  for (const line of code) {
    const clean = line.trim().replace(/;$/, "");
    if (!/(-->|->|=>)/.test(clean)) continue;
    const parts = clean.split(/\s*(?:-->|->|=>)\s*(?:\|[^|]*\|\s*)?/).map(label).filter(Boolean);
    if (parts.length >= 2 && parts.every((p) => p.length <= 80)) return parts.slice(0, 20);
  }
  // Node definitions only: A[Label] lines in order.
  const nodes = code
    .map((l) => /^\s*[A-Za-z0-9_]+\s*[[({](.+?)[\])}]\s*;?$/.exec(l)?.[1]?.trim())
    .filter((v): v is string => Boolean(v));
  return nodes.length >= 2 ? nodes.slice(0, 20) : null;
}

export function MarkdownText({ text }: { text: string }) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    const fence = FENCE_RE.exec(line);
    if (fence) {
      const code: string[] = [];
      i += 1;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1; // closing fence, if present
      const steps = fence[1]?.toLowerCase() === "mermaid" ? mermaidSteps(code) : null;
      if (steps) {
        blocks.push(
          <div key={`b${blocks.length}`} className="md-diagram" data-testid="md-diagram" role="img" aria-label={steps.join(" lalu ")}>
            {steps.map((step, stepIndex) => (
              <span key={stepIndex} className="md-diagram-step">
                {stepIndex > 0 ? <span className="md-diagram-arrow" aria-hidden="true">↓</span> : null}
                <span className="md-diagram-box">{renderInline(step, `d${i}-${stepIndex}`)}</span>
              </span>
            ))}
          </div>,
        );
      } else {
        blocks.push(
          <pre key={`b${blocks.length}`} data-language={fence[1] || undefined}>
            <code>{code.join("\n")}</code>
          </pre>,
        );
      }
      continue;
    }

    const heading = HEADING_RE.exec(line);
    if (heading) {
      const level = Math.min(heading[1].length + 2, 6); // chat headings stay modest
      const Tag = `h${level}` as "h3" | "h4" | "h5" | "h6";
      blocks.push(<Tag key={`b${blocks.length}`}>{renderInline(heading[2], `h${i}`)}</Tag>);
      i += 1;
      continue;
    }

    if (HR_RE.test(line)) {
      blocks.push(<hr key={`b${blocks.length}`} />);
      i += 1;
      continue;
    }

    if (QUOTE_RE.test(line)) {
      const quote: string[] = [];
      while (i < lines.length && QUOTE_RE.test(lines[i])) {
        quote.push(QUOTE_RE.exec(lines[i])![1]);
        i += 1;
      }
      blocks.push(
        <blockquote key={`b${blocks.length}`}>
          {quote.map((q, qIndex) => (
            <p key={qIndex}>{renderInline(q, `q${i}-${qIndex}`)}</p>
          ))}
        </blockquote>,
      );
      continue;
    }

    if (UL_RE.test(line) || OL_RE.test(line)) {
      const ordered = OL_RE.test(line) && !UL_RE.test(line);
      const items: { indent: number; text: string }[] = [];
      while (i < lines.length) {
        const ul = UL_RE.exec(lines[i]);
        const ol = OL_RE.exec(lines[i]);
        const item = ordered ? ol : ul;
        if (!item) break;
        items.push({ indent: item[1].length, text: item[2] });
        i += 1;
      }
      const ListTag = ordered ? "ol" : "ul";
      blocks.push(
        <ListTag key={`b${blocks.length}`}>
          {items.map((item, itemIndex) => {
            const checkbox = /^\[([ xX])\]\s+(.*)$/.exec(item.text);
            return (
              <li
                key={itemIndex}
                style={item.indent ? { marginLeft: Math.min(item.indent, 8) * 8 } : undefined}
              >
                {checkbox ? (
                  <>
                    <span aria-hidden="true">{checkbox[1].toLowerCase() === "x" ? "☑ " : "☐ "}</span>
                    {renderInline(checkbox[2], `li${i}-${itemIndex}`)}
                  </>
                ) : (
                  renderInline(item.text, `li${i}-${itemIndex}`)
                )}
              </li>
            );
          })}
        </ListTag>,
      );
      continue;
    }

    // Markdown table: header row + separator row + body rows.
    if (line.includes("|") && i + 1 < lines.length) {
      const aligns = tableAlignments(lines[i + 1]);
      const header = tableCells(line);
      if (aligns && header.length >= 2 && aligns.length === header.length) {
        const rows: string[][] = [];
        i += 2;
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          const cells = tableCells(lines[i]);
          if (cells.length === header.length) rows.push(cells);
          i += 1;
        }
        blocks.push(
          <div key={`b${blocks.length}`} className="md-table-wrap">
            <table className="md-table">
              <thead>
                <tr>
                  {header.map((cell, cellIndex) => (
                    <th key={cellIndex} style={{ textAlign: aligns[cellIndex] }}>
                      {renderInline(cell, `th${i}-${cellIndex}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {row.map((cell, cellIndex) => (
                      <td key={cellIndex} style={{ textAlign: aligns[cellIndex] }}>
                        {renderInline(cell, `td${i}-${rowIndex}-${cellIndex}`)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>,
        );
        continue;
      }
    }

    const paragraph: string[] = [line];
    i += 1;
    while (i < lines.length && lines[i].trim() && !isBlockStart(lines[i])) {
      paragraph.push(lines[i]);
      i += 1;
    }
    blocks.push(
      <p key={`b${blocks.length}`}>
        {paragraph.map((part, partIndex) => (
          <span key={partIndex}>
            {partIndex > 0 ? <br /> : null}
            {renderInline(part, `p${i}-${partIndex}`)}
          </span>
        ))}
      </p>,
    );
  }

  return <div className="markdown">{blocks}</div>;
}
