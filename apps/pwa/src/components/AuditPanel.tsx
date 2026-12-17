import { useState } from "react";
import { runTamperTest, verifyAuditChain, type AuditResult } from "../api/demo";
import { useLanguage } from "../state/language";

/** Keamanan: verifikasi rantai hash audit + uji tamper. */
export function AuditPanel({ gate = "unknown" }: { gate?: string } = {}) {
  const { t } = useLanguage();
  const [busy, setBusy] = useState<"verify" | "tamper" | null>(null);
  const [result, setResult] = useState<AuditResult | null>(null);

  async function run(kind: "verify" | "tamper") {
    setBusy(kind);
    setResult(null);
    try {
      setResult(kind === "verify" ? await verifyAuditChain() : await runTamperTest());
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="card" id="keamanan" aria-label={t("ui.audit.aria", "Keamanan dan audit")}>
      <h2>{t("ui.audit.title", "Riwayat aman")}</h2>
<p className="muted">{t("ui.audit.note2", "Riwayat tidak bisa diubah diam-diam.")}</p>
      {result ? (
        <p role="status" className={result.ok ? "success-text" : "error"}>
          {result.message}
        </p>
      ) : null}
      <div className="approval-actions">
        <button
          type="button"
          className="button-primary"
          disabled={busy !== null}
          onClick={() => void run("verify")}
        >
          {busy === "verify" ? t("ui.audit.verifying", "Memverifikasi…") : t("ui.audit.verify", "Cek riwayat")}
        </button>
        {gate === "blocked" ? (
        <button
          type="button"
          className="button-secondary"
          disabled={busy !== null}
          onClick={() => void run("tamper")}
        >
          {busy === "tamper" ? t("ui.audit.testing", "Menguji…") : t("ui.audit.tamper", "Uji ubah riwayat")}
        </button>
        ) : null}
      </div>
{gate === "blocked" ? <p className="muted">{t("ui.audit.copy_note", "Tes ini memakai salinan. Riwayatmu aman.")}</p> : null}
    </section>
  );
}
