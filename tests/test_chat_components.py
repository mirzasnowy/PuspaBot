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
