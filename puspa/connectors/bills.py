"""Live Indonesian bill inquiry. No sample data, ever.

Primary provider: Babelii public MCP (``babelii.diofis.net``) - free,
no account, no token. ``search_products`` finds the live PLN/PDAM
catalogue row and ``inquire_purchase`` runs the real upstream lookup
for the customer number. Fallback: Digiflazz PPOB when buyer
credentials are configured in env. Payment is deliberately not
executed here: inquiry only, money moves only after explicit
approval in a later step.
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
    region: str | None = None  # PDAM region words, e.g. "wonogiri"


def parse_bill_request(text: str) -> BillRequest:
    lowered = (text or "").lower()
    kind = "unknown"
    for candidate in ("pln", "pdam", "bpjs", "telkom", "indihome", "pulsa", "data"):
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
    region = None
    if kind == "pdam":
        words = re.findall(r"[a-z]+", lowered)
        stop = {"cek", "tagihan", "pdam", "pam", "air", "bayar", "check", "bill", "the", "my"}
        rest = [w for w in words if w not in stop]
        region = " ".join(rest) or None
    return BillRequest(kind=kind, customer_no=number, region=region)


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


BABELII_MCP_URL = "https://babelii.diofis.net/mcp/commerce/"
BABELII_ENV = "PUSPA_BABELII_MCP_URL"


class BabeliiClient:
    """Free public Babelii MCP client: live catalogue + bill inquiry.

    No account and no token. One inquiry per user request; the
    upstream lookup may cost the platform, so never retry blindly.
    """

    def __init__(self, url: str | None = None, opener=None):
        self.url = url or os.environ.get(BABELII_ENV, "").strip() or BABELII_MCP_URL
        self._opener = opener  # tests inject; production uses httpx
        self._id = 0

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            payload["params"] = params
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "PuspaBot/1.0",
        }
        try:
            if self._opener is not None:
                request = urllib.request.Request(
                    self.url,
                    data=json.dumps(payload).encode(),
                    headers=headers,
                    method="POST",
                )
                with self._opener(request, timeout=30) as response:
                    body = json.loads(response.read().decode("utf-8", "replace"))
            else:
                import httpx

                response = httpx.post(self.url, json=payload, headers=headers, timeout=30)
                response.raise_for_status()
                body = response.json()
        except Exception as exc:
            raise BillProviderError("Provider tagihan tidak bisa dihubungi.") from exc
        if not isinstance(body, dict) or "result" not in body:
            raise BillProviderError("Provider tagihan memberi jawaban tidak dikenal.")
        return body["result"]

    def _tool(self, name: str, arguments: dict) -> dict:
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "PuspaBot", "version": "1.0"},
            },
        )
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            text = ""
            for item in result.get("content") or []:
                if isinstance(item, dict) and item.get("text"):
                    text = str(item["text"])
                    break
            # Strip the MCP wrapper, keep the provider's plain message.
            text = re.sub(r"^Error executing tool \w+: ", "", text)
            text = re.sub(r"^Commerce operation rejected \(\d+\): ", "", text)
            raise BillProviderError(text.strip() or "Pengecekan belum berhasil.")
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("text"):
                try:
                    parsed = json.loads(str(item["text"]))
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    return parsed
        return {}

    def search_bills(self, query: str) -> list[dict]:
        try:
            data = self._tool("search_products", {"query": query, "catalogue": "bills", "limit": 20})
        except BillProviderError:
            # Catalogue search is idempotent; one retry on a dropped
            # connection. Inquiry itself is never retried blindly.
            data = self._tool("search_products", {"query": query, "catalogue": "bills", "limit": 20})
        products = data.get("products")
        return [p for p in products if isinstance(p, dict)] if isinstance(products, list) else []

    def inquiry(self, kind: str, customer_no: str, region: str | None = None) -> dict:
        """Return normalized {status, customer_name, selling_price, product}."""
        if kind == "pln":
            rows = self.search_bills("PLN pascabayar")
            row = next((r for r in rows if r.get("needs_inquiry")), None)
            if row is None:
                raise BillProviderError("Produk PLN pascabayar tidak ada di katalog provider.")
        elif kind in ("bpjs", "telkom", "indihome"):
            query = {"bpjs": "BPJS KESEHATAN", "telkom": "TELKOM GROUP", "indihome": "TELKOM GROUP"}[kind]
            rows = [r for r in self.search_bills(query) if r.get("needs_inquiry")]
            row = next((r for r in rows if query in str(r.get("name", "")).upper()), rows[0] if rows else None)
            if row is None:
                raise BillProviderError(f"Produk {kind.upper()} tidak ada di katalog provider.")
        elif kind == "pdam":
            rows = [r for r in self.search_bills("PDAM") if r.get("needs_inquiry")]
            if not rows:
                raise BillProviderError("Produk PDAM tidak ada di katalog provider.")
            if region:
                wanted = region.lower()
                row = next((r for r in rows if wanted in str(r.get("name", "")).lower()), None)
                if row is None:
                    names = ", ".join(str(r.get("name")) for r in rows)
                    raise BillProviderError(
                        f"PDAM {region} belum ada di provider. Yang tersedia: {names}."
                    )
            elif len(rows) == 1:
                raise BillProviderError(
                    "Sebut daerah PDAM-nya juga, contoh: cek PDAM "
                    f"{rows[0].get('name', '').replace('PDAM ', '').title()} {customer_no}. "
                    f"Provider baru punya: {rows[0].get('name')}."
                )
            else:
                names = ", ".join(str(r.get("name")) for r in rows)
                raise BillProviderError(f"Sebut daerah PDAM-nya. Yang tersedia: {names}.")
        else:
            raise BillProviderError("Jenis tagihan itu belum didukung provider.")
        data = self._tool(
            "inquire_purchase",
            {"product_ref": row.get("ref"), "destination": customer_no},
        )
        amount = _deep_amount(data)
        name = _deep_name(data)
        if amount is None:
            raise BillProviderError("Provider tidak memberi nominal tagihan untuk nomor itu.")
        return {
            "status": "sukses",
            "customer_name": name or "",
            "selling_price": amount,
            "product": row.get("name"),
            "provider": "babelii",
            "desc": _bill_desc(data),
        }


def _deep_amount(data: dict) -> int | None:
    for key in (
        "selling_price",
        "total_amount",
        "grand_total",
        "total",
        "amount",
        "price",
        "bill_amount",
        "tagihan",
    ):
        value = data.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    for value in data.values():
        if isinstance(value, dict):
            found = _deep_amount(value)
            if found:
                return found
    return None


def _deep_name(data: dict) -> str | None:
    for key in ("customer_name", "name", "customer", "nama", "subscriber_name"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for value in data.values():
        if isinstance(value, dict):
            found = _deep_name(value)
            if found:
                return found
    return None


def _deep_str(data: dict, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and value:
            return str(value)
    for value in data.values():
        if isinstance(value, dict):
            found = _deep_str(value, keys)
            if found:
                return found
    return None


def _bill_desc(data: dict) -> dict:
    """Period/due/admin/total exactly as provider sent; never invented."""
    desc = data.get("desc") if isinstance(data.get("desc"), dict) else {}
    out = dict(desc)
    for field, keys in (
        ("period", ("period", "periode", "billing_period")),
        ("due_date", ("due_date", "jatuh_tempo", "due")),
        ("tarif", ("tarif", "tariff")),
        ("daya", ("daya", "power")),
    ):
        if not out.get(field):
            found = _deep_str(data, keys)
            if found:
                out[field] = found
    for field, keys in (("admin", ("admin", "admin_fee", "biaya_admin")),):
        if not out.get(field):
            for key in keys:
                value = data.get(key)
                if isinstance(value, (int, float)) and value > 0:
                    out[field] = int(value)
    return out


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

    provider = client
    if provider is None:
        provider = DigiflazzClient.from_env() or BabeliiClient()
    try:
        if isinstance(provider, BabeliiClient):
            data = provider.inquiry(req.kind, req.customer_no, region=req.region)
        else:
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
    desc = data.get("desc") if isinstance(data.get("desc"), dict) else _bill_desc(data)
    note_parts = [part for part in (
        name or None,
        f"Periode {desc['period']}" if desc.get("period") else None,
        f"Tarif {desc['tarif']}" if desc.get("tarif") else None,
        f"Daya {desc['daya']}" if desc.get("daya") else None,
        f"Admin Rp{int(desc['admin']):,}".replace(",", ".") if desc.get("admin") else None,
    ) if part]
    bill = {
        "name": label,
        "masked_id": mask_number(req.customer_no),
        "amount_rp": amount,
        "due": str(desc["due_date"]) if desc.get("due_date") else None,
        "note": " · ".join(note_parts) or None,
        "anomaly": None,
    }
    return done(reply, {"available": True, "kind": req.kind, "bills": [bill]})
