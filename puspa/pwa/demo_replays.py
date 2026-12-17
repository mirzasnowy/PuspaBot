"""Labelled demo replays: price, bills, and audit simulations.

Split out of ``puspa.pwa.demo_backend`` (size ratchet); re-exported
there so ``demo_backend.price_replay`` etc. keep working. Every
payload carries ``simulated=True``: these are labelled simulations,
never live prices or bills.
"""

from __future__ import annotations

DEMO_LABEL = "Mode Demo — data simulasi"


#: Fakta memori contoh untuk user demo (seed Gemini). Berlabel simulasi
#: di payload; dipakai sebagai konteks dasar chat dan ditampilkan UI.
DEMO_MEMORY_FACTS = [
    {"category": "Preferensi", "text": "Selalu utamakan official store saat belanja online."},
    {
        "category": "Fakta",
        "text": "Batas belanja otomatis Rp0 — semua pembayaran butuh persetujuan.",
    },
    {
        "category": "Kebiasaan",
        "text": "Peringatkan bila tagihan naik lebih dari 20% dari bulan lalu.",
    },
    {"category": "Konteks", "text": "Domisili Tangerang."},
]


# ------------------------------------------------------------ demo replay

_PRICE_KEYWORDS = ("sony", "wf-1000xm5", "xm5", "bandingkan harga", "cek harga", "harga tws", "tws")
_BILL_KEYWORDS = ("pln", "pdam", "tagihan", "pulsa")
_AUDIT_KEYWORDS = ("audit", "keamanan", "ledger", "hash", "tamper")


def detect_intent(text: str) -> str | None:
    lowered = (text or "").lower()
    if any(word in lowered for word in _AUDIT_KEYWORDS):
        return "audit"
    if any(word in lowered for word in _BILL_KEYWORDS):
        return "bills"
    if any(word in lowered for word in _PRICE_KEYWORDS):
        return "price"
    return None


def _rp(amount: int) -> str:
    return "Rp" + f"{amount:,}".replace(",", ".")


def price_replay() -> dict:
    offers = [
        {
            "marketplace": "Tokopedia",
            "seller": "Sony Official Store",
            "official_store": True,
            "price_rp": 3_699_000,
            "shipping_rp": 0,
            "total_rp": 3_699_000,
            "verdict": "Perlu pemeriksaan",
            "simulated": True,
        },
        {
            "marketplace": "Shopee",
            "seller": "Sony Official Store",
            "official_store": True,
            "price_rp": 3_549_000,
            "shipping_rp": 0,
            "voucher_rp": -32_000,
            "total_rp": 3_517_000,
            "verdict": "Perlu pemeriksaan",
            "simulated": True,
        },
        {
            "marketplace": "Blibli",
            "seller": "Blibli Official",
            "official_store": True,
            "price_rp": 3_899_000,
            "shipping_rp": 0,
            "total_rp": 3_899_000,
            "verdict": "Di atas anggaran — dikeluarkan",
            "over_budget": True,
            "simulated": True,
        },
    ]
    content = {
        "action": "siapkan_pembelian",
        "product": "Sony WF-1000XM5",
        "marketplace": "Shopee",
        "seller": "Sony Official Store",
        "total_rp": 3_517_000,
        "simulated": True,
        "label": DEMO_LABEL,
    }
    reply = (
        f"[{DEMO_LABEL}] Perbandingan Sony WF-1000XM5 dari official store "
        f"(sesuai preferensimu):\n"
        f"• Tokopedia: {_rp(3_699_000)} (total {_rp(3_699_000)})\n"
        f"• Shopee: {_rp(3_549_000)}, voucher -{_rp(32_000)}, total {_rp(3_517_000)} — termurah\n"
        f"• Blibli: {_rp(3_899_000)} — di atas anggaran, dikeluarkan\n\n"
        'Ini data simulasi, bukan harga live, jadi verdict-nya "Perlu '
        'pemeriksaan", bukan "terverifikasi". Saya siapkan kartu persetujuan '
        f"untuk pembelian di Shopee senilai {_rp(3_517_000)}; tidak ada yang "
        "dibeli sebelum kamu menyetujui, dan persetujuan pun hanya simulasi "
        "(batas belanja otomatis Rp0)."
    )
    return {
        "intent": "price",
        "reply": reply,
        "data": {"product": "Sony WF-1000XM5", "offers": offers, "memory_facts": DEMO_MEMORY_FACTS},
        "approval": {
            "kind": "price_purchase",
            "target": "Shopee — Sony Official Store (Sony WF-1000XM5)",
            "amount_rp": 3_517_000,
            "content": content,
        },
    }


