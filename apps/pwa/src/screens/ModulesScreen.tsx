import { useState } from "react";
import type { Bootstrap } from "../api/client";
import { BUILTIN_MODULES, SKILLS_NOTE } from "../state/modules";
import { translate, useLanguage } from "../state/language";

type Segment = "modul" | "alur" | "konektor";

const WORKFLOWS: { name: string; steps: string[] }[] = [
  {
    name: translate("ui.modules.flow_price", "Bandingkan harga"),
    steps: [
      "Kamu menyebut produknya di Beranda",
      "Puspa membaca harga dari toko dengan bukti sumber",
      "Harga tampil sebagai kartu dengan penilaian",
      "Kamu memutuskan; tidak ada pembelian otomatis",
    ],
  },
  {
    name: translate("ui.modules.flow_bills", "Siapkan pembayaran tagihan"),
    steps: [
      "Puspa memeriksa nominal dan jatuh tempo",
      "Kenaikan tidak wajar ditandai untuk diperiksa",
      "Kartu persetujuan exact-content muncul",
      "Pembayaran hanya jalan setelah kamu menekan Setujui",
    ],
  },
];

export function ModulesScreen({ bootstrap: _bootstrap }: { bootstrap: Bootstrap }) {
  const { t } = useLanguage();
  const [segment, setSegment] = useState<Segment>("modul");
  const [openId, setOpenId] = useState<string | null>(null);
  const open = BUILTIN_MODULES.find((m) => m.id === openId);

  return (
    <div>
      <h1>{t("ui.nav.modules2", "Modul")}</h1>
      <div className="segmented" role="tablist" aria-label={t("ui.modules.sections", "Bagian modul")}>
        {(
          [
            ["modul", t("ui.nav.modules2", "Modul")],
            ["alur", t("ui.modules.flows", "Alur")],
            ["konektor", t("ui.modules.connectors", "Konektor")],
          ] as [Segment, string][]
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={segment === value}
            className={segment === value ? "segment active" : "segment"}
            onClick={() => setSegment(value)}
          >
            {label}
          </button>
        ))}
      </div>

      {segment === "modul" ? (
        <>
          <div className="list-card">
            {BUILTIN_MODULES.map((m) => (
              <button
                key={m.id}
                type="button"
                className="list-row"
                onClick={() => setOpenId(openId === m.id ? null : m.id)}
                aria-expanded={openId === m.id}
              >
                <span>{m.name}</span>
                <span className="badge">{t("ui.common.not_available", "Belum tersedia.")}</span>
                <span aria-hidden="true">›</span>
              </button>
            ))}
          </div>
          {open ? (
            <section className="card" aria-label={`Detail ${open.name}`}>
              <h2>{open.name}</h2>
              <p>{open.description}</p>
              <p className="muted">
                Modul berjalan lewat Beranda. Pembayaran dan tindakan keluar selalu menunggu
                persetujuanmu di Aktivitas.
              </p>
              <a className="button-primary" href="/chat">{t("ui.modules.use_home", "Pakai di Beranda")}</a>
            </section>
          ) : null}
          <p className="muted">{SKILLS_NOTE}</p>
        </>
      ) : null}

      {segment === "alur" ? (
        <>
          {WORKFLOWS.map((flow) => (
            <section key={flow.name} className="card" aria-label={flow.name}>
              <h2>{flow.name}</h2>
              <ol className="timeline">
                {flow.steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </section>
          ))}
        </>
      ) : null}

      {segment === "konektor" ? <p className="muted">Konektor: belum tersedia.</p> : null}
    </div>
  );
}
