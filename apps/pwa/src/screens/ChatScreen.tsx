import { useEffect, useRef, useState } from "react";
import { getModelSettings, type Bootstrap, type ChatMessage } from "../api/client";
import {
  parseDemoPayload,
  sendChatWithPayload,
  type DemoPayload,
  type OptionAnswer,
} from "../api/demo";
import { requiredAgentName, resolveSenderName } from "../state/names";
import { localEcho } from "../state/chat";
import { ChatCard } from "../components/ChatCard";
import { ChatWidget } from "../components/ChatWidget";
import { MarkdownText } from "../components/MarkdownText";
import { DemoPayloadView } from "../components/DemoPayload";
import { translate, useLanguage } from "../state/language";

function intentChips() {
  return [
    { id: "price_compare", label: translate("ui.chat.chip_price_full", "Bandingkan harga TWS Sony WF-1000XM5") },
    { id: "bill_check", label: translate("ui.chat.chip_bills_full", "Cek dan siapkan bayar tagihan PLN/PDAM") },
    { id: "safe_history", label: translate("ui.chat.chip_safety_full", "Lihat cara Puspa menjaga kamu") },
  ];
}
export function promptForIntent(intent: string | null): string {
  const chip = intentChips().find((c) => c.id === intent);
  return chip ? chip.label : "";
}
function progressSteps() {
  return [translate("ui.chat.step1", "Membaca pesan…")];
}
/** Server demo welcome/replay lines are stored in Indonesian;
 * render the known ones in the chosen language, plain and short. */
export function localizeServerLine(text: string): string {
  if (
    text.startsWith("Halo, saya Puspa. Kamu masuk Mode Demo") ||
    text.startsWith("Hi, I am Puspa. You are in the example showcase") ||
    text.startsWith("Halo, saya Puspa. Pasang API key") ||
    text.startsWith("Hi, I am Puspa. Add a Groq") ||
    text.startsWith("Halo, saya Puspa. Halaman publik ini") ||
    text.startsWith("Hi, I am Puspa. This public page")
  )
    return translate(
      "ui.chat.welcome_demo",
      "Halo, saya Puspa. Pasang API key Groq, OpenRouter, atau custom di Pengaturan, lalu chat memakai model asli.",
    );
  if (
    text.startsWith("Belum ada API key.") ||
    text.startsWith("No API key yet.") ||
    text.startsWith("Saya belum bisa menjawab pakai model AI") ||
    text.startsWith("I cannot answer with an AI model yet")
  )
    return translate(
      "ui.chat.no_key_reply",
      "Belum ada API key. Pasang API key Groq, OpenRouter, atau custom di Pengaturan. Key hanya dipakai sesi ini dan tidak ditampilkan lagi.",
    );
  if (
    text.includes("alur simulasi") ||
    text.includes("data simulasi") ||
    text.includes("example data") ||
    text.includes("example flows")
  )
    return translate("ui.chat.reply_demo", "Fitur ini belum tersedia. Uang tidak bergerak.");
  return text;
}

type Mode = "unknown" | "demo" | "byok";

interface Item {
  message: ChatMessage;
  payload?: DemoPayload;
}

/** Pesan riwayat persisten membawa meta tambahan dari server. */
export type HistoryMessage = ChatMessage & {
  id?: string;
  persisted?: boolean;
  option?: { id: string; question?: string };
};

/** Jawaban tercatat untuk kartu options di indeks ini, dari pesan
 * user sesudahnya yang meta option-nya menunjuk pertanyaan yang
 * sama. Kartu berpertanyaan sama dijawab berurutan: kartu ke-n
 * mengambil jawaban ke-n. Tanpa ini kartu lama aktif lagi sesudah
 * reload/restart dan bisa dijawab ulang. */
