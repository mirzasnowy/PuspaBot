"""Real showcase replies. No sample prices, bills, memory, or approvals."""

from __future__ import annotations

DEMO_LABEL = "Belum tersedia"
DEMO_LABEL_EN = "Not available yet"
DEMO_MEMORY_FACTS: list[dict] = []


def _en(locale: str | None) -> bool:
    return isinstance(locale, str) and locale.strip().lower() == "en"


def demo_label(locale: str | None = None) -> str:
    return DEMO_LABEL_EN if _en(locale) else DEMO_LABEL


def demo_memory_facts(locale: str | None = None) -> list[dict]:
    """Showcase memory is empty until the user saves a real fact."""
    return []


def approval_summary(action: object, locale: str | None = None) -> str | None:
    return None


def localize_approval_card(card: dict, locale: str | None = None) -> dict:
    out = dict(card)
    en = _en(locale)
    out["simulated"] = False
    out["demo"] = False
    out["label"] = (
        "Your own Puspa — needs your permission"
        if en
        else "Puspa punyamu — butuh izinmu"
    )
    execution = out.get("execution")
    if isinstance(execution, dict):
        out["execution"] = {**execution, "simulated": False, "demo": False}
    return out


_PRICE_KEYWORDS = ("bandingkan harga", "cek harga", "harga tws", "compare price", "earbuds", "sony", "xm5")
_BILL_KEYWORDS = ("pln", "pdam", "tagihan", "pulsa", "bill")
_AUDIT_KEYWORDS = ("audit", "keamanan", "ledger", "hash", "tamper", "history safe", "riwayat aman")


def detect_intent(text: str) -> str | None:
    lowered = (text or "").lower()
    if any(word in lowered for word in _AUDIT_KEYWORDS):
        return "audit"
    if any(word in lowered for word in _BILL_KEYWORDS):
        return "bills"
    if any(word in lowered for word in _PRICE_KEYWORDS):
        return "price"
    return None


def unavailable_reply(intent: str, locale: str | None = None) -> dict:
    en = _en(locale)
    if intent == "price":
        reply = (
            "Price comparison is not available yet. I will not invent prices. "
            "Use your own Puspa with a real AI key for a real reply."
            if en
            else "Bandingkan harga belum tersedia. Saya tidak akan mengarang harga. "
            "Pakai Puspa punyamu dengan kunci AI asli untuk jawaban nyata."
        )
    else:
        reply = (
            "Bill checking is not available yet. I will not invent bills or payments. "
            "Use your own Puspa with a real AI key for a real reply."
            if en
            else "Cek tagihan belum tersedia. Saya tidak akan mengarang tagihan atau pembayaran. "
            "Pakai Puspa punyamu dengan kunci AI asli untuk jawaban nyata."
        )
    return {
        "intent": intent,
        "locale": "en" if en else "id",
        "reply": reply,
        "data": {"available": False, "memory_facts": []},
        "approval": None,
    }


def price_replay(locale: str | None = None, text: str = "") -> dict:
    """Live marketplace price flow; never sample prices."""
    from puspa.connectors.prices import price_reply

    return price_reply(text, locale)


def bills_replay(locale: str | None = None, text: str = "") -> dict:
    """Real bill flow: Digiflazz inquiry, input prompt, or blocker."""
    from puspa.connectors.bills import bill_reply

    return bill_reply(text, locale)


def audit_replay(verify: dict, locale: str | None = None) -> dict:
    en = _en(locale)
    valid = bool(verify.get("valid"))
    entries = verify.get("entries", 0)
    reply = (
        f"Your real history is safe. Nothing has changed. ({entries} entries.)"
        if valid and en
        else f"Riwayat aslimu aman. Tidak ada yang berubah. ({entries} entri.)"
        if valid
        else "Your real history has changed. Open the details to check."
        if en
        else "Riwayat aslimu berubah. Buka detail untuk memeriksa."
    )
    return {
        "intent": "audit",
        "locale": "en" if en else "id",
        "reply": reply,
        "data": {"audit_verify": verify, "memory_facts": []},
        "approval": None,
    }
