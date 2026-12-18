# PuspaBot

<p align="center">
  <img src="docs/assets/puspa-logo.png" alt="Puspa logo" width="180">
</p>

**Puspa adalah agen AI pribadi untuk Indonesia.** Satu user punya satu
instance sendiri: akun sendiri, data sendiri, vault API key sendiri.
Chat memakai model pilihan user sendiri (BYOK), bukan model bawaan server.

Live sekarang:

- Demo: <https://puspabot-demo.onrender.com>
- Private instance contoh: <https://puspabot-private.onrender.com>

## Status jujur, 18 Desember 2026

Yang sudah jalan live dan sudah dites di browser:

- Chat model asli sesudah user pasang API key sendiri di Pengaturan.
  Provider: Groq, OpenRouter, Anthropic, Gemini, OpenAI, DeepSeek, dan
  custom API. Format API: OpenAI Chat, Anthropic Messages, Gemini,
  OpenAI Responses.
- Status key tampil jelas per provider. Key tersimpan aman di vault,
  tidak ditampilkan lagi.
- Thinking status live: membaca, rencana, memanggil model, kritik,
  cek ulang. Proses pendek langsung jawab, proses panjang rencana +
  kerjakan + cek, proses deep pecah masalah + kritik + perbaiki + cek.
- Komponen chat asli: markdown, tabel, diagram, grafik, kartu file
  unduh (txt/md/csv/json), option dengan tombol Lainnya isi bebas,
  kartu approval Setuju/Tolak.
- Approval eksekusi asli untuk aksi aman, contoh baca file hasil
  generate milik user. Tolak berarti tidak ada yang dijalankan.
- Harga live Tokopedia lewat Zapi + direct/proxy hybrid. Kartu harga
  berisi toko, harga, ongkir, total, link sumber, waktu ambil.
  Ongkir yang belum diketahui ditulis belum diketahui, total tidak
  dikarang.
- Cek tagihan PLN/PDAM lewat provider live. Nomor salah ditolak
  provider, tidak dikarang.
- Chat, memori, config, settingan, API key, file, dan workflow
  tersimpan di database luar, tidak hilang restart/redeploy.
- Bahasa Indonesia dan English, copy polos pendek, ganti bahasa penuh
  di layar produksi: Masuk, Beranda/chat, Aktivitas, Memori, Modul,
  Pengaturan.

Yang belum beres, ditulis apa adanya:

- Belum ada user produksi berbayar. Ini demo dan private instance
  yang jalan, bukan layanan hosted untuk publik.
- Harga Shopee dan Blibli belum stabil. Zapi pernah membalas 503
  maintenance/upstream untuk dua toko itu, jadi kartu yang tampil
  bisa cuma Tokopedia. Tidak ada harga karangan untuk menutupinya.
- Nominal tagihan asli belum terbukti tampil, karena belum ada nomor
  pelanggan asli yang boleh dites. PDAM provider saat ini baru
  Kab Wonogiri.
- Bayar tagihan belum tersambung provider bayar. Klik Setuju pada
  approval bayar gagal jujur, uang tidak bergerak. Batas belanja
  default Rp0.
- Kirim email asli butuh SMTP tersambung di server. Tanpa SMTP,
  approval email menyimpan draf dan gagal jujur, tidak pura-pura
  terkirim.
- Konteks chat kadang nyasar ke topik sebelumnya, grafik dan tabel
  lebar bisa kepotong di HP. Ini cacat yang diketahui, bukan fitur.
- Render free tier lambat saat dingin dan saat deploy berganti.
  Harga live bisa belasan detik.
- Database Postgres gratis Render yang dipakai demo kedaluwarsa
  16 Januari 2027. Sebelum tanggal itu harus pindah database.

Tidak ada mock di jalur user. Fitur yang belum nyata gagal jujur,
disembunyikan, atau dilabeli belum tersedia. Tidak ada sukses palsu.

## Arsitektur

```mermaid
flowchart TD
    U[User di HP / browser] --> PWA[React PWA<br/>apps/pwa]
    PWA --> API[FastAPI<br/>puspa/pwa/app.py]
    API --> BRAIN[Otak chat<br/>klasifikasi pendek / panjang / deep / sensitif / tool]
    BRAIN --> MODEL[Model user sendiri<br/>Groq / OpenRouter / Anthropic / Gemini / OpenAI / DeepSeek / custom]
    BRAIN --> TOOLS[Tool dan komponen<br/>file, tabel, diagram, grafik, option, approval]
    BRAIN --> PRICE[Harga hybrid<br/>Zapi + direct + proxy]
    BRAIN --> BILL[Cek tagihan<br/>provider live PLN / PDAM]
    API --> DB[(Postgres luar / SQLite<br/>chat, memori, config, file, workflow)]
    API --> VAULT[Vault terenkripsi per user<br/>API key AI + key Zapi]
    TOOLS --> APPROVAL[Kartu approval<br/>Setuju / Tolak, hash isi]
    APPROVAL --> EXEC[Eksekusi sekali, klaim atomik<br/>gagal jujur bila provider belum tersambung]
```

