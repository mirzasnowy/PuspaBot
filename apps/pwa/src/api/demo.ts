/**
 * Kontrak demo/BYOK/audit untuk shell 5 tab.
 *
 * Backend demo (PUSPA_DEMO_MODE=1):
 * - GET/POST /demo/start membuat sesi demo lalu ke /chat.
 * - POST /api/chat membalas model BYOK asli, atau balasan jujur
 *   tanpa key, plus payload nyata; harga/tagihan belum tersedia.
 * - Approval exact-content: POST /api/persetujuan/<id>.
 * - Audit: verifikasi rantai hash + uji tamper.
 *
 * Bentuk payload dibaca longgar (beberapa nama field diterima)
 * supaya UI tidak rapuh terhadap detail backend, tapi label
 * simulasi tidak pernah disembunyikan.
 */
import { ApiError, type ApprovalRequest, type ChatCard, type ChatMessage, type ChatWidget } from "./client";
import { currentLocale, translate } from "../state/language";

/** Plain approval summary for a machine action, in the UI language. */
export function approvalSummary(action: unknown): string | undefined {
  if (action === "siapkan_pembelian")
    return translate("ui.approval.action_purchase", "Aksi: siapkan pembelian");
  if (action === "siapkan_pembayaran_tagihan")
    return translate("ui.approval.action_bill_payment", "Aksi: siapkan pembayaran tagihan");
  return undefined;
}

export interface PriceItem {
  source: string;
  title?: string;
  seller?: string;
  variant?: string;
  condition?: string;
  price_rp: number | null;
  total_rp: number | null;
  shipping_rp: number | null;
  url?: string;
  captured_at?: string;
  verdict?: string;
  note?: string;
}

export interface BillItem {
  name: string;
  masked_id?: string;
  amount_rp: number | null;
  due?: string;
  note?: string;
  anomaly?: string;
}

export interface GeneratedFile {
  id: string;
  filename: string;
  mime_type?: string;
  size_bytes: number | null;
  download_url: string;
}

export interface DemoPayload {
  simulated: boolean;
  replyText: string | null;
  steps: string[];
  prices: PriceItem[];
  bills: BillItem[];
  approval: ApprovalRequest | null;
  generatedFiles: GeneratedFile[];
  card: ChatCard | null;
  widget: ChatWidget | null;
  costRp: number | null;
  latencyMs: number | null;
  auditNote: string | null;
  brain: { kind: string; depth: string; steps: string[] } | null;
}

type Rec = Record<string, unknown>;

function rec(value: unknown): Rec {
  return value && typeof value === "object" ? (value as Rec) : {};
}
function str(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value : undefined;
}
function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
function arr(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function positiveNum(value: unknown): number | null {
  const n = num(value);
  return n !== null && n > 0 ? n : null;
}
function nonNegativeNum(value: unknown): number | null {
  const n = num(value);
  return n !== null && n >= 0 ? n : null;
}
/** Only http(s) links become clickable price-card sources. */
function safeHttpUrl(value: unknown): string | undefined {
  const raw = str(value);
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    return url.protocol === "https:" || url.protocol === "http:" ? raw : undefined;
  } catch {
    return undefined;
  }
}
/** Generated files download from this origin only, never off-site. */
function safeDownloadUrl(value: unknown): string | null {
  const raw = str(value);
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\")) {
    return null;
  }
  return raw;
}

function parsePrice(raw: unknown): PriceItem | null {
  const r = rec(raw);
  const source = str(r.source) ?? str(r.marketplace) ?? str(r.store) ?? str(r.name);
  if (!source) return null;
  return {
    source,
    title: str(r.title) ?? str(r.product) ?? str(r.variant_name),
    seller: str(r.seller) ?? str(r.shop) ?? str(r.shop_name),
    variant: str(r.variant),
    condition: str(r.condition),
    price_rp: positiveNum(r.price_rp) ?? positiveNum(r.price) ?? positiveNum(r.harga_rp) ?? positiveNum(r.harga),
    total_rp: positiveNum(r.total_rp) ?? positiveNum(r.total) ?? positiveNum(r.total_price_rp),
    shipping_rp: nonNegativeNum(r.shipping_rp) ?? nonNegativeNum(r.ongkir_rp) ?? nonNegativeNum(r.shipping),
    url: safeHttpUrl(r.source_url) ?? safeHttpUrl(r.sourceUrl) ?? safeHttpUrl(r.url) ?? safeHttpUrl(r.link),
    captured_at: str(r.captured_at) ?? str(r.capturedAt) ?? str(r.fetched_at),
    verdict: str(r.verdict) ?? str(r.status),
    note: str(r.note) ?? str(r.reason) ?? str(r.excluded_reason),
  };
}

