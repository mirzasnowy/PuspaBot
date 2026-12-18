"""Regresi lokalisasi string server demo (visual QA 18 Des 2026).

FAIL exact yang dijaga: approval "Aksi: siapkan pembelian/pembayaran"
di UI EN, status tagihan "belum dibayar"/"dalam aturan"/kalimat
kenaikan/"Due 20 Des"/"(simulasi)", dan pesan cek/tes riwayat teknis.
Locale tamu (dipilih di layar masuk, sebelum akun ada) harus sampai
ke replay, kartu approval, dan hasil riwayat.
"""

import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app
from puspa.pwa.demo_replays import audit_replay, bills_replay, price_replay

_ID_LEAKS = (
    "Aksi: siapkan",
    "belum dibayar",
    "dalam aturan",
    "Naik 34%",
    "20 Des",
    "(simulasi)",
    "Perlu pemeriksaan",
    "Rantai audit",
    "Uji tamper",
    "data simulasi",
)


@pytest.fixture
def demo_client(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    with TestClient(create_app()) as client:
        yield client


def test_price_and_bills_are_unavailable_without_fake_data():
    price = price_replay("en")
    bills = bills_replay("en")
    audit = audit_replay({"valid": True, "entries": 2}, "en")
    assert price["data"] == {"available": False, "memory_facts": []}
    assert "not available yet" in price["reply"]
    # Bills: no number given, so Puspa asks for it (real flow, no fake bill).
    assert bills["data"]["available"] is False
    assert bills["data"]["needs_input"] == "bill_type_and_customer_no"
    assert bills["approval"] is None
    assert "Your real history is safe. Nothing has changed." in audit["reply"]


def test_unavailable_and_audit_indonesian_stay_plain():
    bills = bills_replay("id")
    audit = audit_replay({"valid": True, "entries": 2}, "id")
    assert "nomor pelanggan" in bills["reply"]
    assert bills["approval"] is None
    assert "Riwayat aslimu aman. Tidak ada yang berubah." in audit["reply"]
    assert "rantai hash" not in audit["reply"]


def test_guest_locale_reaches_replay_approval_and_history(demo_client):
    # Tamu memilih English di layar masuk: locale ikut di URL masuk.
    resp = demo_client.post("/demo/start?locale=en", follow_redirects=False)
    assert resp.status_code == 303
    messages = demo_client.get("/api/chat/messages").json()["messages"]
    assert messages[0]["text"].startswith("Hi, I am Puspa.")

    # Chat tanpa locale eksplisit: pilihan tersimpan tamu yang menang.
    body = demo_client.post(
        "/api/chat",
        data={"text": "Check and prepare my PLN/PDAM bills", "intent": "bill_check"},
    ).json()
    assert body["locale"] == "en"
    assert body["approval"] is None
    assert body["data"]["available"] is False
    assert body["data"]["needs_input"] == "bill_type_and_customer_no"
    assert "customer number" in body["reply"]["text"]
    for leak in _ID_LEAKS:
        assert leak not in repr(body), leak

    approvals = demo_client.get("/api/demo/approvals?locale=id").json()["approvals"]
    assert approvals == []

    # Hasil cek + tes riwayat polos dalam bahasa request.
    verify = demo_client.get("/api/audit/verify?locale=en").json()
    assert verify["message"] == "Your history is safe. Nothing has changed."
    tamper = demo_client.post("/api/demo/audit/tamper-test?locale=en").json()
    assert tamper["ok"] is True
    assert tamper["message"].startswith("Test passed.")
    assert "hash" not in tamper["message"]
    verify_id = demo_client.get("/api/audit/verify?locale=id").json()
    assert verify_id["message"] == "Riwayat aman. Tidak ada yang berubah."


def test_request_locale_wins_for_price_replay(demo_client):
    demo_client.post("/demo/start", follow_redirects=False)
    body = demo_client.post(
        "/api/chat",
        data={
            "text": "Compare prices for Sony WF-1000XM5 earbuds",
            "intent": "price_compare",
            "locale": "en",
        },
    ).json()
    assert body["approval"] is None
    assert body["data"]["available"] is False
    assert body["data"] == {"available": False, "memory_facts": []}
    assert "not available yet" in body["reply"]["text"]
    for leak in _ID_LEAKS:
        assert leak not in repr(body), leak
