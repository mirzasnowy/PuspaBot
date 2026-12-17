/**
 * Data layar Modul: dua modul bawaan. Belum ada API registry
 * modul, jadi status aktif/jeda tidak dikarang: modul bawaan
 * selalu tersedia lewat Beranda.
 */
import { translate } from "./language";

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

/** CTA prefill prompt for a module, in the chosen language. */
export function modulePrompt(module: BuiltinModule): string {
  if (module.id === "price_compare") return translate("ui.chat.chip_price_full", module.prompt);
  if (module.id === "bill_autopilot")
    return translate("ui.chat.chip_bills_full", "Cek dan siapkan bayar tagihan PLN/PDAM");
  return module.prompt;
}