function parseBill(raw: unknown): BillItem | null {
  const r = rec(raw);
  const name = str(r.name) ?? str(r.label) ?? str(r.kind) ?? str(r.type) ?? str(r.biller);
  if (!name) return null;
  return {
    name,
    masked_id: str(r.masked_id) ?? str(r.maskedId) ?? str(r.customer_id_masked),
    amount_rp: num(r.amount_rp) ?? num(r.amount) ?? num(r.nominal_rp) ?? num(r.total_rp),
    due: str(r.due) ?? str(r.due_date) ?? str(r.jatuh_tempo),
    note: str(r.note) ?? str(r.status),
    anomaly: str(r.anomaly) ?? str(r.flag_reason) ?? str(r.warning) ?? (r.flagged === true ? translate("ui.payload.check_needed", "Perlu diperiksa") : undefined),
  };
}

function parseApproval(raw: unknown): ApprovalRequest | null {
  const r = rec(raw);
  const id = str(r.request_id) ?? str(r.id) ?? str(r.approval_id);
  if (!id) return null;
  const status = str(r.status);
  const known = ["pending", "running", "approved", "rejected", "completed", "executed", "failed", "expired"];
  const execution = rec(r.execution);
  return {
    request_id: id,
    kind: str(r.kind) ?? str(r.type) ?? "Persetujuan",
    task_id: str(r.task_id),
    // Status akhir eksekusi (completed/failed/expired) tidak boleh
    // runtuh jadi pending: kartu yang sudah dijalankan/ditolak
    // tidak boleh menampilkan tombol Setuju lagi sesudah reload.
    status: (known.includes(status ?? "") ? status : "pending") as ApprovalRequest["status"],
    execution:
      r.execution && typeof r.execution === "object"
        ? {
            executed: execution.executed === true,
            failed: execution.failed === true,
            prepared: execution.prepared === true,
            money_moved: execution.money_moved === true,
            outcome: str(execution.outcome),
            note: str(execution.note),
            // HEAD executor: result string; vault executor: result
            // objek {preview/facts/draft_id}. Keduanya dipertahankan.
            result:
              typeof execution.result === "string"
                ? execution.result
                : (rec(execution.result) as Record<string, unknown>),
          }
        : null,
    // Known demo actions render in the UI language even when the
    // stored card was created in the other one.
    summary:
      str(rec(r.content).summary) ??
      approvalSummary(rec(r.content).action) ??
      str(r.summary) ??
      str(r.description) ??
      str(r.payload_text),
    amount_rp: num(r.amount_rp) ?? num(r.amount) ?? num(r.nominal_rp),
    target: str(r.target) ?? str(r.recipient) ?? str(r.destination),
    content_hash: str(r.content_hash) ?? str(r.hash) ?? str(r.payload_hash),
  };
}

function parseGeneratedFile(raw: unknown): GeneratedFile | null {
  const r = rec(raw);
  const id = str(r.id);
  const filename = str(r.filename);
  const downloadUrl = safeDownloadUrl(r.download_url);
  if (!id || !filename || !downloadUrl) return null;
  return {
    id,
    filename,
    mime_type: str(r.mime_type),
    size_bytes: nonNegativeNum(r.size_bytes),
    download_url: downloadUrl,
  };
}


function parseOptionsCard(raw: unknown): ChatCard | null {
  const r = rec(raw);
  if (r.kind !== "options") return null;
  const question = str(r.question);
  const options = arr(r.options)
    .map((o) => { const x = rec(o); const id = str(x.id); const label = str(x.label);
      return id && label ? { id, label, detail: str(x.detail) } : null; })
    .filter((o): o is { id: string; label: string; detail: string | undefined } => o !== null);
  if (!question || options.length < 2) return null;
  return { kind: "options", question, options } as ChatCard;
}

