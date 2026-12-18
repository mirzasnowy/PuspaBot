# Memori chat: working memory durable, turn commit wajib, extraction, hybrid graph recall

Audit 18 Des 2026: potongannya sudah ada tapi belum tersambung ke
chat asli. `WorkingMemory` hanya di RAM, `commit_turn` opsional dan
tidak dipanggil chat PWA, extraction fakta tidak pernah jalan dari
pesan user, recall chat hanya tumpang kata naif.

Sekarang satu jalur di `puspa/memory/chat_turn.py`, dipakai
`_chat_turn` dan `_memory_facts` di `puspa/pwa/app.py`:

- **Working memory durable** — tabel `pwa_working_memory`, kapasitas
  7, rehearsal menguatkan, yang lama memudar lalu disapu. Bertahan
  restart karena di DB, bukan RAM.
- **Turn commit wajib tiap chat** — user asli selalu lewat
  `commit_chat_turn`: catatan giliran (`pwa_turn_commits`, idempoten
  per turn_id) + fakta + edge graph + working memory, satu transaksi.
  Gagal = giliran dilaporkan gagal (`ok: false`), tidak mengaku
  sukses. User demo/showcase dilewati eksplisit (`skipped: demo`)
  karena memorinya simulasi berlabel.
- **Extraction fakta** — pernyataan user saja (pertanyaan, perintah,
  basa-basi dilewati), deterministik memakai
  `puspa.memory.extraction`, lewat trust gate yang sama, masuk
  `profile_facts` yang sama dengan layar Memori. Koreksi
  menggantikan fakta lama (supersede), duplikat tidak digandakan,
  konflik non-koreksi masuk `proposed`.
- **Hybrid RAG + graph recall** — working memory + `hybrid_recall`
  (BM25/embedding/nama/recency) + skor konsep + graph
  (`hybrid_query` dan HippoRAG) di atas edge `pwa_memory_graph_edges`,
  digabung reciprocal rank fusion. Fakta dua lompatan bisa kembali
  walau kata query tidak ada di fakta itu.

Batas jujur: extraction aturan deterministik, bukan LLM; pola yang
tidak dikenal dilewati daripada dikarang. Tes:
`tests/test_chat_turn_memory.py`.
