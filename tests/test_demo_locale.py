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


def test_replays_english_have_no_indonesian_server_strings():
    price = price_replay("en")
    bills = bills_replay("en")
    audit = audit_replay({"valid": True, "entries": 2}, "en")
    blob = repr((price, bills, audit))
    for leak in _ID_LEAKS:
        assert leak not in blob, leak
    assert price["approval"]["summary"] == "Action: prepare the purchase"
    assert bills["approval"]["summary"] == "Action: prepare the bill payment"
    assert bills["approval"]["target"] == "PLN + PDAM (example)"
    statuses = [bill["status"] for bill in bills["data"]["bills"]]
    assert statuses == ["not paid yet", "not paid yet", "within your rules"]
    assert bills["data"]["bills"][0]["due"] == "Dec 20"
    assert "Up 34% from last month" in bills["data"]["bills"][1]["flag_reason"]
    assert "Your history is safe. Nothing has changed." in audit["reply"]


def test_replays_indonesian_stay_indonesian_and_plain():
    bills = bills_replay("id")
    audit = audit_replay({"valid": True, "entries": 2}, "id")
    assert bills["approval"]["summary"] == "Aksi: siapkan pembayaran tagihan"
    assert bills["data"]["bills"][0]["status"] == "belum dibayar"
    assert bills["data"]["bills"][0]["due"] == "20 Des"
    assert "Riwayat aman. Tidak ada yang berubah." in audit["reply"]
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
    assert body["approval"]["summary"] == "Action: prepare the bill payment"
    assert body["approval"]["target"] == "PLN + PDAM (example)"
    for leak in _ID_LEAKS:
        assert leak not in repr(body), leak

    # Kartu yang sama dibaca balik dalam bahasa lain ikut berubah.
    approvals = demo_client.get("/api/demo/approvals?locale=id").json()["approvals"]
    assert approvals[0]["summary"] == "Aksi: siapkan pembayaran tagihan"
    assert approvals[0]["target"] == "PLN + PDAM (simulasi)"
    approvals_en = demo_client.get("/api/demo/approvals").json()["approvals"]
    assert approvals_en[0]["summary"] == "Aksi: siapkan pembayaran tagihan"

    # Hasil cek + tes riwayat polos dalam bahasa request.
    verify = demo_client.get("/api/audit/verify?locale=en").json()
    assert verify["message"] == "Your history is safe. Nothing has changed."
    tamper = demo_client.post("/api/demo/audit/tamper-test?locale=en").json()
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
    assert body["approval"]["summary"] == "Action: prepare the purchase"
    assert "cheapest" in body["reply"]["text"]
    for leak in _ID_LEAKS:
        assert leak not in repr(body), leak
