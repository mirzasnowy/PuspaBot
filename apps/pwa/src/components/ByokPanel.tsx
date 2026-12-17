import { useEffect, useState } from "react";
import { getModelSettings, saveByokKey, saveModelSettings } from "../api/client";
import { testByokConnection, type ConnectionState } from "../api/demo";
import type { DeploymentGate } from "../api/bootstrap";

const PROVIDERS: { id: string; label: string; baseUrl: string; model: string }[] = [
  { id: "openrouter", label: "OpenRouter", baseUrl: "https://openrouter.ai/api/v1", model: "" },
  { id: "openai", label: "OpenAI", baseUrl: "https://api.openai.com/v1", model: "" },
  { id: "anthropic", label: "Anthropic", baseUrl: "https://api.anthropic.com/v1", model: "" },
  { id: "gemini", label: "Gemini", baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai", model: "" },
  { id: "groq", label: "Groq", baseUrl: "https://api.groq.com/openai/v1", model: "" },
  { id: "deepseek", label: "DeepSeek", baseUrl: "https://api.deepseek.com/v1", model: "" },
  { id: "ollama", label: "Ollama (lokal)", baseUrl: "http://localhost:11434/v1", model: "llama3.1" },
  { id: "custom", label: "Kustom", baseUrl: "", model: "" },
];

const STATE_LABEL: Record<ConnectionState, string> = {
  idle: "Belum diuji",
  testing: "Menguji koneksi…",
  success: "Koneksi berhasil",
  invalid: "Key atau model ditolak",
  timeout: "Provider tidak menjawab",
  error: "Uji koneksi gagal",
};

/**
 * BYOK: provider grid + base URL + model + key + uji koneksi.
 * Key hanya dikirim ke server (vault), tidak disimpan di browser,
 * dan tidak pernah ditampilkan lagi setelah disimpan.
 */
export function ByokPanel({ gate = "unknown" }: { gate?: DeploymentGate }) {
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
      setMessage("Isi API key dulu untuk menguji koneksi, atau kembali ke Mode Demo.");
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
    setMessage(result.message);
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
      setMessage("Tersimpan. Key ada di vault server dan tidak ditampilkan lagi di sini.");
    } catch (err) {
      setState("error");
      setMessage(
        err instanceof Error
          ? `Gagal menyimpan: ${err.message}`
          : "Gagal menyimpan. Coba lagi, atau kembali ke Mode Demo.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card" id="byok" aria-label="API key sendiri">
      <h2>AI &amp; Model — API Key Sendiri (BYOK)</h2>
      <p className="muted">
        Pakai key provider milikmu untuk balasan model asli. Key disimpan di vault
        instance ini, tidak pernah ditampilkan lagi, dan tidak masuk log percakapan.
        Di Public Showcase bersama, server menolak menyimpan key apa pun —
        jangan masukkan key asli di sana. Key hanya disimpan di Private
        Instance PuspaBot milikmu sendiri.
      </p>
      {gate !== "private" ? (
        <p className="muted">
          {gate === "blocked"
            ? "Kamu sedang di Public Showcase: form key disembunyikan dan server menolak menyimpan key. Deploy Private Instance PuspaBot sendiri (Docker satu perintah, lihat README) untuk memakai BYOK dengan key aslimu."
            : "Memeriksa mode instance… form key hanya tampil di Private Instance."}
        </p>
      ) : (
      <>
      <div className="provider-grid" role="radiogroup" aria-label="Provider">
        {PROVIDERS.map((p) => (
          <button
            key={p.id}
            type="button"
            role="radio"
            aria-checked={provider === p.id}
            className={provider === p.id ? "provider active" : "provider"}
            onClick={() => pickProvider(p.id)}
          >
            {p.label}
          </button>
        ))}
      </div>
      <div className="stacked-form">
        <label>
          Base URL
          <input
            type="url"
            value={baseUrl}
            placeholder="https://api.provider.example/v1"
            onChange={(e) => setBaseUrl(e.target.value)}
          />
        </label>
        <label>
          Nama model
          <input
            type="text"
            value={model}
            placeholder="nama model, kosongkan untuk bawaan provider"
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
        <label>
          API Key
          <input
            type="password"
            value={key}
            autoComplete="off"
            placeholder={hasKey ? "key sudah tersimpan — isi untuk mengganti" : "tempel API key"}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
      </div>
      <p className="muted" role="status">
        Status: {STATE_LABEL[state]}
        {hasKey ? " · key tersimpan di vault" : " · belum ada key tersimpan"}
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
          {state === "testing" ? "Menguji…" : "Uji Koneksi"}
        </button>
        <button
          type="button"
          className="button-primary"
          disabled={saving}
          onClick={() => void onSave()}
        >
          {saving ? "Menyimpan…" : "Simpan"}
        </button>
        <a className="button-secondary" href="/demo/start">
          Kembali ke Public Showcase
        </a>
      </div>
      </>
      )}
    </section>
  );
}