/** Baca payload demo dari respons POST /api/chat (field di mana pun). */
export function parseDemoPayload(response: unknown): DemoPayload {
  const root = rec(response);
  const message = rec(root.message);
  const reply = rec(root.reply ?? root.answer ?? root.assistant_message ?? root.assistant);
  const payload = rec(root.payload ?? root.demo ?? message.payload ?? reply.payload);
  const merged: Rec = { ...payload, ...root, ...reply };
  const data = rec(root.data ?? payload.data);
  const prices = arr(
    merged.prices ??
      merged.price_items ??
      merged.price_cards ??
      merged.offers ??
      data.offers ??
      data.prices ??
      payload.prices,
  )
    .map(parsePrice)
    .filter((p): p is PriceItem => p !== null)
    .filter(
      (p, i, all) =>
        all.findIndex(
          (q) => q.source === p.source && q.url === p.url && q.title === p.title,
        ) === i,
    )
    .sort((a, b) => {
      const av = a.total_rp ?? a.price_rp;
      const bv = b.total_rp ?? b.price_rp;
      if (av === null) return bv === null ? 0 : 1;
      if (bv === null) return -1;
      return av - bv;
    });
  const generatedFiles = arr(
    merged.generated_files ?? reply.generated_files ?? message.generated_files,
  )
    .map(parseGeneratedFile)
    .filter((f): f is GeneratedFile => f !== null);
  const bills = arr(merged.bills ?? merged.bill_items ?? merged.tagihan ?? data.bills)
    .map(parseBill)
    .filter((b): b is BillItem => b !== null);
  const steps = arr(merged.steps ?? merged.progress ?? merged.tool_steps)
    .map((s) => (typeof s === "string" ? s : str(rec(s).label) ?? str(rec(s).text)))
    .filter((s): s is string => Boolean(s));
  const replyText =
    str(reply.text) ??
    str(root.reply_text) ??
    str(root.answer_text) ??
    (str(message.sender) && message.sender !== "users" ? str(message.text) : undefined) ??
    null;
  return {
    simulated:
      merged.simulated === true || payload.simulated === true || message.simulated === true,
    replyText,
    steps,
    prices,
    bills,
    approval: parseApproval(merged.approval ?? payload.approval),
    generatedFiles,
    card: parseOptionsCard(merged.card ?? reply.card ?? message.card)
      ?? ((merged.card ?? reply.card ?? message.card ?? null) as ChatCard | null),
    widget: (merged.widget ?? reply.widget ?? message.widget ?? null) as ChatWidget | null,
    costRp: num(merged.cost_rp) ?? num(merged.cost) ?? num(rec(merged.usage).cost_rp),
    latencyMs: num(merged.latency_ms) ?? num(merged.latency) ?? num(merged.duration_ms),
    auditNote: str(merged.audit_note) ?? str(merged.audit) ?? null,
    brain: (() => {
      const b = rec(merged.brain);
      const depth = str(b.depth);
      return depth ? { kind: str(b.kind) ?? depth, depth,
        steps: arr(b.steps).filter((x): x is string => typeof x === "string") } : null;
    })(),
  };
}

export interface ChatSendResult {
  userMessage: ChatMessage | null;
  payload: DemoPayload;
}

const STATUS_ID: Record<string, string> = {
  diterima: "Membaca pesan…", mikir_pendek: "Menjawab langsung…",
  mikir_panjang: "Membuat rencana…", mikir_deep: "Mikir mendalam…", kritik: "Mengkritik jawaban sendiri…", mengerjakan: "Mengerjakan…",
  memanggil_model: "Mengerjakan…", memeriksa: "Mengecek data asli…",
  cek_ulang: "Mengecek hasil…", menunggu_izin: "Menunggu izinmu",
  selesai: "Selesai", gagal: "Gagal. Coba lagi.",
};
const STATUS_EN: Record<string, string> = {
  diterima: "Reading your message…", mikir_pendek: "Answering directly…",
  mikir_panjang: "Making a plan…", mikir_deep: "Thinking deeply…", kritik: "Critiquing my own answer…", mengerjakan: "Working on it…",
  memanggil_model: "Working on it…", memeriksa: "Checking real data…",
  cek_ulang: "Checking the result…", menunggu_izin: "Waiting for your permission",
  selesai: "Done", gagal: "Failed. Try again.",
};
export function statusLabel(step: string): string {
  return (currentLocale() === "en" ? STATUS_EN : STATUS_ID)[step] ?? step;
}

/** Jawaban kartu pilihan: id "other" = input bebas "Lainnya". */
export interface OptionAnswer {
  id: string;
  question: string;
}

/** Kirim chat lewat stream: status mikir asli dari server, bukan timer.
 * Jawaban kartu (option) dikirim sebagai marker eksplisit supaya
 * server me-routing teks jawabannya sendiri, bukan intent chip/URL
 * yang basi. */
