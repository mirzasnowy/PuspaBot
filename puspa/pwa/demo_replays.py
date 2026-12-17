"""Labelled demo replays: price, bills, and audit simulations.

Split out of ``puspa.pwa.demo_backend`` (size ratchet); re-exported
there so ``demo_backend.price_replay`` etc. keep working. Every
payload carries ``simulated=True``: these are labelled simulations,
never live prices or bills.

Every user-facing string is written in the caller's locale
(``"en"`` English, anything else Indonesian): the reply, card
statuses, due dates, approval summary/target, and memory facts all
follow the language the user picked, so an English showcase never
shows Indonesian server strings.
"""

from __future__ import annotations

DEMO_LABEL = "Mode Demo — data simulasi"
DEMO_LABEL_EN = "Demo mode — example data"


def _en(locale: str | None) -> bool:
    return isinstance(locale, str) and locale.strip().lower() == "en"


def demo_label(locale: str | None = None) -> str:
    """The simulation label in ``locale``."""
    return DEMO_LABEL_EN if _en(locale) else DEMO_LABEL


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

DEMO_MEMORY_FACTS_EN = [
    {"category": "Preference", "text": "Always prefer official stores when shopping online."},
    {
        "category": "Fact",
        "text": "Automatic spending limit Rp0 — every payment needs your permission.",
    },
    {
        "category": "Habit",
        "text": "Warn me if a bill rises more than 20% from last month.",
    },
    {"category": "Context", "text": "Lives in Tangerang."},
]


def demo_memory_facts(locale: str | None = None) -> list[dict]:
    """Example memory facts in ``locale`` (a fresh list each call)."""
    source = DEMO_MEMORY_FACTS_EN if _en(locale) else DEMO_MEMORY_FACTS
    return [dict(fact) for fact in source]


#: Plain approval summaries per machine action, per locale. The
#: machine ``action`` code itself never reaches the screen.
_APPROVAL_SUMMARIES = {
    "siapkan_pembelian": {
        "id": "Aksi: siapkan pembelian",
        "en": "Action: prepare the purchase",
    },
    "siapkan_pembayaran_tagihan": {
        "id": "Aksi: siapkan pembayaran tagihan",
        "en": "Action: prepare the bill payment",
    },
}


def approval_summary(action: object, locale: str | None = None) -> str | None:
    """Plain summary for a demo approval action, or None if unknown."""
    entry = _APPROVAL_SUMMARIES.get(str(action or ""))
    if entry is None:
        return None
    return entry["en" if _en(locale) else "id"]


def localize_approval_card(card: dict, locale: str | None = None) -> dict:
    """A copy of an approval card with its visible strings in ``locale``.

    Cards are stored once (target/summary in the language they were
    created in); reading one back after a language switch must still
    answer in the current language, so the known demo strings are
    re-rendered here instead of trusting the stored text.
    """
    out = dict(card)
    en = _en(locale)
    content = out.get("content")
    action = content.get("action") if isinstance(content, dict) else None
    summary = approval_summary(action, locale)
    if summary is not None:
        out["summary"] = summary
    target = out.get("target")
    if isinstance(target, str):
        if en:
            target = target.replace("(simulasi)", "(example)")
        else:
            target = target.replace("(example)", "(simulasi)")
        out["target"] = target
    if out.get("demo", True) and out.get("simulated", True):
        out["label"] = demo_label(locale)
    elif not out.get("demo", True):
        out["label"] = (
            "Your own Puspa — needs your permission"
            if en
            else "Instance privat — butuh persetujuanmu"
        )
    execution = out.get("execution")
    if isinstance(execution, dict) and isinstance(execution.get("note"), str):
        note = execution["note"]
        if note.startswith("Disetujui. Ini simulasi"):
            note = (
                "Approved. This is an example: no real payment ran and no money moved."
                if en
                else note
            )
        elif note.startswith("Ditolak."):
            note = "Rejected. Nothing was run." if en else note
        elif note.startswith("Disetujui dan tercatat."):
            note = (
                "Approved and recorded. Nothing was run automatically and no money moved."
                if en
                else note
            )
        out["execution"] = {**execution, "note": note}
    return out


# ------------------------------------------------------------ demo replay

_PRICE_KEYWORDS = (
    "sony",
    "wf-1000xm5",
    "xm5",
    "bandingkan harga",
    "cek harga",
    "harga tws",
    "tws",
    "compare price",
    "earbuds",
)
_BILL_KEYWORDS = ("pln", "pdam", "tagihan", "pulsa", "bill")
_AUDIT_KEYWORDS = (
    "audit",
    "keamanan",
    "ledger",
    "hash",
    "tamper",
    "history safe",
    "keeps you safe",
    "menjaga kamu",
)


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


