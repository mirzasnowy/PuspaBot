import { useEffect, useState } from "react";
import { getModelSettings, saveByokKey, saveModelSettings } from "../api/client";
import { testByokConnection, type ConnectionState } from "../api/demo";
import type { DeploymentGate } from "../api/bootstrap";
import { translate, useLanguage } from "../state/language";

const PROVIDERS: { id: string; label: string; baseUrl: string; model: string }[] = [
  { id: "openrouter", label: "OpenRouter", baseUrl: "https://openrouter.ai/api/v1", model: "" },
  { id: "openai", label: "OpenAI", baseUrl: "https://api.openai.com/v1", model: "" },
  { id: "anthropic", label: "Anthropic", baseUrl: "https://api.anthropic.com/v1", model: "" },
  { id: "gemini", label: "Gemini", baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai", model: "" },
  { id: "groq", label: "Groq", baseUrl: "https://api.groq.com/openai/v1", model: "" },
  { id: "deepseek", label: "DeepSeek", baseUrl: "https://api.deepseek.com/v1", model: "" },
  { id: "ollama", label: "Ollama", baseUrl: "http://localhost:11434/v1", model: "llama3.1" },
  { id: "custom", label: "Custom", baseUrl: "", model: "" },
];

function stateLabel(state: ConnectionState): string {
  return translate(`ui.ai.state_${state}`, state);
}

/**
 * BYOK: provider grid + base URL + model + key + uji koneksi.
 * Key hanya dikirim ke server (vault), tidak disimpan di browser,
 * dan tidak pernah ditampilkan lagi setelah disimpan.
 */
export function ByokPanel({ gate = "unknown" }: { gate?: DeploymentGate }) {
  const { t, locale } = useLanguage();
  const [provider, setProvider] = useState("openrouter");
  const [baseUrl, setBaseUrl] = useState(PROVIDERS[0].baseUrl);
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [hasKey, setHasKey] = useState(false);
  const [state, setState] = useState<ConnectionState>("idle");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    // Deny-by-default: tanpa gate private eksplisit form tidak mount
    // dan settings key tidak diambil sama sekali (tidak ada race
    // form tampil lalu hilang di showcase).
    if (gate !== "private") return;
    let cancelled = false;
    getModelSettings()
      .then((settings) => {
        if (cancelled) return;
        setHasKey(settings.has_byok_key);
        if (settings.provider) setProvider(settings.provider);
        if (settings.base_url) setBaseUrl(settings.base_url);
        if (settings.model) setModel(settings.model);
      })
      .catch(() => {
        // Belum masuk / server belum siap: panel tetap bisa diisi,
        // error jujur muncul saat uji/simpan.
      });
    return () => {
      cancelled = true;
    };
  }, [gate]);

  function pickProvider(id: string) {
    setProvider(id);
    const preset = PROVIDERS.find((p) => p.id === id);
    if (preset) {
      setBaseUrl(preset.baseUrl);
      if (preset.model) setModel(preset.model);
    }
    setState("idle");
    setMessage("");
  }

  async function onTest() {
    if (!key.trim() && !hasKey) {
      setState("invalid");
      setMessage(t("ui.ai.key_first", "Isi kunci AI dulu."));
      return;
    }
    setState("testing");
    setMessage("");
    const result = await testByokConnection({
      provider,
      base_url: baseUrl.trim(),
      model: model.trim(),
      key: key.trim(),
    });
    setState(result.state);
    setMessage(locale === "id" ? result.message : "");
  }

  async function onSave() {
    setSaving(true);
    setMessage("");
    try {
      if (key.trim()) {
        await saveByokKey(provider, key.trim());
        setKey("");
        setHasKey(true);
      }
      await saveModelSettings({
        source: provider === "ollama" ? "local" : "byok",
        provider,
        base_url: baseUrl.trim() || null,
        model: model.trim() || null,
      });
      setMessage(t("ui.ai.key_saved", "Kunci tersimpan aman."));
    } catch (err) {
      setState("error");
setMessage(t("ui.ai.save_failed", "Gagal menyimpan kunci."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card" id="byok" aria-label={t("ui.ai.title", "Kunci AI kamu")}>
      <h2>{t("ui.ai.title", "Kunci AI kamu")}</h2>
<p className="muted">{gate === "private" ? t("ui.ai.note2", "Pakai kunci AI milikmu.") : t("ui.ai.example_note", "Contoh saja. Kunci AI hanya di Puspa punyamu.")}</p>
      {gate !== "private" ? (
        <p className="muted">
          {gate === "blocked"
            ? t("ui.ai.example_note", "Contoh saja. Kunci AI hanya di Puspa punyamu.")
            : t("ui.settings.checking_mode", "Memeriksa…")}
        </p>
      ) : (
      <>
      <div className="provider-grid" role="radiogroup" aria-label={t("ui.ai.service_label", "Layanan AI")}>
        {PROVIDERS.map((p) => (
          <button
            key={p.id}
            type="button"
            role="radio"
            aria-checked={provider === p.id}
            className={provider === p.id ? "provider active" : "provider"}
            onClick={() => pickProvider(p.id)}
          >
            {p.id === "custom" ? t("ui.ai.custom", "Kustom") : p.id === "ollama" ? `Ollama (${t("ui.ai.local", "Di komputer ini")})` : p.label}
          </button>
        ))}
      </div>
      <div className="stacked-form">
        <label>
          {t("ui.ai.address", "Alamat layanan")}
          <input
            type="url"
            value={baseUrl}
            placeholder="https://api.provider.example/v1"
            onChange={(e) => setBaseUrl(e.target.value)}
          />
        </label>
        <label>
          {t("ui.settings.model_name", "Nama model")}
          <input
            type="text"
            value={model}
            placeholder={t("ui.ai.model_placeholder2", "Kosongkan untuk bawaan")}
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
        <label>
          {t("ui.ai.key_label", "Kunci AI")}
          <input
            type="password"
            value={key}
            autoComplete="off"
            placeholder={hasKey ? t("ui.ai.key_replace_placeholder", "Kunci tersimpan.") : t("ui.ai.key_placeholder", "Tempel kunci AI kamu")}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
      </div>
      <p className="muted" role="status">
        {t("ui.ai.status", "Status: {value}", { value: stateLabel(state) })}
        {hasKey ? ` · ${t("ui.ai.key_saved", "Kunci tersimpan aman.")}` : ` · ${t("ui.ai.key_none", "Belum ada kunci.")}`}
      </p>
      {message ? (
        <p role={state === "success" ? "status" : "alert"} className={state === "success" ? "success-text" : "error"}>
          {message}
        </p>
      ) : null}
      <div className="approval-actions">
        <button
          type="button"
          className="button-secondary"
          disabled={state === "testing"}
          onClick={() => void onTest()}
        >
          {state === "testing" ? t("ui.ai.testing2", "Mengetes…") : t("ui.ai.test2", "Tes")}
        </button>
        <button
          type="button"
          className="button-primary"
          disabled={saving}
          onClick={() => void onSave()}
        >
          {saving ? t("ui.common.saving", "Menyimpan…") : t("ui.common.save", "Simpan")}
        </button>
      </div>
      </>
      )}
    </section>
  );
}
