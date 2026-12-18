from puspa.pwa.chat_components import components_for


def test_markdown_table_becomes_comparison_widget():
    reply = "| Barang | Harga |\n|---|---|\n| A | 10000 |\n| B | 20000 |"
    out = components_for("buat tabel", reply)
    assert out["widget"]["kind"] == "comparison"
    assert out["widget"]["rows"][0]["values"]["c1"] == 10000


def test_flow_becomes_diagram_widget():
    out = components_for("buat diagram alur pesan", "Pesan masuk -> Dibaca -> Dibalas")
    assert out["widget"]["kind"] == "diagram"
    assert len(out["widget"]["nodes"]) == 3


def test_pairs_become_chart_card():
    out = components_for("buat grafik penjualan", "Senin: 10\nSelasa: 25")
    assert out["card"]["kind"] == "chart"
    assert out["card"]["points"][1]["value"] == 25


def test_plain_text_stays_plain():
    assert components_for("halo", "Halo! Ada yang bisa dibantu?") == {}


def test_table_without_outer_pipes_and_rp_values():
    reply = "Barang | Harga\n---|---:\nA | Rp10.000\nB | **Rp20.000**"
    out = components_for("buat tabel", reply)
    assert out["widget"]["kind"] == "comparison"
    assert out["widget"]["rows"][1]["values"]["c1"] == 20000


def test_mermaid_becomes_diagram_widget():
    reply = "```mermaid\nflowchart TD\nA[Masuk] --> B[Dibaca] --> C[Balas]\n```"
    out = components_for("buat diagram", reply)
    assert out["widget"]["kind"] == "diagram"
    assert [n["label"] for n in out["widget"]["nodes"]] == ["Masuk", "Dibaca", "Balas"]


def test_bold_pairs_become_chart_card():
    out = components_for("visualkan data ini", "- **Senin**: 10\n- **Selasa**: Rp25")
    assert out["card"]["kind"] == "chart"
    assert out["card"]["points"][0]["label"] == "Senin"
