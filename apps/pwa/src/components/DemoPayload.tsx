import { useState } from "react";
import { formatRupiah, type ApprovalRequest } from "../api/client";
import { decideApprovalCard, type DemoPayload as Payload, type PriceItem } from "../api/demo";
import { ApprovalCard } from "./ApprovalCard";
import { translate, useLanguage } from "../state/language";

function verdictLabel(verdict?: string): { text: string; className: string } {
  const v = (verdict ?? "").toLowerCase();
  if (v.includes("verif") || v.includes("terverifikasi") || v === "ok") {
    return { text: translate("ui.payload.verified", "Harga terverifikasi"), className: "badge badge-green" };
  }
  if (v.includes("exclud") || v.includes("over") || v.includes("lewat") || v.includes("budget") || v.includes("anggaran")) {
    return { text: translate("ui.payload.over_budget", "Di luar anggaran"), className: "badge badge-gray" };
  }
  if (v.includes("check") || v.includes("periksa") || v.includes("review")) {
    return { text: translate("ui.payload.check", "Perlu diperiksa"), className: "badge badge-peach" };
  }
  return { text: translate("ui.payload.unknown", "Belum pasti"), className: "badge badge-gray" };
}

function formatCaptured(raw: string, locale: string): string {
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  return date.toLocaleString(locale === "en" ? "en-GB" : "id-ID", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function PriceCard({ item, simulated }: { item: PriceItem; simulated: boolean }) {
  const { t, locale } = useLanguage();
  const verdict = verdictLabel(item.verdict);
  const total = item.total_rp ?? item.price_rp;
  return (
    <article className="card price-card">
      <div className="price-head">
        <strong>{item.source}</strong>
        <span className={verdict.className}>{verdict.text}</span>
      </div>
      {item.title ? <p className="muted">{item.title}</p> : null}
      {item.seller ? <p className="muted">{item.seller}</p> : null}
      {item.variant || item.condition ? (
        <p className="muted">{[item.variant, item.condition].filter(Boolean).join(" · ")}</p>
      ) : null}
      {total !== null ? (
        <p className="price-total tabular">{formatRupiah(total)}</p>
      ) : (
        <p className="price-total">{t("ui.payload.price_unknown2", "Harga belum pasti")}</p>
      )}
      {item.price_rp !== null && item.total_rp !== null && item.total_rp !== item.price_rp ? (
        <p className="muted tabular">
          {t("ui.payload.price", "Harga")} {formatRupiah(item.price_rp)}
          {item.shipping_rp !== null ? ` · ${t("ui.payload.shipping", "ongkir")} ${formatRupiah(item.shipping_rp)}` : ""} ·
          {t("ui.payload.total2", "total")} {formatRupiah(item.total_rp)}
        </p>
      ) : null}
      {item.note ? <p className="muted">{item.note}</p> : null}
      <p className="muted">
        {simulated ? t("ui.payload.example_data", "Belum tersedia") : t("ui.payload.source", "Sumber")}
        {item.captured_at ? ` · ${t("ui.payload.captured", "diambil {date}", { date: formatCaptured(item.captured_at, locale) })}` : ""}
        {item.url && !simulated ? (
          <>
            {" · "}
            <a href={item.url} target="_blank" rel="noopener noreferrer">
              {t("ui.payload.view_source", "Lihat sumber")}
            </a>
          </>
        ) : null}
      </p>
    </article>
  );
}

/** Payload terstruktur dari balasan chat: harga, tagihan, approval, biaya. */
export function DemoPayloadView({ payload }: { payload: Payload }) {
  const { t, locale } = useLanguage();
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
      setApproval((prev) =>
        prev ? { ...prev, status: result.status, execution: result.execution ?? prev.execution } : prev,
      );
    } catch (err) {
setError(t("ui.payload.decide_failed2", "Keputusan belum tersimpan. Coba lagi."));
    } finally {
      setDeciding(false);
    }
  }

  const hasContent =
    payload.prices.length > 0 ||
    payload.bills.length > 0 ||
    payload.generatedFiles.length > 0 ||
    approval !== null;
  if (!hasContent && payload.costRp === null && payload.latencyMs === null) return null;

  return (
    <div className="demo-payload">
      {payload.simulated ? (
        <p className="unavailable-banner" role="note">
{t("ui.payload.simulated", "Belum tersedia. Uang tidak bergerak.")}
        </p>
      ) : null}
      {payload.generatedFiles.map((file) => (
        <article key={file.id} className="card file-card">
          <div className="price-head">
            <strong>{file.filename}</strong>
            {file.size_bytes !== null ? (
              <span className="badge badge-gray tabular">
                {file.size_bytes < 1024
                  ? `${file.size_bytes} byte`
                  : file.size_bytes < 1024 * 1024
                    ? `${(file.size_bytes / 1024).toFixed(1)} KB`
                    : `${(file.size_bytes / (1024 * 1024)).toFixed(1)} MB`}
              </span>
            ) : null}
          </div>
          <p>
            <a
              className="button-primary"
              href={file.download_url}
              download={file.filename}
            >
              {t("ui.payload.download_file", "Unduh file")}
            </a>
          </p>
        </article>
      ))}
      {payload.prices.map((item, i) => (
        <PriceCard key={`${item.source}-${i}`} item={item} simulated={payload.simulated} />
      ))}
      {payload.bills.map((bill, i) => (
        <article key={`${bill.name}-${i}`} className="card bill-card">
          <div className="price-head">
            <strong>{bill.name}</strong>
            {bill.anomaly ? <span className="badge badge-peach">{bill.anomaly}</span> : null}
          </div>
          {bill.masked_id ? <p className="muted">{t("ui.payload.customer_id", "ID pelanggan {id}", { id: bill.masked_id })}</p> : null}
          {bill.amount_rp !== null ? (
            <p className="price-total tabular">{formatRupiah(bill.amount_rp)}</p>
          ) : (
            <p className="price-total">{t("ui.payload.amount_unknown", "Jumlah belum pasti")}</p>
          )}
          {bill.due ? <p className="muted">{t("ui.payload.due2", "Jatuh tempo {date}", { date: bill.due })}</p> : null}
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
      {payload.auditNote && locale === "id" ? <details><summary>{t("ui.common.details", "Lihat detail")}</summary><p className="muted">{payload.auditNote}</p></details> : null}
      {payload.costRp !== null || payload.latencyMs !== null ? (
        <p className="cost-pill tabular">
          {payload.costRp !== null
            ? t("ui.payload.cost", "Biaya {value}", { value: payload.costRp === 0 ? t("ui.payload.cost_example", "Rp0 (contoh)") : formatRupiah(payload.costRp) })
            : null}
          {payload.costRp !== null && payload.latencyMs !== null ? " · " : null}
          {payload.latencyMs !== null
            ? t("ui.payload.seconds", "{value} detik", { value: (payload.latencyMs / 1000).toFixed(1) })
            : null}
        </p>
      ) : null}
    </div>
  );
}
