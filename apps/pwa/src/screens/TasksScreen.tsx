import { useState } from "react";
import { decideApproval, type Bootstrap } from "../api/client";
import {
  applyDecision,
  initialApprovalsState,
  markDeciding,
  pendingApprovals,
  decidedApprovals,
} from "../state/approvals";
import { ApprovalCard } from "../components/ApprovalCard";
import { useLanguage } from "../state/language";

export function TasksScreen({ bootstrap }: { bootstrap: Bootstrap }) {
  const { t } = useLanguage();
  const [approvals, setApprovals] = useState(() =>
    initialApprovalsState(bootstrap.approvals ?? []),
  );


  async function onDecide(requestId: string, approve: boolean) {
    setApprovals((prev) => markDeciding(prev, requestId));
    try {
      const item = approvals.items.find((i) => i.request_id === requestId);
      const result = await decideApproval(requestId, approve, fetch, item?.content_hash ?? "");
      setApprovals((prev) => applyDecision(prev, requestId, result.status));
    } catch (err) {
      setApprovals((prev) => ({
        ...prev,
        deciding: { ...prev.deciding, [requestId]: false },
        error: err instanceof Error ? err.message : t("ui.tasks.decide_failed", "Gagal menyimpan keputusan."),
      }));
    }
  }

  const pending = pendingApprovals(approvals);
  const decided = decidedApprovals(approvals);

  return (
    <div>
      <h1>{t("ui.nav.activity", "Aktivitas")}</h1>
      <p className="muted">{t("ui.tasks.subtitle", "Tugas yang berjalan dan persetujuan yang menunggumu.")}</p>
      <p className="muted">Buat tugas: belum tersedia.</p>

      <h2>{t("ui.tasks.approvals", "Antrean persetujuan")}</h2>
      <p className="muted">
        Semua tindakan keluar menunggu di sini. Persetujuan terikat isi: kalau isi berubah setelah
        disetujui, persetujuan batal dan diminta ulang.
      </p>
      {approvals.error ? <p role="alert" className="error">{approvals.error}</p> : null}
      {pending.length === 0 ? (
        <p className="muted">{t("ui.tasks.no_pending", "Tidak ada persetujuan menunggu.")}</p>
      ) : (
        pending.map((item) => (
          <ApprovalCard
            key={item.request_id}
            item={item}
            deciding={approvals.deciding[item.request_id] ?? false}
            onDecide={onDecide}
          />
        ))
      )}
      {decided.length > 0 ? (
        <>
          <h3>{t("ui.tasks.decided", "Sudah diputuskan")}</h3>
          {decided.map((item) => (
            <ApprovalCard key={item.request_id} item={item} deciding={false} onDecide={onDecide} />
          ))}
        </>
      ) : null}

    </div>
  );
}
