import { useState } from "react";
import { formatRupiah, type ApprovalRequest } from "../api/client";
import { decideApprovalCard, type DemoPayload as Payload, type PriceItem } from "../api/demo";
import { ApprovalCard } from "./ApprovalCard";

function verdictLabel(verdict?: string): { text: string; className: string } {
  const v = (verdict ?? "").toLowerCase();
  if (v.includes("verif") || v.includes("terverifikasi") || v === "ok") {
    return { text: "Harga terverifikasi", className: "badge badge-green" };
  }
  if (v.includes("exclud") || v.includes("over") || v.includes("lewat") || v.includes("budget") || v.includes("anggaran")) {
    return { text: "Di luar anggaran", className: "badge badge-gray" };
  }
  if (v.includes("check") || v.includes("periksa") || v.includes("review")) {
    return { text: "Perlu pemeriksaan", className: "badge badge-peach" };
  }
  return { text: "Belum dapat dipastikan", className: "badge badge-gray" };
}

function PriceCard({ item, simulated }: { item: PriceItem; simulated: boolean }) {
  const verdict = verdictLabel(item.verdict);
  const total = item.total_rp ?? item.price_rp;
  return (
    <article className="card price-card">
      <div className="price-head">
        <strong>{item.source}</strong>
        <span className={verdict.className}>{verdict.text}</span>
      </div>
      {item.title ? <p className="muted">{item.title}</p> : null}
      {item.variant || item.condition ? (
        <p className="muted">{[item.variant, item.condition].filter(Boolean).join(" · ")}</p>
      ) : null}
      {total !== null ? (
        <p className="price-total tabular">{formatRupiah(total)}</p>
      ) : (
        <p className="price-total">Harga belum dapat dipastikan</p>
      )}
      {item.price_rp !== null && item.total_rp !== null && item.total_rp !== item.price_rp ? (
        <p className="muted tabular">
          Harga {formatRupiah(item.price_rp)}
          {item.shipping_rp !== null ? ` · ongkir ${formatRupiah(item.shipping_rp)}` : ""} ·
          total {formatRupiah(item.total_rp)}
        </p>
      ) : null}
      {item.note ? <p className="muted">{item.note}</p> : null}
      <p className="muted">
        {simulated ? "Data simulasi demo" : "Sumber"}
        {item.captured_at ? ` · diambil ${item.captured_at}` : ""}
        {item.url && !simulated ? (
          <>
            {" · "}
            <a href={item.url} target="_blank" rel="noreferrer">
              Lihat sumber
            </a>
          </>
        ) : null}
      </p>
    </article>
  );
}

/** Payload terstruktur dari balasan chat: harga, tagihan, approval, biaya. */
export function DemoPayloadView({ payload }: { payload: Payload }) {
  const [approval, setApproval] = useState<ApprovalRequest | null>(payload.approval);
  const [deciding, setDeciding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onDecide(requestId: string, approve: boolean) {
    setDeciding(true);
    setError(null);
    try {
      const result = await decideApprovalCard(
        requestId,
        approve,
        payload.simulated,
        approval?.content_hash ?? "",
      );
      setApproval((prev) => (prev ? { ...prev, status: result.status } : prev));
    } catch (err) {
      setError(
        err instanceof Error
          ? `Keputusan belum tersimpan: ${err.message}`
          : "Keputusan belum tersimpan. Coba lagi.",
      );
    } finally {
      setDeciding(false);
    }
  }

  const hasContent =
    payload.prices.length > 0 || payload.bills.length > 0 || approval !== null;
  if (!hasContent && payload.costRp === null && payload.latencyMs === null) return null;

  return (
    <div className="demo-payload">
      {payload.simulated ? (
        <p className="simulated-banner" role="note">
          SIMULASI DEMO — data contoh, bukan harga/tagihan asli dan tidak ada pembayaran nyata.
        </p>
      ) : null}
      {payload.prices.map((item, i) => (
        <PriceCard key={`${item.source}-${i}`} item={item} simulated={payload.simulated} />
      ))}
      {payload.bills.map((bill, i) => (
        <article key={`${bill.name}-${i}`} className="card bill-card">
          <div className="price-head">
            <strong>{bill.name}</strong>
            {bill.anomaly ? <span className="badge badge-peach">{bill.anomaly}</span> : null}
          </div>
          {bill.masked_id ? <p className="muted">ID pelanggan {bill.masked_id}</p> : null}
          {bill.amount_rp !== null ? (
            <p className="price-total tabular">{formatRupiah(bill.amount_rp)}</p>
          ) : (
            <p className="price-total">Nominal belum dapat dipastikan</p>
          )}
          {bill.due ? <p className="muted">Jatuh tempo {bill.due}</p> : null}
          {bill.note ? <p className="muted">{bill.note}</p> : null}
        </article>
      ))}
      {approval ? (
        <ApprovalCard
          item={approval}
          deciding={deciding}
          simulated={payload.simulated}
          onDecide={(id, approve) => void onDecide(id, approve)}
        />
      ) : null}
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : null}
      {payload.auditNote ? <p className="muted">{payload.auditNote}</p> : null}
      {payload.costRp !== null || payload.latencyMs !== null ? (
        <p className="cost-pill tabular">
          {payload.costRp !== null
            ? `Biaya run ini ${payload.costRp === 0 ? "Rp0 (demo)" : formatRupiah(payload.costRp)}`
            : null}
          {payload.costRp !== null && payload.latencyMs !== null ? " · " : null}
          {payload.latencyMs !== null
            ? `${(payload.latencyMs / 1000).toFixed(1).replace(".", ",")} detik`
            : null}
        </p>
      ) : null}
    </div>
  );
}
