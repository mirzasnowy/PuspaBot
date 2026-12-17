/**
 * Data layar Modul: dua modul bawaan. Belum ada API registry
 * modul, jadi status aktif/jeda tidak dikarang: modul bawaan
 * selalu tersedia lewat Beranda.
 */
export interface BuiltinModule {
  id: string;
  name: string;
  description: string;
  status: "available";
  prompt: string;
}

export const BUILTIN_MODULES: BuiltinModule[] = [
  {
    id: "price_compare",
    name: "Bandingkan Harga",
    description:
      "Membandingkan harga produk baru di Tokopedia, Shopee, dan Blibli. Setiap harga membawa bukti: sumber, waktu diambil, dan penilaian pemeriksa.",
    status: "available",
    prompt: "Bandingkan harga TWS Sony WF-1000XM5",
  },
  {
    id: "bill_autopilot",
    name: "Tagihan Otomatis",
    description:
      "Menyiapkan pembayaran PLN, PDAM, pulsa, dan data. Setiap pembayaran menunggu persetujuanmu dulu — tidak ada uang keluar tanpa satu ketukan Setujui.",
    status: "available",
    prompt: "Cek & siapkan bayar tagihan PLN/PDAM",
  },
];

export const SKILLS_NOTE =
  "Kemampuan tambahan berjalan di dalam modul dan alur. Modul yang dibuat lewat percakapan akan muncul di sini setelah registry modul tersedia.";