def bills_replay() -> dict:
    bills = [
        {
            "kind": "PLN",
            "amount_rp": 487_500,
            "due": "20 Des",
            "status": "belum dibayar",
            "simulated": True,
        },
        {
            "kind": "PDAM",
            "amount_rp": 112_000,
            "due": "20 Des",
            "status": "belum dibayar",
            "change_percent": 34,
            "flagged": True,
            "flag_reason": "Naik 34% dari bulan lalu, melewati ambang peringatan 20%.",
            "simulated": True,
        },
        {
            "kind": "Pulsa",
            "amount_rp": 50_000,
            "status": "dalam aturan",
            "simulated": True,
        },
    ]
    content = {
        "action": "siapkan_pembayaran_tagihan",
        "bills": [
            {"kind": "PLN", "amount_rp": 487_500, "due": "20 Des"},
            {"kind": "PDAM", "amount_rp": 112_000, "due": "20 Des", "flagged": True},
        ],
        "total_rp": 599_500,
        "simulated": True,
        "label": DEMO_LABEL,
    }
    reply = (
        f"[{DEMO_LABEL}] Tagihan contoh bulan ini:\n"
        f"• PLN {_rp(487_500)}, jatuh tempo 20 Des\n"
        f"• PDAM {_rp(112_000)}, jatuh tempo 20 Des — ⚠ naik 34% dari bulan "
        "lalu, melewati ambang peringatan 20% yang kamu atur. Perlu dicek "
        "sebelum dibayar (kemungkinan bocor atau pemakaian naik).\n"
        f"• Pulsa {_rp(50_000)} — dalam aturan.\n\n"
        "Ini data simulasi, bukan tagihan live. Saya siapkan kartu persetujuan "
        f"pembayaran PLN+PDAM total {_rp(599_500)}; batas belanja otomatis Rp0 "
        "berarti tidak ada pembayaran nyata yang berjalan dari persetujuan ini."
    )
    return {
        "intent": "bills",
        "reply": reply,
        "data": {"bills": bills, "memory_facts": DEMO_MEMORY_FACTS},
        "approval": {
            "kind": "bill_payment",
            "target": "PLN + PDAM (simulasi)",
            "amount_rp": 599_500,
            "content": content,
        },
    }


def audit_replay(verify: dict) -> dict:
    valid = bool(verify.get("valid"))
    entries = verify.get("entries", 0)
    reply = (
        f"[{DEMO_LABEL}] Setiap aksi Puspa (chat, kartu persetujuan, keputusan, "
        "biaya model) dicatat di audit ledger berantai hash: mengubah satu "
        "catatan lama akan memutus rantainya dan terdeteksi.\n\n"
        f"Verifikasi rantai auditmu sekarang: {'UTUH ✓' if valid else 'PUTUS ✗'} "
        f"({entries} entri tercatat untuk sesi ini). "
        "Kamu bisa menjalankan uji manipulasi (tamper test) dari panel "
        "Keamanan: sistem mengubah 1 byte pada SALINAN data, bukan data asli, "
        "lalu menunjukkan entri mana yang rantainya putus."
    )
    return {
        "intent": "audit",
        "reply": reply,
        "data": {"audit_verify": verify, "memory_facts": DEMO_MEMORY_FACTS},
        "approval": None,
    }
