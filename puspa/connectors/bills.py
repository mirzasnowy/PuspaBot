"""Live Indonesian bill inquiry via Digiflazz PPOB. No sample data.

Digiflazz is a real PPOB provider: postpaid inquiry uses
``commands=inq-pasca`` against ``api.digiflazz.com/v1/transaction``
with ``sign=md5(username + api_key + ref_id)``. It needs a Digiflazz
buyer account, deposit balance for payment, and a whitelisted server
IP. Without credentials this module refuses honestly; it never
invents a bill. Payment is deliberately not executed here: inquiry
only, money moves only after explicit approval in a later step.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
import uuid
from dataclasses import dataclass

API_URL = "https://api.digiflazz.com/v1/transaction"
USERNAME_ENV = "PUSPA_DIGIFLAZZ_USERNAME"
API_KEY_ENV = "PUSPA_DIGIFLAZZ_API_KEY"
TESTING_ENV = "PUSPA_DIGIFLAZZ_TESTING"

# Postpaid SKUs documented by Digiflazz. PDAM is region-specific in
# production catalogs; the generic sku is the documented inquiry code.
POSTPAID_SKUS = {"pln": "pln", "pdam": "pdam"}
PREPAID_KINDS = ("pulsa", "data")
_NUMBER = re.compile(r"(?<!\d)(\d[\d\s.-]{5,24}\d)(?!\d)")


class BillProviderError(RuntimeError):
    """Provider refused or was unreachable; message is user-safe."""


@dataclass(frozen=True)
class BillRequest:
    kind: str  # pln | pdam | pulsa | data | unknown
    customer_no: str | None


def parse_bill_request(text: str) -> BillRequest:
    lowered = (text or "").lower()
    kind = "unknown"
    for candidate in ("pln", "pdam", "pulsa", "data"):
        if candidate in lowered:
            kind = candidate
            break
    if kind == "unknown" and ("listrik" in lowered or "electric" in lowered):
        kind = "pln"
    if kind == "unknown" and ("air" in lowered or "water" in lowered):
        kind = "pdam"
    match = _NUMBER.search(text or "")
    number = re.sub(r"\D", "", match.group(1)) if match else None
    if number and not (6 <= len(number) <= 20):
        number = None
    return BillRequest(kind=kind, customer_no=number)


def mask_number(number: str) -> str:
    return ("*" * max(0, len(number) - 4)) + number[-4:] if len(number) > 4 else number


class DigiflazzClient:
    """Minimal real Digiflazz postpaid-inquiry client (stdlib only)."""

    def __init__(self, username: str, api_key: str, *, testing: bool = False, opener=None):
        self.username = username
        self._api_key = api_key
        self.testing = testing
        self._opener = opener or urllib.request.urlopen

    @classmethod
    def from_env(cls, environ=None) -> DigiflazzClient | None:
        env = os.environ if environ is None else environ
        username = str(env.get(USERNAME_ENV, "")).strip()
        api_key = str(env.get(API_KEY_ENV, "")).strip()
        if not username or not api_key:
            return None
        testing = str(env.get(TESTING_ENV, "")).strip().lower() in ("1", "true", "yes")
        return cls(username, api_key, testing=testing)

    def inquiry(self, kind: str, customer_no: str, ref_id: str | None = None) -> dict:
        sku = POSTPAID_SKUS.get(kind)
        if sku is None:
            raise BillProviderError("Jenis tagihan itu belum didukung provider.")
        ref = ref_id or f"puspa-{uuid.uuid4().hex[:24]}"
        sign = hashlib.md5(f"{self.username}{self._api_key}{ref}".encode()).hexdigest()
        payload = {
            "commands": "inq-pasca",
            "username": self.username,
            "buyer_sku_code": sku,
            "customer_no": customer_no,
            "ref_id": ref,
            "sign": sign,
        }
        if self.testing:
            payload["testing"] = True
        request = urllib.request.Request(
            API_URL,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "PuspaBot/1.0"},
            method="POST",
        )
        try:
            with self._opener(request, timeout=20) as response:
                body = json.loads(response.read().decode("utf-8", "replace"))
        except Exception as exc:  # network/JSON: refuse, never invent
            raise BillProviderError("Provider tagihan tidak bisa dihubungi.") from exc
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise BillProviderError("Provider tagihan memberi jawaban tidak dikenal.")
        return data


def _amount(data: dict) -> int | None:
    for key in ("selling_price", "price", "amount", "total"):
        value = data.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    desc = data.get("desc") if isinstance(data.get("desc"), dict) else {}
    for key in ("total", "amount", "tagihan"):
        value = desc.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    return None


def bill_reply(text: str, locale: str | None = None, client=None) -> dict:
    """Chat reply for a bill request: real inquiry or honest blocker."""
    en = isinstance(locale, str) and locale.strip().lower() == "en"
    req = parse_bill_request(text)
    base = {"intent": "bills", "locale": "en" if en else "id", "approval": None}

    def done(reply: str, data: dict) -> dict:
        return {**base, "reply": reply, "data": {"memory_facts": [], **data}}

    if req.kind in PREPAID_KINDS:
        reply = (
            "Pulsa/data top-up needs the phone number and denomination, "
            "then your approval before any money moves."
            if en
            else "Isi pulsa/data butuh nomor HP dan nominal, lalu izinmu sebelum uang bergerak."
        )
        return done(reply, {"available": False, "needs_input": "phone_and_denomination"})
    if req.kind == "unknown" or not req.customer_no:
        reply = (
            "Tell me the bill type and customer number, for example: "
            "check PLN 530000000001. I will check it with the real provider."
            if en
            else "Sebut jenis dan nomor pelanggan, contoh: cek PLN "
            "530000000001. Saya cek ke provider asli."
        )
        return done(reply, {"available": False, "needs_input": "bill_type_and_customer_no"})

    provider = client if client is not None else DigiflazzClient.from_env()
    if provider is None:
        reply = (
            "The real bill provider (Digiflazz) is not connected yet. "
            "It needs a buyer account, deposit balance, and a whitelisted "
            "server IP. I will not invent your bill."
            if en
            else "Provider tagihan asli (Digiflazz) belum tersambung. "
            "Butuh akun buyer, saldo deposit, dan IP server terdaftar. "
            "Saya tidak akan mengarang tagihanmu."
        )
        return done(
            reply,
            {
                "available": False,
                "needs_provider": "digiflazz",
                "kind": req.kind,
                "masked_id": mask_number(req.customer_no),
            },
        )
    try:
        data = provider.inquiry(req.kind, req.customer_no)
    except BillProviderError as exc:
        return done(str(exc), {"available": False, "kind": req.kind})
    status = str(data.get("status", "")).lower()
    message = str(data.get("message", "")).strip()
    amount = _amount(data)
    name = str(data.get("customer_name") or "").strip()
    if status not in ("sukses", "success", "pending") or amount is None:
        reply = message or (
            "The provider could not find that bill."
            if en
            else "Provider tidak menemukan tagihan itu."
        )
        return done(reply, {"available": False, "kind": req.kind, "provider_status": status})
    label = req.kind.upper()
    reply = (
        f"{label} bill for {name or mask_number(req.customer_no)}: "
        f"Rp{amount:,}. Nothing has been paid yet.".replace(",", ".")
        if en
        else f"Tagihan {label} {name or mask_number(req.customer_no)}: "
        f"Rp{amount:,}. Belum dibayar.".replace(",", ".")
    )
    bill = {
        "name": label,
        "masked_id": mask_number(req.customer_no),
        "amount_rp": amount,
        "due": None,
        "note": name or None,
        "anomaly": None,
    }
    return done(reply, {"available": True, "kind": req.kind, "bills": [bill]})
