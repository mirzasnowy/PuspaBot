import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app


@pytest.fixture
def client(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    app = create_app()
    with TestClient(app) as c:
        assert c.post("/demo/start", follow_redirects=False).status_code == 303
        yield c


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("kirim email ke a@b.com isi halo", "send_email"),
        ("baca file /etc/hostname", "read_file"),
        ("bayar tagihan PLN Rp150.000", "pay_bill"),
    ],
)
def test_sensitive_chat_creates_approval_card(client, text, kind):
    body = client.post("/api/chat", json={"text": text}).json()
    card = body["approval"]
    assert card["kind"] == kind
    assert card["status"] == "pending"
    assert card["summary"]
    assert "belum menjalankan" in body["reply"]["text"]


def test_approve_and_reject_status(client):
    card = client.post(
        "/api/chat", json={"text": "kirim email ke a@b.com isi halo"}
    ).json()["approval"]
    decided = client.post(
        f"/api/persetujuan/{card['id']}",
        data={"approve": "ya", "content_hash": card["content_hash"]},
    ).json()
    assert decided["status"] == "approved"
    assert decided["approval"]["execution"]["executed"] is False

    card2 = client.post(
        "/api/chat", json={"text": "bayar tagihan PLN Rp150.000"}
    ).json()["approval"]
    decided2 = client.post(
        f"/api/persetujuan/{card2['id']}",
        data={"approve": "tidak", "content_hash": card2["content_hash"]},
    ).json()
    assert decided2["status"] == "rejected"
    assert decided2["approval"]["execution"]["executed"] is False