export async function sendChatWithPayload(
  text: string, intentId?: string, onStatus?: (label: string) => void,
  option?: OptionAnswer,
): Promise<ChatSendResult> {
  let streamStarted = false;
  try {
    const http = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text, intent: intentId ?? "", locale: currentLocale(),
        option_id: option?.id ?? "", option_question: option?.question ?? "",
      }),
      credentials: "same-origin",
    });
    if (http.ok && http.body) {
      streamStarted = true;
      const reader = http.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let final: Rec | null = null;
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          const event = JSON.parse(line.slice(6)) as Rec;
          if (event.type === "status" && typeof event.step === "string")
            onStatus?.(statusLabel(event.step));
          if (event.type === "final") final = event;
          if (event.type === "error") throw new Error(str(event.error) ?? "Chat gagal.");
        }
      }
      if (final) {
        const message = rec(final.message);
        return {
          userMessage: str(message.text) && message.sender === "users"
            ? (final.message as ChatMessage) : null,
          payload: parseDemoPayload(final),
        };
      }
    }
  } catch (err) {
    // Stream sudah mulai = pesan mungkin sudah tersimpan di server.
    // Jangan kirim ulang lewat chat biasa, nanti pesan jadi ganda.
    if (streamStarted) throw err;
  }
  if (streamStarted) throw new Error("Chat gagal. Coba lagi.");

  const http = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      text, locale: currentLocale(),
      ...(intentId ? { intent: intentId } : {}),
      ...(option ? { option_id: option.id, option_question: option.question } : {}),
    }),
    credentials: "same-origin",
  });
  const response = (await http.json().catch(() => ({}))) as Rec;
  if (!http.ok) {
    throw new ApiError(
      http.status,
      str(response.error) ??
        (http.status === 401
          ? "Sesi belum masuk. Fitur ini belum tersedia di sini. Masuk di Puspa punyamu."
          : `Pesan gagal terkirim (${http.status}). Coba lagi.`),
    );
  }
  const message = rec(response.message);
  const userMessage =
    str(message.text) && message.sender === "users"
      ? (response.message as ChatMessage)
      : null;
  return { userMessage, payload: parseDemoPayload(response) };
}

export type ConnectionState = "idle" | "testing" | "success" | "invalid" | "timeout" | "error";

export interface ConnectionResult {
  state: Exclude<ConnectionState, "idle" | "testing">;
  message: string;
}

async function postJsonRaw(path: string, body: unknown, timeoutMs: number): Promise<Rec> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "same-origin",
      signal: controller.signal,
    });
    const data = (await response.json().catch(() => ({}))) as Rec;
    if (!response.ok) throw new ApiError(response.status, str(data.error) ?? str(data.detail) ?? "");
    return data;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Uji koneksi BYOK. Key dikirim sekali ke server untuk diuji,
 * tidak disimpan di browser dan tidak pernah ditampilkan lagi.
 */
export async function testByokConnection(input: {
  provider: string;
  base_url: string;
  model: string;
  api_format?: string;
  key: string;
}): Promise<ConnectionResult> {
  const paths = ["/api/model-settings/test-connection", "/api/model-settings/test"];
  let lastError: unknown = null;
  for (const path of paths) {
    try {
      const data = await postJsonRaw(path, input, 20000);
      if (data.ok === false) {
        return {
          state: "invalid",
          message:
            str(data.error) ??
            "Koneksi ditolak provider. Periksa lagi API key, model, dan base URL.",
        };
      }
      return {
        state: "success",
        message: str(data.message) ?? "Koneksi berhasil. Model siap dipakai.",
      };
    } catch (err) {
      lastError = err;
      if (err instanceof ApiError && err.status === 404) continue;
      break;
    }
  }
  if (lastError instanceof DOMException && lastError.name === "AbortError") {
    return {
      state: "timeout",
      message: "Provider tidak menjawab dalam 20 detik. Coba lagi, atau pakai Puspa punyamu.",
    };
  }
  if (lastError instanceof ApiError) {
    if (lastError.status === 401 || lastError.status === 403) {
      return {
        state: "invalid",
        message: "API key ditolak provider (401/403). Periksa key-nya, atau pakai Puspa punyamu.",
      };
    }
    if (lastError.status === 429) {
      return {
        state: "error",
        message: "Provider membatasi permintaan (429). Tunggu sebentar, atau pakai Puspa punyamu.",
      };
    }
    if (lastError.status === 404) {
      return {
        state: "error",
        message:
          "Endpoint uji koneksi belum tersedia di server ini. Key belum teruji — kamu tetap bisa pakai Puspa punyamu.",
      };
    }
    return {
      state: "error",
      message: `Uji koneksi gagal (${lastError.status}). ${lastError.message || "Coba lagi, atau pakai Puspa punyamu."}`,
    };
  }
  return {
    state: "error",
    message: "Tidak bisa menghubungi server untuk uji koneksi. Periksa jaringan, atau pakai Puspa punyamu.",
  };
}

