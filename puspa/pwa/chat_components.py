"""Sambungkan balasan model ke komponen chat yang benar.

Model membalas teks. Tugas modul ini: mengenali bentuk yang memang
punya komponen di UI lalu mengubahnya jadi payload komponen, supaya
user tidak menerima teks mentah untuk hal yang bisa ditampilkan rapi:

- tabel markdown        -> widget comparison (tabel bisa diurutkan)
- alur "A -> B -> C"    -> widget diagram (node bisa diketuk)
- "Label: angka" + minta grafik -> card chart (batang SVG)

Tidak ada data karangan: komponen hanya dibuat dari teks yang benar
benar ada di pesan user / balasan model.
"""
from __future__ import annotations

import re

from .chat_cards import chart_card
from .chat_widgets import comparison_widget, diagram_widget

_TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]+\|?\s*$")
_ARROW = re.compile(r"\s*(?:->|→|=>)\s*")
_PAIR = re.compile(r"^[-*]?\s*\*{0,2}([^:=*\n]{1,40}?)\*{0,2}\s*[:=]\s*\*{0,2}(?:Rp)?\s*([\d][\d.,]*)\s*(?:ribu|rb|jt|juta|%)?\*{0,2}\s*$", re.I)
_CHART_WORDS = ("grafik", "chart", "diagram batang", "bar chart", "visualkan", "visualisasi", "tampilkan data")
_DIAGRAM_WORDS = ("diagram", "alur", "flow", "flowchart", "prosesnya")


def _num(raw: str):
    cleaned = raw.strip().replace("Rp", "").strip()
    cleaned = cleaned.replace(".", "").replace(",", ".") if re.search(r"\d\.\d{3}", cleaned) else cleaned.replace(",", "")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return int(value) if value == int(value) else value


def _table_widget(text: str):
    lines = [ln.strip() for ln in text.splitlines() if "|" in ln]
    if len(lines) < 3:
        return None
    def cells(line):
        return [c.strip().strip("*`") for c in line.strip().strip("|").split("|")]
    header = cells(lines[0])
    if not _TABLE_SEP.match(lines[1]) or len(header) < 2:
        return None
    rows_raw = [cells(ln) for ln in lines[2:] if len(cells(ln)) == len(header)]
    if not rows_raw:
        return None
    columns = []
    for idx, label in enumerate(header):
        numeric = all(_num(r[idx]) is not None for r in rows_raw)
        columns.append({"id": f"c{idx}", "label": label or f"Kolom {idx}", "numeric": numeric})
    rows = []
    for i, r in enumerate(rows_raw[:20]):
        values = {}
        for idx, col in enumerate(columns):
            values[col["id"]] = _num(r[idx]) if col["numeric"] else r[idx]
        rows.append({"id": f"r{i}", "label": r[0] or f"Baris {i+1}", "values": values})
    try:
        return comparison_widget(title=header[0] or "Tabel", columns=columns, rows=rows)
    except ValueError:
        return None


def _diagram_widget(text: str):
    # Mermaid: A[Masuk] --> B[Dibaca] --> C[Balas]
    for line in text.splitlines():
        if "-->" in line:
            parts = []
            for raw in re.split(r"\s*-->\s*(?:\|[^|]*\|\s*)?", line):
                m = re.search(r"[\[({](.+?)[\])}]", raw)
                label = (m.group(1) if m else raw).strip().strip("*`# \"")
                if label and len(label) <= 60:
                    parts.append(label)
            if len(parts) >= 2:
                nodes = [{"id": f"n{i}", "label": x, "detail": x} for i, x in enumerate(parts[:20])]
                edges = [{"from": f"n{i}", "to": f"n{i+1}"} for i in range(len(nodes) - 1)]
                try:
                    return diagram_widget(title="Alur", nodes=nodes, edges=edges)
                except ValueError:
                    return None
    for line in text.splitlines():
        if line.count("->") + line.count("→") + line.count("=>") < 1:
            continue
        parts = [p.strip().strip("*`# ") for p in _ARROW.split(line) if p.strip()]
        # Buang awalan perintah: "buat diagram: A -> B"
        if parts and ":" in parts[0]:
            parts[0] = parts[0].split(":")[-1].strip()
        parts = [p for p in parts if 0 < len(p) <= 60]
        if len(parts) < 2:
            continue
        nodes = [{"id": f"n{i}", "label": p, "detail": p} for i, p in enumerate(parts[:20])]
        edges = [{"from": f"n{i}", "to": f"n{i+1}"} for i in range(len(nodes) - 1)]
        try:
            return diagram_widget(title="Alur", nodes=nodes, edges=edges)
        except ValueError:
            return None
    return None


def _chart_card(text: str):
    points = []
    for line in text.splitlines():
        m = _PAIR.match(line.strip().strip("*"))
        if m and _num(m.group(2)) is not None and _num(m.group(2)) >= 0:
            points.append({"label": m.group(1).strip(), "value": _num(m.group(2))})
    if len(points) < 2:
        return None
    try:
        return chart_card(title="Grafik", metric="turns", points=points[:20])
    except ValueError:
        return None


def components_for(user_text: str, reply_text: str) -> dict:
    """Return {"widget": ...} / {"card": ...} / {} untuk satu balasan."""
    user_low = (user_text or "").lower()
    widget = _table_widget(reply_text or "")
    if widget:
        return {"widget": widget}
    if any(w in user_low for w in _DIAGRAM_WORDS) or "->" in (reply_text or "") or "-->" in (reply_text or ""):
        widget = _diagram_widget(reply_text or "") or _diagram_widget(user_text or "")
        if widget:
            return {"widget": widget}
    if any(w in user_low for w in _CHART_WORDS):
        card = _chart_card(reply_text or "") or _chart_card(user_text or "")
        if card:
            return {"card": card}
    return {}
