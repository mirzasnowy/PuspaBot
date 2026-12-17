import { useState } from "react";
import { runTamperTest, verifyAuditChain, type AuditResult } from "../api/demo";

/** Keamanan: verifikasi rantai hash audit + uji tamper. */
export function AuditPanel() {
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
    <section className="card" id="keamanan" aria-label="Keamanan dan audit">
      <h2>Keamanan — Riwayat Audit</h2>
      <p className="muted">
        Setiap tindakan tercatat dalam rantai hash: mengubah satu entri lama akan memutus
        rantai dan terdeteksi saat diverifikasi.
      </p>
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
          {busy === "verify" ? "Memverifikasi…" : "Verifikasi Rantai Audit"}
        </button>
        <button
          type="button"
          className="button-secondary"
          disabled={busy !== null}
          onClick={() => void run("tamper")}
        >
          {busy === "tamper" ? "Menguji…" : "Uji Tamper"}
        </button>
      </div>
      <p className="muted">
        Uji tamper mengubah salinan entri di server dan membuktikan perubahan itu ditolak —
        riwayat aslimu tidak disentuh.
      </p>
    </section>
  );
}