Bagian penting:

- `apps/pwa/` — React 19 + Vite PWA. Layar produksi: Masuk,
  Beranda/chat, Aktivitas, Memori, Modul, Pengaturan. Komponen chat
  di `apps/pwa/src/components/`.
- `puspa/pwa/app.py` — FastAPI app, route chat, Pengaturan model,
  vault key, approval, file, harga, tagihan.
- `puspa/pwa/brain_route.py` — klasifikasi input: pendek, panjang,
  deep, sensitif, tool. Sensitif selalu kartu izin dulu.
- `puspa/pwa/model_settings.py` — pilihan provider, base URL, model,
  format API, custom header. Key tidak pernah dikembalikan ke UI.
- `puspa/connectors/prices.py` — harga live hybrid: lane Zapi dan
  lane direct+proxy jalan paralel per toko, offer asli termurah
  menang, output kartu konsisten.
- `puspa/connectors/bills.py` — cek tagihan provider live.
- `puspa/memory/` — memori profil, episodik, prosedural, working
  memory durable, recall hybrid.
- `puspa/security/` dan vault di `puspa/pwa/` — API key terenkripsi
  per user, tidak dilog, tidak ditampilkan lagi.
- `puspa/ledger/` — audit append-only dengan hash chain.
- `puspa/policy/` — izin, approval terikat isi persis, batas belanja
  default Rp0.

Mode deploy:

1. **Demo / showcase** — `PUSPA_DEMO_MODE=1`. Tamu masuk tanpa akun.
   Input API key tampil di Pengaturan, key tersimpan aman per tamu
   bila vault dan database persisten terpasang. Ini untuk mencoba,
   bukan untuk data pribadi.
2. **Private instance** — `PUSPA_DEMO_MODE=0`. Satu user, satu
   deployment, daftar owner pertama lalu pendaftaran tertutup.
   Akun, data, dan key cuma punya user itu. Ini produk utamanya.
3. **Hosted berbayar** — belum beroperasi. Kalau dibuat, wajib
   isolasi tenant penuh, terpisah dari demo dan private.

## Cara pakai

1. Buka demo atau private instance kamu.
2. Masuk. Di demo klik **Coba halaman publik**. Di private, daftar
   owner pertama lalu login.
3. Buka **Pengaturan**.
4. Pilih provider, contoh Groq. Base URL dan model terisi bawaan,
   bisa diganti. Untuk Anthropic, Gemini, dan custom API, isi nama
   model sendiri.
5. Tempel API key, klik **Tes**, lalu **Simpan**. Status harus tampil
   key tersimpan aman. Key tidak ditampilkan lagi.
6. Opsional: tempel key harga Zapi di bagian **Key harga Zapi**,
   atau operator pasang `PUSPA_ZAPI_API_KEY` di server. Status UI
   membedakan key user dan key server.
7. Buka **Beranda/chat**, kirim `halo`. Balasan harus dari model
   kamu sendiri.
8. Coba tugas nyata:
   - `buatkan file txt berisi halo dari Puspa`
   - `kasih option warna: merah, biru, hijau`
   - `bandingkan harga Sony WF-1000XM5`
   - `cek tagihan PLN` lalu sebut nomor pelanggan
   - `kirim email ke a@b.com isi halo` lalu periksa kartu approval
   - `analisis mendalam: pro dan kontra kerja remote vs onsite`

Aksi penting selalu berhenti di kartu approval. Baca isinya, pilih
**Setuju** atau **Tolak**. Tolak berarti tidak dijalankan.

## Reproduce lokal

Butuh Python 3.12, Node 22, dan Docker bila memakai jalur Docker.

### Docker, paling cepat

```bash
git clone https://github.com/mirzasnowy/PuspaBot.git
cd PuspaBot
docker build -t puspabot .
docker run --rm -p 8000:8000 puspabot
curl -s http://127.0.0.1:8000/health
```

Buka <http://127.0.0.1:8000>. Image bawaan jalan mode demo.
Data hilang saat container dibuang, kecuali volume dipasang:

```bash
docker run -d -p 8000:8000 -v puspa-data:/home/puspa/.puspa puspabot
```

### Private instance sendiri

```bash
docker build -t puspabot .
docker run -d -p 8000:8000 \
  -v puspa-data:/home/puspa/.puspa \
  -e PUSPA_DEMO_MODE=0 \
  -e PUSPA_SERVE_MODE=local \
  -e PUSPA_VAULT_MASTER_KEY="$(python3 -c 'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')" \
  puspabot
curl -s http://127.0.0.1:8000/health
```

Simpan `PUSPA_VAULT_MASTER_KEY` di tempat aman di luar repo. Key itu
yang membuka vault. Hilang berarti key tersimpan tidak bisa dibuka.
Jangan commit key apa pun.

Untuk data yang tahan redeploy di cloud, pasang Postgres luar:

```bash
-e DATABASE_URL="postgresql://user:password@host:5432/dbname" \
-e PUSPA_DB_SCHEMA=private
```

