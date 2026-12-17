/**
 * Data layar Modul: dua modul bawaan. Belum ada API registry
 * modul, jadi status aktif/jeda tidak dikarang: modul bawaan
 * selalu tersedia lewat Beranda.
 */
export interface BuiltinModule {
  id: string;
  name: string;
  description: string;
  status: "example_only" | "unavailable";
  prompt: string;
}

export const BUILTIN_MODULES: BuiltinModule[] = [
  {
    id: "price_compare",
    name: "Bandingkan Harga",
    description:
      "Contoh saja di demo. Belum tersedia di punya sendiri.",
    status: "example_only",
    prompt: "Bandingkan harga TWS Sony WF-1000XM5",
  },
  {
    id: "bill_autopilot",
    name: "Tagihan Otomatis",
    description:
      "Contoh saja di demo. Belum tersedia di punya sendiri.",
    status: "example_only",
    prompt: "Cek & siapkan bayar tagihan PLN/PDAM",
  },
];

export const SKILLS_NOTE = "Belum tersedia.";
