import { useEffect, useRef, useState } from "react";
import { getModelSettings, type Bootstrap, type ChatMessage } from "../api/client";
import { sendChatWithPayload, type DemoPayload } from "../api/demo";
import { requiredAgentName, resolveSenderName } from "../state/names";
import { localEcho } from "../state/chat";
import { ChatCard } from "../components/ChatCard";
import { DemoPayloadView } from "../components/DemoPayload";
import { translate, useLanguage } from "../state/language";

const INTENT_CHIPS = [
  translate("ui.chat.chip_price", "Bandingkan harga TWS Sony WF-1000XM5"),
  translate("ui.chat.chip_bills", "Cek & siapkan bayar tagihan PLN/PDAM"),
  translate("ui.chat.chip_audit", "Lihat cara kerja keamanan & audit"),
];

const PROGRESS_STEPS = [
  translate("ui.chat.step1", "Menghubungi Puspa…"),
  translate("ui.chat.step2", "Membaca permintaanmu…"),
  translate("ui.chat.step3", "Menyiapkan bukti dan langkah…"),
];

type Mode = "unknown" | "demo" | "byok";

interface Item {
  message: ChatMessage;
  payload?: DemoPayload;
}

export function ChatScreen({ bootstrap }: { bootstrap: Bootstrap }) {
  const { t } = useLanguage();
  const [items, setItems] = useState<Item[]>(() =>
    (bootstrap.messages ?? []).map((message) => ({ message })),
  );
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState(bootstrap.shared_text ?? "");
  const [progress, setProgress] = useState(0);
  const extra = bootstrap as Bootstrap & {
    demo?: { deployment_mode?: string; enabled?: boolean; is_demo_user?: boolean };
  };
  const [mode, setMode] = useState<Mode>(
    extra.demo?.deployment_mode === "showcase" || extra.demo?.is_demo_user
      ? "demo"
      : extra.demo?.deployment_mode === "private"
        ? "byok"
        : "unknown",
  );
  const bottomRef = useRef<HTMLDivElement>(null);
  const botName = requiredAgentName(bootstrap.agents ?? []);

  useEffect(() => {
    if (mode !== "unknown") return;
    let cancelled = false;
    getModelSettings()
      .then((settings) => {
        if (!cancelled) setMode(settings.has_byok_key ? "byok" : "demo");
      })
      .catch(() => {
        // Tanpa sesi/key yang terbaca, anggap demo: banner jujur
        // lebih baik daripada UI yang terlihat sudah terhubung.
        if (!cancelled) setMode("demo");
      });
    return () => {
      cancelled = true;
    };
  }, [mode]);

  useEffect(() => {
    if (!sending) return;
    setProgress(0);
    const timer = setInterval(
      () => setProgress((p) => Math.min(p + 1, PROGRESS_STEPS.length - 1)),
      900,
    );
    return () => clearInterval(timer);
  }, [sending]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items.length]);

  async function sendText(text: string) {
    if (!text || sending) return;
    setItems((prev) => [...prev, { message: localEcho(text) }]);
    setSending(true);
    setError(null);
    try {
      const { payload } = await sendChatWithPayload(text);
      const replyText =
        payload.replyText ??
        (payload.prices.length > 0 || payload.bills.length > 0 || payload.approval
          ? "Ini hasilnya. Periksa kartu di bawah sebelum menyetujui apa pun."
          : "Pesan diterima. Balasan model belum tersedia di server ini — di Public Showcase memang tidak ada model asli — deploy Private Instance sendiri untuk BYOK, atau tetap di showcase untuk melihat alurnya.");
      const reply: ChatMessage = {
        sender: "puspa",
        text: replyText,
        created_at: Date.now() / 1000,
      };
      setItems((prev) => [...prev, { message: reply, payload }]);
      if (payload.simulated) setMode((m) => (m === "byok" ? m : "demo"));
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Pesan gagal terkirim. Periksa jaringan, lalu coba lagi.",
      );
    } finally {
      setSending(false);
    }
  }

  async function onSend(event: React.FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || sending) return;
    setDraft("");
    await sendText(text);
  }

  return (
    <div className="beranda">
      <h1>{t("ui.nav.home", "Beranda")}</h1>
      {mode === "demo" ? (
        <section className="demo-banner" aria-label={t("ui.chat.demo_mode", "Mode demo")}>
          <strong>{t("ui.chat.showcase_title", "Contoh saja")}</strong>
          <p>
            Contoh saja. Jangan masukkan data pribadi.
          </p>
          <a className="button-primary" href="/settings#byok">{t("ui.chat.deploy_own", "Pakai punya sendiri")}</a>
        </section>
      ) : null}

      <div className="intent-chips" aria-label={t("ui.chat.quick_start", "Mulai cepat")}>
        {INTENT_CHIPS.map((chip) => (
          <button
            key={chip}
            type="button"
            className="chip"
            disabled={sending}
            onClick={() => void sendText(chip)}
          >
            {chip}
          </button>
        ))}
      </div>

      <div className="chat-thread" aria-live="polite">
        {items.length === 0 ? (
          <p className="muted">
            Halo, saya {botName}. Minta saya membandingkan harga atau menyiapkan tagihan —
            pembayaran selalu menunggu persetujuanmu.
          </p>
        ) : (
          items.map(({ message: m, payload }, i) => {
            const isUser = m.sender === "users";
            return (
              <div key={`${m.created_at}-${i}`} className={isUser ? "bubble bubble-user" : "bubble bubble-agent"}>
                {!isUser ? (
                  <p className="bubble-name">{resolveSenderName(m.sender, { botName })}</p>
                ) : null}
                <p>{m.text}</p>
                {m.card ? (
                  <ChatCard card={m.card} onPickOption={(option) => void sendText(option.label)} />
                ) : null}
                {payload ? (
                  <>
                    {payload.steps.length > 0 ? (
                      <ol className="step-list">
                        {payload.steps.map((step, s) => (
                          <li key={s}>{step}</li>
                        ))}
                      </ol>
                    ) : null}
                    <DemoPayloadView payload={payload} />
                  </>
                ) : null}
              </div>
            );
          })
        )}
        {sending ? (
          <p className="progress-status" role="status">
            <span className="progress-dot" aria-hidden="true" /> {PROGRESS_STEPS[progress]}
          </p>
        ) : null}
        <div ref={bottomRef} />
      </div>

      {error ? (
        <p role="alert" className="error">
          {error}{" "}
          <a href="/demo/start">{t("ui.chat.back_showcase", "Kembali ke Public Showcase")}</a>
        </p>
      ) : null}

      <form onSubmit={onSend} className="composer">
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={`Tulis pesan ke ${botName}...`}
          aria-label={`Pesan ke ${botName}`}
          disabled={sending}
        />
        <button
          type="submit"
          className="button-primary"
          disabled={sending || draft.trim().length === 0}
        >
          {sending ? t("ui.chat.sending", "Mengirim…") : t("ui.chat.send", "Kirim")}
        </button>
      </form>
    </div>
  );
}
