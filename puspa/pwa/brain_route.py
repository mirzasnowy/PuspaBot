"""Otak Puspa: klasifikasi input sebelum menjawab.

Pendek = jawab langsung satu kali.
Panjang = rencana, kerjakan (tool bila perlu), cek ulang, selesai.
Sensitif = kartu izin dulu, tidak dijalankan diam-diam.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from puspa.brain.config import EngineConfig
from puspa.brain.util import tokenize

_CFG = EngineConfig()
_BUDGET_FOR = {'short':'trivial','tool':'simple','long':'moderate','sensitive':'simple','deep':'complex'}

_LONG_MARKERS = (
    "rencana", "langkah", "analisis", "analyse", "analyze", "riset",
    "research", "bandingkan", "compare", "workflow", "jadwalkan",
    "schedule", "setiap hari", "setiap minggu", "every day", "every week",
    "lalu", "kemudian", "setelah itu", "then ", "after that",
    "buatkan file", "buat file", "create a file", "generate file",
    "diagram", "grafik", "chart", "tabel", "table",
    "ringkas dan", "summarize and", "cek dan", "check and",
)
_SENSITIVE = (
    (r"\b(kirim|send)\b.*\b(email|surel|pesan|message)\b", "send"),
    (r"\b(bayar|pay)\b.*\b(tagihan|pln|pdam|pulsa|bill|invoice)\b", "pay"),
    (r"\b(baca|buka|read|open)\b.*\b(file|berkas)\b", "read_file"),
    (r"\b(hapus|delete)\b", "delete"),
)
_DEEP_MARKERS = (
    "deep", "mendalam", "sedalam", "pikir dalam", "think deeply",
    "analisis mendalam", "deep analysis", "riset mendalam", "deep research",
    "strategi", "strategy", "keputusan besar", "big decision",
    "pro dan kontra", "pros and cons", "tradeoff", "trade-off",
    "kenapa bisa", "akar masalah", "root cause", "first principles",
    "semua sisi", "all angles", "paling kuat", "strongest",
)
_TOOL_MARKERS = (
    "harga", "price", "tagihan", "pln", "pdam", "pulsa",
    "ingat", "remember", "memori", "memory", "option", "pilihan",
)


@dataclass(frozen=True)
class BrainRoute:
    kind: str        # short | long | sensitive | tool
    depth: str       # short | long
    reason: str
    steps_id: tuple[str, ...]
    steps_en: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "depth": self.depth,
            "reason": self.reason,
            "steps": list(self.steps_id),
            "steps_en": list(self.steps_en),
            "budget": dict(zip(("max_steps","max_seconds","max_tokens","max_revisions"),
                               _CFG.budgets[_BUDGET_FOR.get(self.kind, "simple")])),
            "tokens": tokenize(self.reason)[:8],
        }


def classify_input(text: str, intent_id: str | None = None,
                   has_attachments: bool = False) -> BrainRoute:
    t = " ".join((text or "").strip().lower().split())
    if intent_id in ("price_compare", "bill_check"):
        return BrainRoute("tool", "long", f"intent:{intent_id}",
                          ("Membaca pesan", "Mengecek data asli", "Mengecek hasil", "Selesai"),
                          ("Reading your message", "Checking real data", "Checking the result", "Done"))
    # Ringkas/jelaskan tentang topik sensitif bukan aksi sensitif.
    if not t.startswith(("ringkas", "summarize", "jelaskan", "explain")):
        for pattern, name in _SENSITIVE:
            if re.search(pattern, t):
                return BrainRoute("sensitive", "long", f"sensitive:{name}",
                                  ("Membaca pesan", "Menyiapkan kartu izin", "Menunggu izinmu"),
                                  ("Reading your message", "Preparing a permission card", "Waiting for your permission"))
    deep_hit = next((m for m in _DEEP_MARKERS if m in t), None)
    if deep_hit or len(t) > 900:
        return BrainRoute("deep", "deep", f"deep:{deep_hit or 'long-input'}",
                          ("Membaca pesan", "Memecah masalah", "Melihat semua sisi",
                           "Mengerjakan", "Mengkritik jawaban sendiri",
                           "Memperbaiki", "Mengecek hasil", "Selesai"),
                          ("Reading your message", "Breaking the problem down",
                           "Looking at all sides", "Working on it",
                           "Critiquing my own answer", "Improving it",
                           "Checking the result", "Done"))
    multi = t.count("?") >= 2 or len(re.findall(r"\b(dan|and|lalu|kemudian|then)\b", t)) >= 2
    long_hit = next((m for m in _LONG_MARKERS if m in t), None)
    if long_hit or multi or len(t) > 280 or has_attachments:
        reason = f"marker:{long_hit}" if long_hit else "multi-step" if multi else "long-input"
        return BrainRoute("long", "long", reason,
                          ("Membaca pesan", "Membuat rencana", "Mengerjakan", "Mengecek hasil", "Selesai"),
                          ("Reading your message", "Making a plan", "Working on it", "Checking the result", "Done"))
    if any(m in t for m in _TOOL_MARKERS):
        return BrainRoute("tool", "short", "tool-marker",
                          ("Membaca pesan", "Mengecek data", "Selesai"),
                          ("Reading your message", "Checking data", "Done"))
    return BrainRoute("short", "short", "direct",
                      ("Membaca pesan", "Menjawab langsung", "Selesai"),
                      ("Reading your message", "Answering directly", "Done"))


# Status polos yang dikirim ke chat saat proses berjalan.
STATUS_LABELS = {
    "diterima": ("Membaca pesan…", "Reading your message…"),
    "mikir_pendek": ("Menjawab langsung…", "Answering directly…"),
    "mikir_panjang": ("Membuat rencana…", "Making a plan…"),
    "mikir_deep": ("Mikir mendalam…", "Thinking deeply…"),
    "kritik": ("Mengkritik jawaban sendiri…", "Critiquing my own answer…"),
    "mengerjakan": ("Mengerjakan…", "Working on it…"),
    "memanggil_model": ("Mengerjakan…", "Working on it…"),
    "memeriksa": ("Mengecek data asli…", "Checking real data…"),
    "cek_ulang": ("Mengecek hasil…", "Checking the result…"),
    "menunggu_izin": ("Menunggu izinmu", "Waiting for your permission"),
    "selesai": ("Selesai", "Done"),
    "gagal": ("Gagal. Coba lagi.", "Failed. Try again."),
}
