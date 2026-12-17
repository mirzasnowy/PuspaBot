import { useState } from "react";
import type { Bootstrap } from "../api/client";
import { BUILTIN_MODULES, SKILLS_NOTE } from "../state/modules";
import { translate, useLanguage } from "../state/language";

type Segment = "modul" | "alur" | "konektor";

function workflows() {
  return [
    { name: translate("ui.modules.flow_price", "Bandingkan harga"),
      steps: [1,2,3,4].map((n) => translate(`ui.modules.flow_price_${n}`, "")) },
    { name: translate("ui.modules.flow_bills", "Siapkan pembayaran tagihan"),
      steps: [1,2,3,4].map((n) => translate(`ui.modules.flow_bills_${n}`, "")) },
  ];
}
const MODULE_KEYS: Record<string, string> = {
  price_compare: "ui.modules.price_name2",
  bill_autopilot: "ui.modules.bills_name2",
};

export function ModulesScreen({ bootstrap }: { bootstrap: Bootstrap & { demo?: { deployment_mode?: string } } }) {
  const showcase = bootstrap.demo?.deployment_mode === "showcase";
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
                <span>{t(MODULE_KEYS[m.id] ?? "", m.name)}</span>
                <span className="badge">{showcase ? t("ui.modules.badge_example", "Contoh") : t("ui.common.not_available", "Belum tersedia.")}</span>
                <span aria-hidden="true">›</span>
              </button>
            ))}
          </div>
          {open ? (
            <section className="card" aria-label={t(MODULE_KEYS[open.id] ?? "", open.name)}>
              <h2>{t(MODULE_KEYS[open.id] ?? "", open.name)}</h2>
              <p>{showcase ? t("ui.modules.detail_example", "Contoh saja. Uang tidak bergerak.") : t("ui.modules.detail_private", "Belum tersedia di Puspa punyamu.")}</p>
              <a className="button-primary" href={`/chat?intent=${open.id === "price_compare" ? "price_compare" : "bill_check"}`}>{showcase ? t("ui.modules.cta_example", "Lihat contoh di Beranda") : t("ui.modules.cta_private", "Tanya Puspa di Beranda")}</a>
            </section>
          ) : null}
          <p className="muted">{t("ui.common.not_available", SKILLS_NOTE)}</p>
        </>
      ) : null}

      {segment === "alur" ? (
        <>
          <p className="muted">{t("ui.modules.example_note", "Contoh saja. Belum tersedia.")}</p>
          {workflows().map((flow) => (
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

      
    </div>
  );
}
