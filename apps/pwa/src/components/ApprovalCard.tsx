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
  const decided = item.status !== "pending";
  return (
    <article className={`card approval-card approval-${item.status}`} data-testid="approval-card">
      <div className="approval-head">
        <strong>{item.kind ?? "Persetujuan"}</strong>
        <span className="badge badge-amber" data-testid="approval-status">
          {item.status === "pending"
            ? "Menunggu persetujuan"
            : item.status === "approved"
              ? "Disetujui"
              : "Ditolak"}
        </span>
      </div>
      {simulated ? (
        <p className="simulated-label">Simulasi demo — tidak ada uang yang bergerak.</p>
      ) : null}
      {item.summary ? <p>{item.summary}</p> : null}
      <dl className="approval-facts">
        {item.target ? (
          <>
            <dt>Tujuan</dt>
            <dd>{item.target}</dd>
          </>
        ) : null}
        {typeof item.amount_rp === "number" ? (
          <>
            <dt>Nominal</dt>
            <dd className="tabular">{formatRupiah(item.amount_rp)}</dd>
          </>
        ) : null}
        {item.task_id ? (
          <>
            <dt>Tugas</dt>
            <dd>{item.task_id}</dd>
          </>
        ) : null}
        <dt>Hash isi</dt>
        <dd data-testid="approval-hash">
          <code>{shortHash(item.content_hash)}</code>
        </dd>
      </dl>
      <p className="muted">
        Persetujuan terikat isi persis ini: kalau isi berubah setelah disetujui, persetujuan
        batal dan diminta ulang.
      </p>
      <div className="approval-actions">
        <button
          type="button"
          className="button-primary"
          disabled={decided || deciding}
          onClick={() => onDecide(item.request_id, true)}
        >
          {deciding ? "Menyimpan…" : "Setujui"}
        </button>
        <button
          type="button"
          className="button-secondary"
          disabled={decided || deciding}
          onClick={() => onDecide(item.request_id, false)}
        >
          Tolak
        </button>
      </div>
    </article>
  );
}
