import { useEffect, useRef, useState } from "react";
import { getModelSettings, type Bootstrap, type ChatMessage } from "../api/client";
import { sendChatWithPayload, type DemoPayload } from "../api/demo";
import { requiredAgentName, resolveSenderName } from "../state/names";
import { localEcho } from "../state/chat";
import { ChatCard } from "../components/ChatCard";
import { DemoPayloadView } from "../components/DemoPayload";

const INTENT_CHIPS = [
  "Bandingkan harga TWS Sony WF-1000XM5",
  "Cek & siapkan bayar tagihan PLN/PDAM",
  "Lihat cara kerja keamanan & audit",
];

const PROGRESS_STEPS = [
  "Menghubungi Puspa…",
  "Membaca permintaanmu…",
  "Menyiapkan bukti dan langkah…",
];

type Mode = "unknown" | "demo" | "byok";

interface Item {
  message: ChatMessage;
  payload?: DemoPayload;
}

export function ChatScreen({ bootstrap }: { bootstrap: Bootstrap }) {
  const [items, setItems] = useState<Item[]>(() =>
    (bootstrap.messages ?? []).map((message) => ({ message })),
  );
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState(bootstrap.shared_text ?? "");
  const [progress, setProgress] = useState(0);
  const extra = bootstrap as Bootstrap & {
    demo_mode?: boolean;
    demo?: boolean;
    has_byok_key?: boolean;
  };
  const [mode, setMode] = useState<Mode>(
    extra.demo_mode || extra.demo ? "demo" : extra.has_byok_key ? "byok" : "unknown",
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
      <h1>Beranda</h1>
      {mode === "demo" ? (
        <section className="demo-banner" aria-label="Mode demo">
          <strong>Showcase Simulasi (Tanpa API Key)</strong>
          <p>
            Ini showcase bersama untuk mencoba alurnya: data diberi label simulasi dan
            tidak ada pembayaran nyata. Jangan masukkan API key asli atau data pribadi
            di sini, dan server showcase menolak menyimpan key. PuspaBot yang
            sebenarnya adalah Private Instance milikmu sendiri.
          </p>
          <a className="button-primary" href="/settings#byok">
            Cara Deploy Instance Sendiri
          </a>
        </section>
      ) : null}

      <div className="intent-chips" aria-label="Mulai cepat">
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
          <a href="/demo/start">Kembali ke Public Showcase</a>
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
          {sending ? "Mengirim…" : "Kirim"}
        </button>
      </form>
    </div>
  );
}
