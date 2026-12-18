"""Live bill flow: Babelii free provider, Digiflazz fallback, no sample data."""

import hashlib
import io
import json

from puspa.connectors.bills import (
    BabeliiClient,
    DigiflazzClient,
    bill_reply,
    parse_bill_request,
)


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


def test_pdam_region_parsed():
    req = parse_bill_request("cek PDAM Wonogiri 1013226")
    assert (req.kind, req.customer_no, req.region) == ("pdam", "1013226", "wonogiri")


def test_babelii_inquiry_contract_and_real_amount():
    calls = []

    def opener(request, timeout=0):
        payload = json.loads(request.data.decode())
        calls.append(payload)
        if payload["method"] == "initialize":
            body = {"jsonrpc": "2.0", "id": payload["id"], "result": {}}
        elif payload["params"]["name"] == "search_products":
            body = {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {
                    "structuredContent": {
                        "products": [
                            {
                                "ref": "catalogue:bills:100301",
                                "name": "PLN POSTPAID",
                                "needs_inquiry": True,
                            }
                        ]
                    }
                },
            }
        else:
            body = {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {
                    "structuredContent": {
                        "customer_name": "SUBCRIBER NAME",
                        "total": 302750,
                    }
                },
            }
        return io.BytesIO(json.dumps(body).encode())

    client = BabeliiClient(opener=opener)
    body = bill_reply("cek PLN 530000000001", "id", client=client)
    assert body["data"]["available"] is True
    assert body["data"]["bills"][0]["amount_rp"] == 302750
    assert "302.750" in body["reply"]
    inq = [c for c in calls if c.get("params", {}).get("name") == "inquire_purchase"]
    assert inq[0]["params"]["arguments"] == {
        "product_ref": "catalogue:bills:100301",
        "destination": "530000000001",
    }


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


def test_bill_card_carries_name_period_due_admin():
    def opener(request, timeout=0):
        body = {
            "data": {
                "status": "Sukses",
                "customer_name": "SUBCRIBER NAME",
                "selling_price": 302750,
                "desc": {
                    "period": "202612",
                    "due_date": "2026-12-20",
                    "tarif": "R1",
                    "daya": 1300,
                    "admin": 2750,
                },
            }
        }
        return io.BytesIO(json.dumps(body).encode())

    client = DigiflazzClient("buyer1", "secret-key", opener=opener)
    body = bill_reply("cek PLN 530000000001", "id", client=client)
    bill = body["data"]["bills"][0]
    assert bill["amount_rp"] == 302750
    assert bill["due"] == "2026-12-20"
    assert "SUBCRIBER NAME" in bill["note"]
    assert "Periode 202612" in bill["note"]
    assert "Admin Rp2.750" in bill["note"]
    assert bill["masked_id"].endswith("0001")


def test_parse_bpjs_telkom():
    assert parse_bill_request("cek BPJS 8801234560001").kind == "bpjs"
    assert parse_bill_request("cek IndiHome 6391601001").kind == "indihome"
