"""Generate file txt/md/csv dari chat: isi persis, unduh pemilik saja."""

import pytest
from fastapi.testclient import TestClient

from puspa.pwa.app import create_app
from puspa.pwa.file_generation import parse_file_request


@pytest.fixture
def demo_client(monkeypatch, vault_master_key):
    monkeypatch.setenv("PUSPA_DEMO_MODE", "1")
    app = create_app()
    with TestClient(app) as client:
        assert client.post("/demo/start", follow_redirects=False).status_code == 303
        yield client


def test_parse_variants():
    assert parse_file_request("halo apa kabar") is None
    txt = parse_file_request("buatkan file txt berisi halo dunia")
    assert txt.filename.endswith(".txt") and txt.content == "halo dunia\n"
    md = parse_file_request("buat file md tentang kucing")
    assert md.extension == "md" and md.topic == "kucing" and md.content is None
    csv = parse_file_request("buatkan data.csv berisi nama,umur\nNero,22")
    assert csv.filename == "data.csv" and "Nero,22" in csv.content


@pytest.mark.parametrize(
    ("text", "filename", "expected"),
    [
        ("buatkan file txt berisi halo dari Puspa", "puspa-file.txt", "halo dari Puspa\n"),
        ("buatkan catatan.md berisi # Judul", "catatan.md", "# Judul\n"),
        ("buatkan data.csv berisi nama,umur", "data.csv", "nama,umur\n"),
    ],
)
def test_exact_file_downloadable(demo_client, text, filename, expected):
    body = demo_client.post("/api/chat", json={"text": text}).json()
    assert body["ok"] is True and body["simulated"] is False
    generated = body["generated_files"][0]
    assert generated["filename"] == filename
    download = demo_client.get(generated["download_url"])
    assert download.status_code == 200
    assert download.text == expected
    assert f'filename="{filename}"' in download.headers["content-disposition"]
    # Riwayat persisten membawa kartu file untuk reload.
    messages = demo_client.get("/api/chat/messages").json()["messages"]
    assert any(m.get("generated_files") for m in messages)


def test_topic_without_model_does_not_invent(demo_client):
    body = demo_client.post(
        "/api/chat", json={"text": "buatkan file md tentang kucing"}
    ).json()
    assert body.get("generated_files") is None
    assert body["needs_key"] is True


def test_other_user_cannot_download(demo_client, monkeypatch):
    body = demo_client.post(
        "/api/chat", json={"text": "buatkan file txt berisi rahasia"}
    ).json()
    url = body["generated_files"][0]["download_url"]
    other_app = create_app()
    with TestClient(other_app) as other:
        assert other.post("/demo/start", follow_redirects=False).status_code == 303
        assert other.get(url).status_code == 404
