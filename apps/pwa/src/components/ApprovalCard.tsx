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
              : t("ui.state.rejected", "Ditolak")}
        </span>
      </div>
      {simulated ? (
        <p className="simulated-label">{t("ui.approval.simulated", "Simulasi demo — tidak ada uang yang bergerak.")}</p>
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
        {item.task_id ? (
          <>
            <dt>{t("ui.approval.task", "Tugas")}</dt>
            <dd>{item.task_id}</dd>
          </>
        ) : null}
        <dt>{t("ui.approval.hash", "Hash isi")}</dt>
        <dd data-testid="approval-hash">
          <code>{shortHash(item.content_hash)}</code>
        </dd>
      </dl>
      <p className="muted">
        {item.status === "approved"
          ? "Disetujui. Belum dijalankan."
          : "Kalau isi berubah, izin diminta lagi."}
      </p>
      {!decided ? (
        <div className="approval-actions">
        <button
          type="button"
          className="button-primary"
          disabled={decided || deciding}
          onClick={() => onDecide(item.request_id, true)}
        >
          {deciding ? t("ui.common.saving", "Menyimpan…") : t("ui.approval.approve", "Setujui")}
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