export interface AuditResult {
  ok: boolean;
  message: string;
  entries: number | null;
}

function auditMessage(data: Rec): AuditResult {
  const valid = data.valid ?? data.ok ?? data.verified ?? data.chain_valid;
  const entries =
    num(data.entries) ?? num(data.count) ?? num(data.total) ?? num(data.ledger_entries);
  // Plain result in the UI language; technical detail stays behind
  // "See details", never in this line.
  return {
    ok: valid === true,
    entries,
    message:
      valid === true
        ? translate("ui.audit.result_ok", "Riwayat aman. Tidak ada yang berubah.")
        : translate("ui.audit.result_changed", "Riwayat berubah. Buka detail untuk memeriksa."),
  };
}

/** Verifikasi rantai hash audit di server. */
export async function verifyAuditChain(): Promise<AuditResult> {
  try {
    const response = await fetch(`/api/audit/verify?locale=${currentLocale()}`, {
      credentials: "same-origin",
    });
    const data = (await response.json().catch(() => ({}))) as Rec;
    if (!response.ok) {
      return {
        ok: false,
        entries: null,
        message:
          response.status === 404
            ? translate("ui.audit.unavailable", "Cek ini belum tersedia di sini.")
            : translate("ui.audit.result_failed", "Cek riwayat gagal. Coba lagi nanti."),
      };
    }
    return auditMessage(data);
  } catch {
    return {
      ok: false,
      entries: null,
      message: translate("ui.audit.result_failed", "Cek riwayat gagal. Coba lagi nanti."),
    };
  }
}

/** Uji tamper: server mengubah salinan entri dan harus menolaknya. */
export async function runTamperTest(): Promise<AuditResult> {
  for (const path of ["/api/demo/audit/tamper-test", "/api/audit/tamper-test", "/api/audit/tamper"]) {
    try {
      const data = await postJsonRaw(`${path}?locale=${currentLocale()}`, { locale: currentLocale() }, 20000);
      const detected =
        data.detected ??
        data.tamper_detected ??
        (data.valid_after_tamper_on_copy === false
          ? true
          : Array.isArray(data.broken) && data.broken.length > 0
            ? true
            : data.ok);
      return {
        ok: detected === true,
        entries: num(data.entries) ?? num(data.count),
        message:
          detected === true
            ? translate("ui.audit.test_ok", "Tes lolos. Perubahan pada salinan ketahuan. Riwayat aslimu aman.")
            : translate("ui.audit.test_changed", "Tes belum membuktikan apa-apa. Coba lagi nanti."),
      };
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) continue;
      return {
        ok: false,
        entries: null,
        message: translate("ui.audit.test_failed", "Tes gagal dijalankan. Coba lagi nanti."),
      };
    }
  }
  return {
    ok: false,
    entries: null,
    message: translate("ui.audit.unavailable", "Cek ini belum tersedia di sini."),
  };
}

/** Putuskan kartu persetujuan: demo lewat endpoint demo, selain itu jalur biasa. */
export async function decideApprovalCard(
  requestId: string,
  approve: boolean,
  simulated: boolean,
  contentHash = "",
): Promise<{ status: ApprovalRequest["status"]; execution?: ApprovalRequest["execution"] }> {
  if (simulated) {
    const data = await postJsonRaw(
      `/api/demo/approvals/${encodeURIComponent(requestId)}/decide`,
      { approve, content_hash: contentHash },
      20000,
    );
    const card = parseApproval(data.approval);
    return {
      status: card?.status ?? (data.status === "rejected" ? "rejected" : "approved"),
      execution: card?.execution,
    };
  }
  const { decideApproval } = await import("./client");
  const result = await decideApproval(requestId, approve, fetch, contentHash);
  return { status: result.status, execution: result.approval?.execution };
}
