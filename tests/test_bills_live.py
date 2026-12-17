"""Live bill flow: real Digiflazz contract, honest blockers, no sample data."""

import hashlib
import io
import json

from puspa.connectors.bills import DigiflazzClient, bill_reply, parse_bill_request


def test_parse_pln_and_pdam_numbers():
    assert parse_bill_request("cek PLN 530000000001").customer_no == "530000000001"
    req = parse_bill_request("tagihan PDAM 1013226")
    assert (req.kind, req.customer_no) == ("pdam", "1013226")
    assert parse_bill_request("cek tagihan").customer_no is None


def test_asks_for_input_without_number():
    body = bill_reply("cek tagihan PLN", "id", client=None)
    # No number: ask, never invent. (client=None falls back to env;
    # the input prompt happens before any provider call.)
    assert body["data"]["needs_input"] == "bill_type_and_customer_no"
    assert body["approval"] is None


def test_blocker_without_provider_credentials(monkeypatch):
    monkeypatch.delenv("PUSPA_DIGIFLAZZ_USERNAME", raising=False)
    monkeypatch.delenv("PUSPA_DIGIFLAZZ_API_KEY", raising=False)
    body = bill_reply("cek PLN 530000000001", "id")
    assert body["data"]["available"] is False
    assert body["data"]["needs_provider"] == "digiflazz"
    assert "530000000001" not in body["reply"]  # masked only


def test_digiflazz_inquiry_contract_and_real_amount():
    seen = {}

    def opener(request, timeout=0):
        seen["url"] = request.full_url
        seen["payload"] = json.loads(request.data.decode())
        body = {
            "data": {
                "status": "Sukses",
                "customer_name": "SUBCRIBER NAME",
                "selling_price": 302750,
                "message": "Cek tagihan sukses",
            }
        }
        return io.BytesIO(json.dumps(body).encode())

    client = DigiflazzClient("buyer1", "secret-key", opener=opener)
    body = bill_reply("cek PLN 530000000001", "id", client=client)
    payload = seen["payload"]
    assert seen["url"] == "https://api.digiflazz.com/v1/transaction"
    assert payload["commands"] == "inq-pasca"
    assert payload["buyer_sku_code"] == "pln"
    expected = hashlib.md5(f"buyer1secret-key{payload['ref_id']}".encode()).hexdigest()
    assert payload["sign"] == expected
    assert body["data"]["available"] is True
    assert body["data"]["bills"][0]["amount_rp"] == 302750
    assert "302.750" in body["reply"]
    assert "Belum dibayar" in body["reply"]
