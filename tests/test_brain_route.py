from puspa.pwa.brain_route import classify_input


def test_short_direct():
    r = classify_input("halo, apa kabar?")
    assert r.kind == "short" and r.depth == "short"


def test_long_plan():
    r = classify_input("Buat rencana belajar 7 hari, lalu buatkan file ringkasannya")
    assert r.depth == "long"
    assert "Mengecek hasil" in r.steps_id


def test_sensitive_needs_permission():
    r = classify_input("kirim email ke a@b.com isi halo")
    assert r.kind == "sensitive"


def test_summarize_about_bill_is_not_sensitive():
    r = classify_input("ringkas teks tentang tagihan PLN ini")
    assert r.kind != "sensitive"


def test_price_intent_is_tool_long():
    r = classify_input("Sony WF-1000XM5", intent_id="price_compare")
    assert r.kind == "tool" and r.depth == "long"


def test_deep_is_deep():
    r = classify_input("Analisis mendalam strategi ini, lihat semua sisi")
    assert r.kind == "deep" and r.depth == "deep"
    assert "Mengkritik jawaban sendiri" in r.steps_id


def test_deep_word():
    assert classify_input("pikir deep soal ini").depth == "deep"


def test_topic_mention_is_not_bill_or_price_action():
    from puspa.pwa.demo_replays import detect_intent

    # Analisis deep menyebut tagihan/Sony: bukan perintah cek.
    assert detect_intent("analisis mendalam fokus harga atau tagihan dulu") is None
    assert detect_intent("ringkas teks tentang tagihan PLN ini") is None
    assert detect_intent("kenapa Sony mahal") is None
    # Perintah aksi asli tetap terdeteksi.
    assert detect_intent("cek tagihan PLN") == "bills"
    assert detect_intent("cek PLN 530000000001") == "bills"
    assert detect_intent("bandingkan harga Sony WF-1000XM5") == "price"
