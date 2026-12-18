import { useLanguage } from "../state/language";

/**
 * Kartu persetujuan exact-content: isi lengkap permintaan terlihat
 * di kartu — tujuan, nominal, dan hash isi yang mengikat keputusan.
 * Status menunggu berwarna amber (bukan hijau: belum tereksekusi).
 * Setelah diputuskan kartu terkunci.
 */
import { formatRupiah, type ApprovalRequest } from "../api/client";
import { shortHash } from "../state/approvals";

export interface ApprovalCardProps {
  item: ApprovalRequest;
  deciding: boolean;
  simulated?: boolean;
  onDecide: (requestId: string, approve: boolean) => void;
}

export function ApprovalCard({ item, deciding, simulated, onDecide }: ApprovalCardProps) {
  const { t } = useLanguage();
  const decided = item.status !== "pending";
  return (
    <article className={`card approval-card approval-${item.status}`} data-testid="approval-card">
      <div className="approval-head">
        <strong>{t("ui.approval.need_permission", "Perlu izinmu")}</strong>
        <span className="badge badge-amber" data-testid="approval-status">
          {item.status === "pending"
            ? t("ui.state.need_permission", "Perlu izin")
            : item.status === "approved"
              ? t("ui.state.approved_not_run", "Disetujui, belum dijalankan")
              : item.status === "rejected"
                ? t("ui.state.rejected", "Ditolak")
                : item.status === "running"
                  ? t("ui.approval.running", "Sedang berjalan")
                  : item.status === "completed" || item.status === "executed"
                    ? t("ui.approval.done", "Selesai")
                    : item.status === "failed"
                      ? t("ui.approval.failed", "Gagal")
                      : item.status === "expired"
                        ? t("ui.approval.expired2", "Kedaluwarsa")
                        : t("ui.approval.unknown_status", "Belum jelas")}
        </span>
      </div>
      {simulated ? (
        <p className="unavailable-label">{t("ui.approval.simulated", "Belum tersedia. Uang tidak bergerak.")}</p>
      ) : null}
      {item.summary ? <p>{item.summary}</p> : null}
      <dl className="approval-facts">
        {item.target ? (
          <>
            <dt>{t("ui.approval.target", "Tujuan")}</dt>
            <dd>{item.target}</dd>
          </>
        ) : null}
        {typeof item.amount_rp === "number" ? (
          <>
            <dt>{t("ui.approval.amount", "Nominal")}</dt>
            <dd className="tabular">{formatRupiah(item.amount_rp)}</dd>
          </>
        ) : null}
      </dl>
      <details>
        <summary>{t("ui.approval.details", "Lihat detail")}</summary>
        <p className="muted" data-testid="approval-hash">
          {t("ui.approval.hash", "Hash isi")}: <code>{shortHash(item.content_hash)}</code>
          {item.task_id ? <> · {t("ui.approval.task", "Tugas")}: <code>{item.task_id}</code></> : null}
        </p>
      </details>
      <p className="muted" data-testid="approval-execution-note">
        {item.execution?.note
          ? item.execution.note
          : item.status === "approved"
            ? t("ui.approval.not_run_yet", "Disetujui, belum dijalankan.")
            : item.status === "rejected"
              ? t("ui.state.rejected", "Ditolak — tidak dijalankan")
              : item.status === "pending"
                ? t("ui.approval.changed_note", "Kalau isi berubah, izin diminta lagi.")
                : ""}
      </p>
      {typeof item.execution?.result === "string" && item.execution.result ? (
        <pre className="approval-result">{item.execution.result}</pre>
      ) : null}
      {(() => {
        const result = (
          typeof item.execution?.result === "object" && item.execution.result
            ? item.execution.result
            : {}
        ) as Record<string, unknown>;
        const preview = typeof result.preview === "string" ? result.preview : "";
        const facts = Array.isArray(result.facts) ? result.facts : [];
        if (!preview && facts.length === 0) return null;
        return (
          <details>
            <summary>{t("ui.approval.result", "Hasil")}</summary>
            {preview ? <pre className="approval-result">{preview}</pre> : null}
            {facts.length > 0 ? (
              <ul>
                {facts.map((fact, index) => {
                  const row = (fact ?? {}) as Record<string, unknown>;
                  return <li key={index}>{String(row.text ?? "")}</li>;
                })}
              </ul>
            ) : null}
          </details>
        );
      })()}
      {!decided ? (
        <div className="approval-actions">
        <button
          type="button"
          className="button-primary"
          disabled={decided || deciding}
          onClick={() => onDecide(item.request_id, true)}
        >
          {deciding ? t("ui.common.saving", "Menyimpan…") : t("ui.approval.approve", "Setuju")}
        </button>
        <button
          type="button"
          className="button-secondary"
          disabled={decided || deciding}
          onClick={() => onDecide(item.request_id, false)}
        >{t("ui.approval.reject", "Tolak")}</button>
        </div>
      ) : null}
    </article>
  );
}
