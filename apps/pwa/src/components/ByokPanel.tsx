import { useEffect, useState } from "react";
import { ApiError, getModelSettings, saveByokKey, saveModelSettings } from "../api/client";
import { testByokConnection, type ConnectionState } from "../api/demo";
import type { DeploymentGate } from "../api/bootstrap";
import { translate, useLanguage } from "../state/language";

export type ApiFormat = "openai_chat" | "anthropic_messages" | "gemini_native" | "openai_responses";

const PROVIDERS: { id: string; label: string; baseUrl: string; model: string; apiFormat: ApiFormat }[] = [
  { id: "groq", label: "Groq", baseUrl: "https://api.groq.com/openai/v1", model: "openai/gpt-oss-20b", apiFormat: "openai_chat" },
  { id: "anthropic", label: "Anthropic", baseUrl: "https://api.anthropic.com/v1", model: "", apiFormat: "anthropic_messages" },
  { id: "gemini", label: "Gemini", baseUrl: "https://generativelanguage.googleapis.com/v1beta", model: "", apiFormat: "gemini_native" },
  { id: "custom", label: "Custom", baseUrl: "", model: "", apiFormat: "openai_chat" },
  { id: "openrouter", label: "OpenRouter", baseUrl: "https://openrouter.ai/api/v1", model: "liquid/lfm-3-1.7b:free", apiFormat: "openai_chat" },
  { id: "openai", label: "OpenAI", baseUrl: "https://api.openai.com/v1", model: "", apiFormat: "openai_chat" },
  { id: "deepseek", label: "DeepSeek", baseUrl: "https://api.deepseek.com/v1", model: "", apiFormat: "openai_chat" },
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
  const [provider, setProvider] = useState("groq");
  const [baseUrl, setBaseUrl] = useState(PROVIDERS[0].baseUrl);
  const [model, setModel] = useState(PROVIDERS[0].model);
  const [apiFormat, setApiFormat] = useState<ApiFormat>(PROVIDERS[0].apiFormat);
  const [key, setKey] = useState("");
  const [keyProvider, setKeyProvider] = useState("");
  const [keySessionOnly, setKeySessionOnly] = useState(false);
  const hasKey = keyProvider === provider;
  const [state, setState] = useState<ConnectionState>("idle");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [zapiKey, setZapiKey] = useState("");
  const [hasZapiKey, setHasZapiKey] = useState(false);
  const [zapiSource, setZapiSource] = useState("none");
  const [zapiMessage, setZapiMessage] = useState("");
  const [zapiSaving, setZapiSaving] = useState(false);
  // Status key tidak boleh diklaim "belum ada" sebelum server menjawab:
  // di koneksi lambat itu tampil salah walau key server/user sudah ada.
  const [settingsState, setSettingsState] = useState<"loading" | "ready" | "unknown">("loading");

  useEffect(() => {
    let cancelled = false;
    getModelSettings()
      .then((settings) => {
        if (cancelled) return;
        const savedProvider = settings.provider || "groq";
        const preset = PROVIDERS.find((item) => item.id === savedProvider);
        setProvider(savedProvider);
        setBaseUrl(settings.base_url ?? preset?.baseUrl ?? "");
        setModel(settings.model ?? preset?.model ?? "");
        setApiFormat((settings.api_format as ApiFormat | undefined) ?? preset?.apiFormat ?? "openai_chat");
        setKeyProvider(settings.has_byok_key ? savedProvider : "");
        setKeySessionOnly(settings.byok_session_only === true);
        setHasZapiKey((settings as { has_zapi_key?: boolean }).has_zapi_key === true);
        setZapiSource((settings as { zapi_key_source?: string }).zapi_key_source ?? "none");
        setSettingsState("ready");
      })
      .catch(() => {
        // Belum masuk / server belum siap: status jujur "belum bisa
        // dicek", bukan klaim belum ada key. Panel tetap bisa diisi.
        if (!cancelled) setSettingsState("unknown");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function pickProvider(id: string) {
    setProvider(id);
    const preset = PROVIDERS.find((p) => p.id === id);
    if (preset) {
      setBaseUrl(preset.baseUrl);
      setModel(preset.model);
      setApiFormat(preset.apiFormat);
    }
    setState("idle");
    setMessage("");
  }

  function validateForm(): boolean {
    if (!baseUrl.trim()) {
      setState("invalid");
      setMessage(t("ui.ai.base_url_first", "Isi Base URL dulu."));
      return false;
    }
    if (!model.trim()) {
      setState("invalid");
      setMessage(t("ui.ai.model_first", "Isi nama model dulu."));
      return false;
    }
    if (!key.trim() && !hasKey) {
      setState("invalid");
      setMessage(t("ui.ai.key_first", "Isi API key dulu."));
      return false;
    }
    return true;
  }

  async function onTest() {
    if (!validateForm()) return;
    setState("testing");
    setMessage("");
    const result = await testByokConnection({
      provider,
      base_url: baseUrl.trim(),
      model: model.trim(),
      api_format: apiFormat,
      key: key.trim(),
    });
    setState(result.state);
    setMessage(locale === "id" ? result.message : "");
  }

  async function onSave() {
    setSaving(true);
    setMessage("");
    try {
      if (!validateForm()) return;
      // Key dulu, pilihan model sesudahnya: bila vault menolak,
      // pilihan model lama tidak berubah menunjuk provider tanpa key.
      let sessionOnly = hasKey && keySessionOnly;
      if (key.trim()) {
        const savedKey = await saveByokKey(provider, key.trim());
        sessionOnly = savedKey.session_only === true || savedKey.persistent === false;
        setKeySessionOnly(sessionOnly);
        setKey("");
        setKeyProvider(provider);
      }
      await saveModelSettings({
        source: "byok",
        provider,
        base_url: baseUrl.trim() || null,
        model: model.trim() || null,
        api_format: apiFormat,
      });
      setMessage(
        sessionOnly
          ? t("ui.ai.key_session_only", "Kunci hanya dipakai sesi ini dan tidak ditampilkan lagi.")
          : t("ui.ai.key_saved", "Kunci tersimpan aman."),
      );
    } catch (err) {
      setState("error");
setMessage(err instanceof ApiError && err.message ? err.message : t("ui.ai.save_failed", "Gagal menyimpan kunci."));
    } finally {
      setSaving(false);
    }
  }

  async function onSaveZapi() {
    if (!zapiKey.trim()) return;
    setZapiSaving(true);
    setZapiMessage("");
    try {
      await saveByokKey("zapi", zapiKey.trim());
      setZapiKey("");
      setHasZapiKey(true);
      setZapiSource("user");
      setZapiMessage(t("ui.ai.zapi_saved", "Key Zapi tersimpan aman."));
    } catch (err) {
      setZapiMessage(err instanceof ApiError && err.message ? err.message : t("ui.ai.zapi_save_failed", "Key Zapi gagal disimpan."));
    } finally {
      setZapiSaving(false);
    }
  }

  const providerLabel = PROVIDERS.find((item) => item.id === provider)?.label ?? provider;
  const savedProviderLabel = PROVIDERS.find((item) => item.id === keyProvider)?.label ?? keyProvider;
  const keyStatus =
    settingsState === "loading"
      ? t("ui.ai.key_loading", "Memuat status key…")
      : settingsState === "unknown"
        ? t("ui.ai.key_unknown", "Status key belum bisa dicek.")
        : hasKey
          ? keySessionOnly
            ? t("ui.ai.key_session_only", "Kunci hanya dipakai sesi ini.")
            : t("ui.ai.key_saved_provider", "Key {provider} tersimpan aman.", { provider: providerLabel })
          : keyProvider
            ? t("ui.ai.key_other_provider", "Belum ada key {provider}. Key {saved} tersimpan.", { provider: providerLabel, saved: savedProviderLabel })
            : t("ui.ai.key_none_provider", "Belum ada key {provider}.", { provider: providerLabel });
  const zapiStatus =
    settingsState === "loading"
      ? t("ui.ai.key_loading", "Memuat status key…")
      : settingsState === "unknown"
        ? t("ui.ai.key_unknown", "Status key belum bisa dicek.")
        : zapiSource === "server"
          ? t("ui.ai.zapi_installed_server", "Key Zapi sudah terpasang di server.")
          : hasZapiKey
            ? t("ui.ai.zapi_saved", "Key Zapi tersimpan aman.")
            : t("ui.ai.zapi_none", "Belum ada key Zapi. Harga bisa kosong.");

  return (
    <section className="card" id="byok" aria-label={t("ui.ai.title", "API key")}>
      <h2>{t("ui.ai.title", "API key")}</h2>
<p className="muted">{gate === "private" ? t("ui.ai.note2", "Pakai API key milikmu.") : t("ui.ai.example_note", "Pasang API key kamu. Key tersimpan aman dan tidak ditampilkan lagi.")}</p>
      <div className="stacked-form">
        <h3>{t("ui.ai.zapi_title", "Key harga Zapi")}</h3>
        <p className="muted">{t("ui.ai.zapi_note", "Tempel key Zapi gratis. Harga toko jadi stabil. Key tersimpan aman, tidak ditampilkan lagi.")}</p>
        <label>
          Zapi API key
          <input
            type="password"
            value={zapiKey}
            autoComplete="off"
            placeholder={hasZapiKey ? t("ui.ai.key_replace_placeholder", "Key tersimpan. Isi untuk mengganti.") : t("ui.ai.zapi_placeholder", "Tempel key Zapi")}
            onChange={(e) => setZapiKey(e.target.value)}
          />
        </label>
        <p className="muted" role="status">{zapiStatus}</p>
        {zapiMessage ? <p role="status">{zapiMessage}</p> : null}
        <button type="button" className="button-primary" disabled={zapiSaving || !zapiKey.trim()} onClick={() => void onSaveZapi()}>
          {zapiSaving ? t("ui.common.saving", "Menyimpan…") : t("ui.common.save", "Simpan")}
        </button>
      </div>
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
            {p.id === "custom" ? t("ui.ai.custom", "Custom") : p.label}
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
          Model
          <input
            type="text"
            value={model}
            placeholder={t("ui.ai.model_name", "Nama model")}
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
        <label>
          {t("ui.ai.api_format", "Format API")}
          <select value={apiFormat} onChange={(e) => setApiFormat(e.target.value as ApiFormat)}>
            <option value="openai_chat">OpenAI Chat</option>
            <option value="anthropic_messages">Anthropic Messages</option>
            <option value="gemini_native">Gemini</option>
            <option value="openai_responses">OpenAI Responses</option>
          </select>
        </label>
        <label>
          API key
          <input
            type="password"
            value={key}
            autoComplete="off"
            placeholder={hasKey ? t("ui.ai.key_replace_placeholder", "Key tersimpan. Isi untuk mengganti.") : t("ui.ai.key_placeholder", "Tempel API key")}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
      </div>
      <p className="muted" role="status">
        {t("ui.ai.status", "Status: {value}", { value: stateLabel(state) })} · {keyStatus}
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
          disabled={state === "testing" || settingsState === "loading"}
          onClick={() => void onTest()}
        >
          {state === "testing" ? t("ui.ai.testing2", "Mengetes…") : t("ui.ai.test2", "Tes")}
        </button>
        <button
          type="button"
          className="button-primary"
          disabled={saving || settingsState === "loading"}
          onClick={() => void onSave()}
        >
          {saving ? t("ui.common.saving", "Menyimpan…") : t("ui.common.save", "Simpan")}
        </button>
      </div>
      </>
    </section>
  );
}