def price_replay(locale: str | None = None) -> dict:
    en = _en(locale)
    label = demo_label(locale)
    check = "Needs checking" if en else "Perlu pemeriksaan"
    over = "Over budget — left out" if en else "Di atas anggaran — dikeluarkan"
    offers = [
        {
            "marketplace": "Tokopedia",
            "seller": "Sony Official Store",
            "official_store": True,
            "price_rp": 3_699_000,
            "shipping_rp": 0,
            "total_rp": 3_699_000,
            "verdict": check,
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
            "verdict": check,
            "simulated": True,
        },
        {
            "marketplace": "Blibli",
            "seller": "Blibli Official",
            "official_store": True,
            "price_rp": 3_899_000,
            "shipping_rp": 0,
            "total_rp": 3_899_000,
            "verdict": over,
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
        "label": label,
    }
    if en:
        reply = (
            f"[{label}] Sony WF-1000XM5 prices from official stores "
            f"(your preference):\n"
            f"• Tokopedia: {_rp(3_699_000)} (total {_rp(3_699_000)})\n"
            f"• Shopee: {_rp(3_549_000)}, voucher -{_rp(32_000)}, total {_rp(3_517_000)} — cheapest\n"
            f"• Blibli: {_rp(3_899_000)} — over budget, left out\n\n"
            "This is example data, not live prices, so each one still "
            "needs checking. I prepared a permission card for the Shopee "
            f"purchase of {_rp(3_517_000)}; nothing is bought before you "
            "approve, and approving is only an example too (automatic "
            "spending limit Rp0)."
        )
    else:
        reply = (
            f"[{label}] Perbandingan Sony WF-1000XM5 dari official store "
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
        "locale": "en" if en else "id",
        "reply": reply,
        "data": {
            "product": "Sony WF-1000XM5",
            "offers": offers,
            "memory_facts": demo_memory_facts(locale),
        },
        "approval": {
            "kind": "price_purchase",
            "target": "Shopee — Sony Official Store (Sony WF-1000XM5)",
            "amount_rp": 3_517_000,
            "summary": approval_summary("siapkan_pembelian", locale),
            "content": content,
        },
    }


def bills_replay(locale: str | None = None) -> dict:
    en = _en(locale)
    label = demo_label(locale)
    due = "Dec 20" if en else "20 Des"
    unpaid = "not paid yet" if en else "belum dibayar"
    within = "within your rules" if en else "dalam aturan"
    flag_reason = (
        "Up 34% from last month, past your 20% warning line."
        if en
        else "Naik 34% dari bulan lalu, melewati ambang peringatan 20%."
    )
    bills = [
        {
            "kind": "PLN",
            "amount_rp": 487_500,
            "due": due,
            "status": unpaid,
            "simulated": True,
        },
        {
            "kind": "PDAM",
            "amount_rp": 112_000,
            "due": due,
            "status": unpaid,
            "change_percent": 34,
            "flagged": True,
            "flag_reason": flag_reason,
            "simulated": True,
        },
        {
            "kind": "Pulsa",
            "amount_rp": 50_000,
            "status": within,
            "simulated": True,
        },
    ]
    content = {
        "action": "siapkan_pembayaran_tagihan",
        "bills": [
            {"kind": "PLN", "amount_rp": 487_500, "due": due},
            {"kind": "PDAM", "amount_rp": 112_000, "due": due, "flagged": True},
        ],
        "total_rp": 599_500,
        "simulated": True,
        "label": label,
    }
    if en:
        reply = (
            f"[{label}] Example bills this month:\n"
            f"• PLN {_rp(487_500)}, due Dec 20\n"
            f"• PDAM {_rp(112_000)}, due Dec 20 — ⚠ up 34% from last "
            "month, past the 20% warning line you set. Check it before "
            "paying (a leak, or higher use).\n"
            f"• Pulsa {_rp(50_000)} — within your rules.\n\n"
            "This is example data, not live bills. I prepared a "
            f"permission card to pay PLN+PDAM, total {_rp(599_500)}; the "
            "Rp0 automatic spending limit means no real payment runs "
            "from this approval."
        )
    else:
        reply = (
            f"[{label}] Tagihan contoh bulan ini:\n"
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
        "locale": "en" if en else "id",
        "reply": reply,
        "data": {"bills": bills, "memory_facts": demo_memory_facts(locale)},
        "approval": {
            "kind": "bill_payment",
            "target": "PLN + PDAM (example)" if en else "PLN + PDAM (simulasi)",
            "amount_rp": 599_500,
            "summary": approval_summary("siapkan_pembayaran_tagihan", locale),
            "content": content,
        },
    }


def audit_replay(verify: dict, locale: str | None = None) -> dict:
    en = _en(locale)
    label = demo_label(locale)
    valid = bool(verify.get("valid"))
    entries = verify.get("entries", 0)
    if en:
        reply = (
            f"[{label}] Everything Puspa does is written into your "
            "history, and old entries cannot be changed in secret.\n\n"
            + (
                f"Your history is safe. Nothing has changed. ({entries} entries so far.) "
                if valid
                else "Your history has changed. Open the details to check. "
            )
            + "You can also run the change test in Settings: it changes "
            "a copy, never your real history, and shows the change is caught."
        )
    else:
        reply = (
            f"[{label}] Semua yang Puspa lakukan dicatat di riwayatmu, "
            "dan catatan lama tidak bisa diubah diam-diam.\n\n"
            + (
                f"Riwayat aman. Tidak ada yang berubah. ({entries} entri sejauh ini.) "
                if valid
                else "Riwayat berubah. Buka detail untuk memeriksa. "
            )
            + "Kamu juga bisa menjalankan tes ubah riwayat di Pengaturan: "
            "tes itu mengubah salinan, bukan riwayat aslimu, dan "
            "menunjukkan perubahannya ketahuan."
        )
    return {
        "intent": "audit",
        "locale": "en" if en else "id",
        "reply": reply,
        "data": {"audit_verify": verify, "memory_facts": demo_memory_facts(locale)},
        "approval": None,
    }