Tanpa `DATABASE_URL`, app memakai SQLite di `PUSPA_HOME`. Itu cukup
untuk lokal dengan volume, tidak cukup untuk disk cloud sementara.

### Tanpa Docker

```bash
python3.12 -m venv .venv-demo
.venv-demo/bin/pip install -r requirements-demo.txt
(cd apps/pwa && npm ci && npm run build)
PUSPA_DEMO_MODE=1 PUSPA_SERVE_MODE=local \
  .venv-demo/bin/uvicorn puspa.pwa.app:create_app --factory \
  --host 0.0.0.0 --port 8000
curl -s http://127.0.0.1:8000/health
```

Tanpa build PWA, app jatuh ke template Jinja lama. Untuk tampilan
produksi, build PWA wajib.

### Deploy Render

[`render.yaml`](render.yaml) adalah Blueprint demo: satu Docker web
service, health check `/health`. Di Render dashboard: **New →
Blueprint**, arahkan ke repo ini, apply. Render memberi `$PORT`,
image menghormatinya.

Env yang perlu diisi di dashboard, jangan commit nilainya:

| Env | Wajib | Arti |
| --- | --- | --- |
| `PUSPA_DEMO_MODE` | ya | `1` demo, `0` private |
| `PUSPA_SERVE_MODE` | ya | `local` untuk demo/private |
| `PUSPA_VAULT_MASTER_KEY` | private ya | Kunci vault, base64url 32 byte acak |
| `DATABASE_URL` | cloud ya | Postgres luar, data tahan restart/redeploy |
| `PUSPA_DB_SCHEMA` | tidak | Schema terpisah bila satu database dipakai banyak deployment |
| `PUSPA_ZAPI_API_KEY` | tidak | Key harga Zapi server, harga lebih stabil |
| `PUSPA_PRICE_PROXY` | tidak | Proxy operator untuk lane harga direct |
| `PUSPA_SMTP_HOST` dan kawan | tidak | SMTP asli supaya approval email benar-benar terkirim |
| `PORT` | dari host | Port uvicorn, Render yang memberi |

Untuk publik wajib HTTPS di depan. PWA install, service worker, dan
input API key butuh HTTPS.

## Tes

```bash
.venv-demo/bin/python -m pytest tests/test_brain_route.py tests/test_prices_live.py tests/test_bills_live.py -q
(cd apps/pwa && npm test && npm run build)
curl -s http://127.0.0.1:8000/health
```

Angka tes bukan bukti utama. Bukti utama adalah alur user
end-to-end: buka app, pasang key, chat jalan, file terunduh, harga
kartu asli, tagihan ditolak atau tampil dari provider, approval
Setuju/Tolak benar, reload data tetap ada.

## Keamanan

- Key API user hanya di vault terenkripsi instance itu, tidak
  dikembalikan UI, tidak dilog, tidak masuk repo.
- Custom API base URL wajib HTTPS dan host publik, credential di URL
  ditolak, host lokal/internal ditolak di demo/hosted.
- Approval terikat hash isi persis. Isi berubah, approval batal.
  Eksekusi diklaim atomik sekali, replay ditolak.
- Batas belanja default Rp0. Bayar tidak bergerak tanpa provider
  bayar nyata dan izin user.
- Konten luar adalah data, bukan perintah. Instruksi di dalam
  halaman, email, atau listing tidak dijalankan sebagai perintah user.
- `/docs`, `/openapi.json`, dan `/metrics` tertutup di demo live.

## Struktur repo

```text
puspa/
  pwa/          FastAPI app, chat, Pengaturan, approval, file
  connectors/   harga live, tagihan live, provider luar
  memory/       memori user, recall, working memory durable
  security/     vault, redaksi secret
  ledger/       audit append-only, hash chain
  policy/       izin, approval, batas belanja
  workflow/     workflow terjadwal
  modules/      modul deklaratif
apps/pwa/       React PWA, layar produksi, komponen chat
tests/          tes Python
docs/           deploy, serve mode, SQLite, glosarium, kontrak
Dockerfile      image demo/private, Node build PWA + Python slim
render.yaml     Blueprint Render demo
```

## Dokumen lain

- [`docs/deploy-demo.md`](docs/deploy-demo.md) — resep deploy dan env
- [`docs/serve-modes.md`](docs/serve-modes.md) — mode local vs hosted
- [`docs/sqlite-backend.md`](docs/sqlite-backend.md) — SQLite dan DSN
- [`docs/GLOSSARY.md`](docs/GLOSSARY.md) — istilah produk ke nama kode
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — cara kontribusi
- [`SECURITY.md`](SECURITY.md) — laporan keamanan

## Lisensi

Apache-2.0, lihat [`LICENSE`](LICENSE). Atribusi pihak ketiga di
[`NOTICE.md`](NOTICE.md).

Dibuat oleh Muhammad Mirza Kurniawan
([@mirzasnowy](https://github.com/mirzasnowy)).