export function recordedPick(
  messages: HistoryMessage[],
  cardIndex: number,
): string | undefined {
  const card = messages[cardIndex]?.card;
  if (!card || card.kind !== "options") return undefined;
  const earlierSame = messages
    .slice(0, cardIndex)
    .filter((m) => m.card?.kind === "options" && m.card.question === card.question)
    .length;
  const answers = messages
    .map((m, index) => ({ m, index }))
    .filter(
      ({ m }) => m.sender === "users" && m.option?.question === card.question,
    );
  const mine = answers[earlierSame];
  return mine && mine.index > cardIndex ? mine.m.text : undefined;
}

export function ChatScreen({ bootstrap }: { bootstrap: Bootstrap }) {
  const { t, locale } = useLanguage();
  const [items, setItems] = useState<Item[]>(() =>
    (bootstrap.messages ?? []).map((message) => {
      // Kartu file/approval dari riwayat persisten tampil lagi
      // sesudah reload, bukan hanya di respons kirim.
      const payload = parseDemoPayload({ message, reply: message });
      return payload.generatedFiles.length > 0 || payload.approval || payload.card || payload.widget
        ? { message, payload }
        : { message };
    }),
  );
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState(
    () => bootstrap.shared_text ?? new URLSearchParams(window.location.search).get("prompt") ?? "",
  );
  const [draftTouched, setDraftTouched] = useState(false);
  // Intent dari URL (?intent=) hanya untuk draft prefill yang belum
  // disentuh, sekali kirim. Pesan berikutnya — termasuk jawaban
  // kartu "Lainnya" — tidak boleh mewarisinya: teksnya sendiri
  // yang di-routing server.
  const [prefillIntent, setPrefillIntent] = useState<string | undefined>(
    () => new URLSearchParams(window.location.search).get("intent") ?? undefined,
  );
  // Module CTA prefill (?intent=) in the chosen language: filled
  // once that language's catalog has loaded, and follows a switch
  // until the user edits the draft themselves.
  useEffect(() => {
    if (draftTouched || bootstrap.shared_text) return;
    const intent = new URLSearchParams(window.location.search).get("intent");
    if (intent) setDraft(promptForIntent(intent));
  }, [locale, draftTouched, bootstrap.shared_text]);
  const [progressLabel, setProgressLabel] = useState<string | null>(null);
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
    if (sending) setProgressLabel(progressSteps()[0]);
    else setProgressLabel(null);
  }, [sending]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items.length]);

  async function sendText(text: string, intentId?: string, option?: OptionAnswer) {
    if (!text || sending) return;
    setPrefillIntent(undefined);
    setItems((prev) => [
      ...prev,
      {
        message: {
          ...localEcho(text),
          ...(option ? { option } : {}),
        } as HistoryMessage,
      },
    ]);
    setSending(true);
    setError(null);
    try {
      const { payload } = await sendChatWithPayload(text, intentId, setProgressLabel, option);
      const replyText = payload.replyText
        ? localizeServerLine(payload.replyText)
        : payload.prices.length > 0 || payload.bills.length > 0 || payload.approval
          ? t("ui.chat.reply_result", "Ini hasilnya. Periksa kartu di bawah sebelum menyetujui.")
          : t("ui.chat.reply_no_model", "Pesan diterima. Jawaban AI belum tersedia di sini.");
      const reply: ChatMessage = {
        sender: "puspa",
        text: replyText,
        created_at: Date.now() / 1000,
      };
      setItems((prev) => [...prev, { message: reply, payload }]);
      if (payload.simulated) setMode((m) => (m === "byok" ? m : "demo"));
    } catch (err) {
      setError(t("ui.chat.failed", "Gagal mengirim. Coba lagi."));
    } finally {
      setSending(false);
    }
  }

  async function onSend(event: React.FormEvent) {
    event.preventDefault();
    const text = draft.trim();
    if (!text || sending) return;
    setDraft("");
    // Draft prefill yang belum diedit membawa intent URL-nya;
    // teks yang user ketik/edit sendiri di-routing dari isinya.
    await sendText(text, draftTouched ? undefined : prefillIntent);
  }

  return (
    <div className="beranda">
      <h1>{t("ui.nav.home", "Beranda")}</h1>
      {mode === "demo" ? (
        <section className="demo-banner" aria-label={t("ui.chat.demo_mode", "Mode demo")}>
          <strong>{t("ui.chat.showcase_title", "Belum tersedia")}</strong>
          <p>{t("ui.chat.banner_body", "Belum tersedia. Jangan masukkan data pribadi.")}</p>
        </section>
      ) : null}

      {mode === "demo" ? (
        <div className="intent-chips" aria-label={t("ui.chat.quick_start", "Mulai cepat")}>
          {intentChips().map((chip) => (
            <button key={chip.id} type="button" className="chip" disabled={sending} onClick={() => void sendText(chip.label, chip.id)}>
              {chip.label}
            </button>
          ))}
        </div>
      ) : null}

      <div className="chat-thread" aria-live="polite">
        {items.length === 0 ? (
          <p className="muted">{t("ui.chat.welcome", "Halo, saya {bot}.", { bot: botName })}</p>
        ) : (
          items.map(({ message: m, payload }, i) => {
            const isUser = m.sender === "users";
            return (
              <div key={`${m.created_at}-${i}`} className={isUser ? "bubble bubble-user" : "bubble bubble-agent"}>
                {!isUser ? (
                  <p className="bubble-name">{resolveSenderName(m.sender, { botName })}</p>
                ) : null}
                {m.sender === "users" ? <p>{m.text}</p> : <MarkdownText text={localizeServerLine(m.text)} />}
                {m.card ? (
                  <ChatCard
                    card={m.card}
                    pickedLabel={recordedPick(
                      items.map((item) => item.message as HistoryMessage),
                      i,
                    )}
                    onPickOption={(option) =>
                      void sendText(option.label, undefined, {
                        id: option.id,
                        question: m.card?.kind === "options" ? m.card.question : "",
                      })
                    }
                  />
                ) : null}
                {payload?.card && !m.card ? (
                  <ChatCard
                    card={payload.card}
                    onPickOption={(option) =>
                      void sendText(option.label, undefined, {
                        id: option.id,
                        question:
                          payload.card?.kind === "options" ? payload.card.question : "",
                      })
                    }
                  />
                ) : null}
                {payload?.widget ? <ChatWidget widget={payload.widget} /> : null}
                {payload ? (
                  <>
                    {payload.steps.length > 0 && locale === "id" ? (
                      <ol className="step-list">
                        {payload.steps.map((step, s) => (
                          <li key={s}>{step}</li>
                        ))}
                      </ol>
                    ) : null}
                    {payload.brain ? (
                      <p className="muted brain-route">
                        {payload.brain.depth === "deep"
                          ? t("ui.chat.brain_deep", "Proses deep: pecah masalah, semua sisi, kritik, perbaiki.")
                          : payload.brain.depth === "long"
                            ? t("ui.chat.brain_long", "Proses panjang: rencana, kerjakan, cek hasil.")
                            : t("ui.chat.brain_short", "Proses pendek: jawab langsung.")}
                      </p>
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
            <span className="progress-dot" aria-hidden="true" /> {progressLabel ?? progressSteps()[0]}
          </p>
        ) : null}
        <div ref={bottomRef} />
      </div>

      {error ? (
        <p role="alert" className="error">
          {error}
          {mode === "demo" ? <>{" "}<a href="/demo/start">{t("ui.chat.back_example", "Kembali ke contoh")}</a></> : null}
        </p>
      ) : null}

      <form onSubmit={onSend} className="composer">
        <input
          value={draft}
          onChange={(e) => {
            setDraftTouched(true);
            setDraft(e.target.value);
          }}
          placeholder={t("ui.chat.input_placeholder", "Tulis pesan ke {bot}…", { bot: botName })}
          aria-label={t("ui.chat.message_label", "Pesan ke {bot}", { bot: botName })}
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
