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


def test_parse_english_and_bare_extension_order():
    en = parse_file_request("create a txt file containing hello")
    assert en.extension == "txt" and en.content == "hello\n"
    md = parse_file_request("make a markdown file about cats")
    assert md.extension == "md" and md.topic == "cats"
    bare = parse_file_request("buatkan txt berisi halo")
    assert bare.extension == "txt" and bare.content == "halo\n"
    assert parse_file_request("jelaskan cara membuat file txt") is None


def test_csv_formula_injection_neutralised():
    req = parse_file_request("buatkan file csv berisi nama,nilai\nBudi,=2+2")
    assert "'=2+2" in req.content
    from puspa.pwa.file_generation import clean_model_file_content

    topic = parse_file_request("buatkan file csv tentang data")
    cleaned = clean_model_file_content("```csv\na,b\n@cmd,2\n```", topic)
    assert "'@cmd" in cleaned


def test_reserved_filename_replaced():
    req = parse_file_request("buatkan CON.txt berisi x")
    assert req.filename == "puspa-file.txt"


def test_download_headers_safe(demo_client):
    body = demo_client.post(
        "/api/chat", json={"text": "buatkan file txt berisi halo"}
    ).json()
    download = demo_client.get(body["generated_files"][0]["download_url"])
    assert download.headers["x-content-type-options"] == "nosniff"
    assert "charset=utf-8" in download.headers["content-type"]
    assert "no-store" in download.headers["cache-control"]
