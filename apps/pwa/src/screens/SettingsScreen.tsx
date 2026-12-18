import { useEffect, useState } from "react";
import {
  deleteByokKey,
  deleteRoutingKey,
  deleteVoiceKey,
  finishProviderTokenLogin,
  getCapabilityRouting,
  getLanguage,
  getModelSettings,
  getPoolQuota,
  getProviders,
  getTelemetrySettings,
  getVoiceSettings,
  logoutProvider,
  pollProviderDeviceLogin,
  resetCapabilityRoute,
  saveByokKey,
  saveCapabilityRoute,
  saveLanguage,
  saveModelSettings,
  saveRoutingKey,
  saveTelemetrySettings,
  saveVoiceKey,
  saveVoiceSettings,
  startProviderLogin,
  subscribePush,
  type CapabilityName,
  type CapabilityRoute,
  type CapabilityRouting,
  type ModelSettings,
  type PoolQuotaResponse,
  type ProviderStatus,
  type TelemetrySettings,
  type VoiceSettings,
} from "../api/client";
import { AutonomyDialPanel } from "../components/AutonomyDialPanel";
import { ComputerPanel } from "../components/ComputerPanel";
import { ProviderLoginPanel } from "../components/ProviderLoginPanel";
import { AgentPhotoPicker } from "../components/AgentPhotoPicker";
import { ByokPanel } from "../components/ByokPanel";
import { AuditPanel } from "../components/AuditPanel";
import {
  DEFAULT_LOCAL_BASE_URL,
  DEFAULT_LOCAL_MODEL,
  MODEL_SOURCES,
  defaultModelSettings,
  validateBaseUrl,
  withDefaults,
} from "../state/modelSettings";
import {
  ASR_PROVIDERS,
  EDGE_TTS_VOICES,
  TTS_PROVIDERS,
  defaultVoiceSettings,
  describeAsrProvider,
  describeTtsProvider,
  ttsProviderNeedsKey,
  withVoiceDefaults,
} from "../state/voiceSettings";
import {
  defaultTelemetrySettings,
  describeTelemetry,
  withTelemetryDefaults,
} from "../state/telemetrySettings";
import {
  CAPABILITIES,
  CAPABILITY_PROVIDERS,
  defaultCapabilityRouting,
  describeCapability,
} from "../state/capabilityRouting";
import { LANGUAGE_OPTIONS, loadCatalog, rememberLocale, translate, useLanguage } from "../state/language";
import type { PuspaBootstrap } from "../api/bootstrap";
import { useDeploymentGate } from "../state/useDeploymentGate";

/** Base64url -> Uint8Array for the VAPID applicationServerKey. */
function urlBase64ToUint8Array(base64: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64.length % 4)) % 4);
  const decoded = atob(base64.replace(/-/g, "+").replace(/_/g, "/") + padding);
  const bytes = new Uint8Array(decoded.length);
  for (let i = 0; i < decoded.length; i++) bytes[i] = decoded.charCodeAt(i);
  return bytes;
}

/** V2-40: short human reading of a quota reset countdown in seconds. */
function formatQuotaReset(seconds: number): string {
  if (seconds >= 3600) {
    const hours = Math.round(seconds / 3600);
    return translate("ui.common.hours", "{count} jam", { count: hours });
  }
  const minutes = Math.max(1, Math.round(seconds / 60));
  return translate("ui.common.minutes", "{count} menit", { count: minutes });
}

export function SettingsScreen({ bootstrap }: { bootstrap?: PuspaBootstrap } = {}) {
  const { t, locale } = useLanguage();
  // Deny-by-default: form key (BYOK/model-source/routing/voice/
  // provider-login/computer) hanya mount di Private Instance
  // eksplisit. Showcase/hosted/unknown = tidak mount sama sekali,
  // termasuk render pertama (gate dari bootstrap, bukan fetch).
  const gate = useDeploymentGate(bootstrap);
  const privateGate = gate === "private";
  const [pushStatus, setPushStatus] = useState("");
  const [pushBusy, setPushBusy] = useState(false);
  const [, setLanguage] = useState("id");
  const [, setLanguageLoaded] = useState(false);
  const [languageStatus, setLanguageStatus] = useState("");
  const [languageBusy, setLanguageBusy] = useState(false);
  const [modelSettings, setModelSettings] = useState<ModelSettings>(defaultModelSettings());
  const [modelLoaded, setModelLoaded] = useState(false);
  const [modelStatus, setModelStatus] = useState("");
  const [modelBusy, setModelBusy] = useState(false);
  const [byokKey, setByokKey] = useState("");
  const [byokBusy, setByokBusy] = useState(false);
  const [poolQuota, setPoolQuota] = useState<PoolQuotaResponse | null>(null);
  const [poolQuotaLoaded, setPoolQuotaLoaded] = useState(false);
  const [poolQuotaError, setPoolQuotaError] = useState<string | null>(null);
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [providersLoaded, setProvidersLoaded] = useState(false);
  const [providersError, setProvidersError] = useState<string | null>(null);
  const [voiceSettings, setVoiceSettings] = useState<VoiceSettings>(defaultVoiceSettings());
  const [voiceLoaded, setVoiceLoaded] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState("");
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [voiceKey, setVoiceKey] = useState("");
  const [voiceKeyKind, setVoiceKeyKind] = useState<"asr" | "tts">("tts");
  const [voiceKeyBusy, setVoiceKeyBusy] = useState(false);
  const [routing, setRouting] = useState<CapabilityRouting>(defaultCapabilityRouting());
  const [routingLoaded, setRoutingLoaded] = useState(false);
  const [routingStatus, setRoutingStatus] = useState("");
  const [routingBusy, setRoutingBusy] = useState<CapabilityName | null>(null);
  const [routingKey, setRoutingKey] = useState("");
  const [routingKeyProvider, setRoutingKeyProvider] = useState("openrouter");
  const [routingKeyBusy, setRoutingKeyBusy] = useState(false);
  const [telemetrySettings, setTelemetrySettings] = useState<TelemetrySettings>(
    defaultTelemetrySettings(),
  );
  const [telemetryLoaded, setTelemetryLoaded] = useState(false);
  const [telemetryStatus, setTelemetryStatus] = useState("");
  const [telemetryBusy, setTelemetryBusy] = useState(false);

  async function loadProviders() {
    try {
      const data = await getProviders();
      setProviders(Array.isArray(data.providers) ? data.providers : []);
      setProvidersLoaded(true);
      setProvidersError(null);
    } catch (err) {
      setProvidersError(err instanceof Error ? err.message : t("ui.common.unknown_error", "Ada yang salah. Coba lagi."));
    }
  }

  useEffect(() => {
    let cancelled = false;
    getLanguage()
      .then((settings) => {
        if (!cancelled) {
          setLanguage(settings.locale);
          setLanguageLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled)
          setLanguageStatus(
            t(
              "ui.settings.language.load_failed",
              "Bahasa belum bisa dimuat; bahasa Indonesia dipakai.",
            ),
          );
      });
    if (!privateGate) {
      return () => {
        cancelled = true;
      };
    }
    getModelSettings()
      .then((settings) => {
        if (!cancelled) {
          setModelSettings(settings);
          setModelLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled) setModelStatus(t("ui.settings.load_model_failed", "Pilihan AI belum bisa dimuat."));
      });
    getVoiceSettings()
      .then((settings) => {
        if (!cancelled) {
          setVoiceSettings(settings);
          setVoiceLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled)
          setVoiceStatus(t("ui.settings.load_voice_failed", "Pilihan suara belum bisa dimuat."));
      });
    getTelemetrySettings()
      .then((settings) => {
        if (!cancelled) {
          setTelemetrySettings(withTelemetryDefaults(settings));
          setTelemetryLoaded(true);
        }
      })
      .catch(() => {
        if (!cancelled)
          setTelemetryStatus(t("ui.settings.load_stats_failed", "Pilihan statistik belum bisa dimuat."));
      });
    getCapabilityRouting()
      .then((table) => {
        if (!cancelled) {
          // The table is only trusted when it carries the
          // capabilities map; anything else (a stubbed fetch in
          // tests, a proxy error page) leaves the defaults in
          // place instead of crashing the render.
          if (table && typeof table === "object" && table.capabilities) {
            setRouting({
              capabilities: {
                ...defaultCapabilityRouting().capabilities,
                ...table.capabilities,
              },
              providers: table.providers ?? CAPABILITY_PROVIDERS,
            });
            setRoutingLoaded(true);
          }
        }
      })
      .catch(() => {
        if (!cancelled)
          setRoutingStatus(t("ui.settings.load_routing_failed", "Pilihan AI per tugas belum bisa dimuat."));
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [privateGate]);

  useEffect(() => {
    if (privateGate) void loadProviders();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [privateGate]);

  // V2-40: quota bars next to the model choice. Loaded whenever
  // the BYOK provider changes (and after a key is saved or
  // removed, through the same provider value), cleared otherwise.
  async function loadPoolQuota(provider: string) {
    setPoolQuotaLoaded(false);
    setPoolQuotaError(null);
    try {
      const data = await getPoolQuota(provider);
      setPoolQuota(data);
      setPoolQuotaLoaded(true);
    } catch (err) {
      setPoolQuotaError(err instanceof Error ? err.message : t("ui.common.unknown_error", "Ada yang salah. Coba lagi."));
    }
  }

  useEffect(() => {
    if (!privateGate || modelSettings.source !== "byok") {
      setPoolQuota(null);
      setPoolQuotaLoaded(false);
      return;
    }
    const provider = modelSettings.provider?.trim().toLowerCase() || "openrouter";
    void loadPoolQuota(provider);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [privateGate, modelSettings.source, modelSettings.provider, modelSettings.has_byok_key]);

  async function saveLanguageChoice(next: string) {
    setLanguageBusy(true);
    setLanguageStatus("");
    try {
      const saved = await saveLanguage(next);
      setLanguage(saved.locale);
      // Reload the catalog so the nav and the translated screens
      // flip to the new language without a page reload.
      await loadCatalog(saved.locale);
      setLanguageStatus(t("ui.settings.language.saved", "Bahasa tersimpan."));
    } catch {
      // Tamu showcase tanpa login: simpan lokal + muat katalog,
      // pilihan tetap berlaku setelah reload.
      rememberLocale(next);
      setLanguage(next);
      await loadCatalog(next);
      setLanguageStatus(t("ui.settings.language.saved", "Bahasa tersimpan."));
    } finally {
      setLanguageBusy(false);
    }
  }

  async function saveModelChoice() {
    setModelBusy(true);
    setModelStatus("");
    try {
      const draft = withDefaults(modelSettings);
      if (draft.source === "local" && draft.base_url) {
        const error = validateBaseUrl(draft.base_url);
        if (error) {
          setModelStatus(error);
          return;
        }
      }
      const saved = await saveModelSettings({
        source: draft.source,
        base_url: draft.base_url,
        model: draft.model,
        provider: draft.provider,
        api_format: draft.api_format,
        auth_header: draft.auth_header,
        auth_scheme: draft.auth_scheme,
      });
      setModelSettings(saved);
      setModelStatus(t("ui.settings.saved_model", "Pilihan AI tersimpan."));
    } catch (err) {
      setModelStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setModelBusy(false);
    }
  }

  async function saveKey() {
    setByokBusy(true);
    setModelStatus("");
    try {
      const provider = modelSettings.provider?.trim().toLowerCase() || "openrouter";
      if (!byokKey.trim()) {
        setModelStatus(t("ui.settings.key_empty", "Isi kunci dulu."));
        return;
      }
      const savedKey = await saveByokKey(provider, byokKey.trim());
      setByokKey("");
      setModelSettings({ ...modelSettings, provider, has_byok_key: true });
      setModelStatus(
        savedKey.session_only === true || savedKey.persistent === false
          ? t("ui.ai.key_session_only", "Kunci hanya dipakai sesi ini dan tidak ditampilkan lagi.")
          : t("ui.ai.key_saved", "Kunci tersimpan aman."),
      );
    } catch (err) {
      setModelStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setByokBusy(false);
    }
  }

  async function removeKey() {
    setByokBusy(true);
    setModelStatus("");
    try {
      const provider = modelSettings.provider?.trim().toLowerCase() || "openrouter";
      await deleteByokKey(provider);
      setModelSettings({ ...modelSettings, has_byok_key: false });
      setModelStatus(t("ui.settings.key_removed", "Kunci dihapus."));
    } catch (err) {
      setModelStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setByokBusy(false);
    }
  }

  async function saveVoiceChoice() {
    setVoiceBusy(true);
    setVoiceStatus("");
    try {
      const draft = withVoiceDefaults(voiceSettings);
      if (draft.asr_base_url) {
        const error = validateBaseUrl(draft.asr_base_url);
        if (error) {
          setVoiceStatus(error);
          return;
        }
      }
      if (draft.tts_base_url) {
        const error = validateBaseUrl(draft.tts_base_url);
        if (error) {
          setVoiceStatus(error);
          return;
        }
      }
      const saved = await saveVoiceSettings({
        asr_provider: draft.asr_provider,
        asr_base_url: draft.asr_base_url,
        asr_model: draft.asr_model,
        tts_provider: draft.tts_provider,
        tts_voice: draft.tts_voice,
        tts_model: draft.tts_model,
        tts_base_url: draft.tts_base_url,
        tts_region: draft.tts_region,
      });
      setVoiceSettings(saved);
      setVoiceStatus(t("ui.settings.saved_voice", "Pilihan suara tersimpan."));
    } catch (err) {
      setVoiceStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setVoiceBusy(false);
    }
  }

  function voiceKeyProvider(kind: "asr" | "tts"): string {
    return kind === "asr" ? voiceSettings.asr_provider : voiceSettings.tts_provider;
  }

  function setRoutingDraft(capability: CapabilityName, patch: Partial<CapabilityRoute>) {
    setRouting((current) => ({
      ...current,
      capabilities: {
        ...current.capabilities,
        [capability]: { ...current.capabilities[capability], ...patch },
      },
    }));
  }

  async function saveRoutingChoice(capability: CapabilityName) {
    const draft = routing.capabilities[capability];
    if (!draft.provider) {
      setRoutingStatus(t("ui.settings.pick_service", "Pilih layanan dulu."));
      return;
    }
    if (draft.base_url) {
      const error = validateBaseUrl(draft.base_url);
      if (error) {
        setRoutingStatus(error);
        return;
      }
    }
    setRoutingBusy(capability);
    setRoutingStatus("");
    try {
      const saved = await saveCapabilityRoute(capability, {
        provider: draft.provider,
        model: draft.model?.trim() ? draft.model.trim() : null,
        base_url: draft.base_url?.trim() ? draft.base_url.trim() : null,
      });
      setRouting((current) => ({
        ...current,
        capabilities: { ...current.capabilities, [capability]: saved },
      }));
      setRoutingStatus(t("ui.settings.saved_choice", "Tersimpan: {value}.", { value: saved.provider ?? "" }));
    } catch (err) {
      setRoutingStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setRoutingBusy(null);
    }
  }

  async function resetRoutingChoice(capability: CapabilityName) {
    setRoutingBusy(capability);
    setRoutingStatus("");
    try {
      const reset = await resetCapabilityRoute(capability);
      setRouting((current) => ({
        ...current,
        capabilities: { ...current.capabilities, [capability]: reset },
      }));
      setRoutingStatus(t("ui.settings.reset_done", "Kembali ke bawaan."));
    } catch (err) {
      setRoutingStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setRoutingBusy(null);
    }
  }

  async function saveRoutingKeyChoice() {
    setRoutingKeyBusy(true);
    setRoutingStatus("");
    try {
      const provider = routingKeyProvider.trim().toLowerCase();
      if (!routingKey.trim()) {
        setRoutingStatus(t("ui.settings.key_empty", "Isi kunci dulu."));
        return;
      }
      await saveRoutingKey(provider, routingKey.trim());
      setRoutingKey("");
      setRouting((current) => ({
        ...current,
        capabilities: Object.fromEntries(
          Object.entries(current.capabilities).map(([name, route]) => [
            name,
            route.provider === provider ? { ...route, has_key: true } : route,
          ]),
        ) as Record<CapabilityName, CapabilityRoute>,
      }));
      setRoutingStatus(t("ui.ai.key_saved", "Kunci tersimpan aman."));
    } catch (err) {
      setRoutingStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setRoutingKeyBusy(false);
    }
  }

  async function removeRoutingKeyChoice() {
    setRoutingKeyBusy(true);
    setRoutingStatus("");
    try {
      const provider = routingKeyProvider.trim().toLowerCase();
      await deleteRoutingKey(provider);
      setRouting((current) => ({
        ...current,
        capabilities: Object.fromEntries(
          Object.entries(current.capabilities).map(([name, route]) => [
            name,
            route.provider === provider ? { ...route, has_key: false } : route,
          ]),
        ) as Record<CapabilityName, CapabilityRoute>,
      }));
      setRoutingStatus(t("ui.settings.key_removed", "Kunci dihapus."));
    } catch (err) {
      setRoutingStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setRoutingKeyBusy(false);
    }
  }

  async function saveVoiceKeyForKind() {
    setVoiceKeyBusy(true);
    setVoiceStatus("");
    try {
      const provider = voiceKeyProvider(voiceKeyKind);
      if (!voiceKey.trim()) {
        setVoiceStatus(t("ui.settings.key_empty", "Isi kunci dulu."));
        return;
      }
      await saveVoiceKey(voiceKeyKind, provider, voiceKey.trim());
      setVoiceKey("");
      setVoiceSettings({
        ...voiceSettings,
        has_asr_key: voiceKeyKind === "asr" ? true : voiceSettings.has_asr_key,
        has_tts_key: voiceKeyKind === "tts" ? true : voiceSettings.has_tts_key,
      });
      setVoiceStatus(t("ui.ai.key_saved", "Kunci tersimpan aman."));
    } catch (err) {
      setVoiceStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setVoiceKeyBusy(false);
    }
  }

  async function removeVoiceKeyForKind() {
    setVoiceKeyBusy(true);
    setVoiceStatus("");
    try {
      const provider = voiceKeyProvider(voiceKeyKind);
      await deleteVoiceKey(voiceKeyKind, provider);
      setVoiceSettings({
        ...voiceSettings,
        has_asr_key: voiceKeyKind === "asr" ? false : voiceSettings.has_asr_key,
        has_tts_key: voiceKeyKind === "tts" ? false : voiceSettings.has_tts_key,
      });
      setVoiceStatus(t("ui.settings.voice_key_removed", "Kunci suara dihapus."));
    } catch (err) {
      setVoiceStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setVoiceKeyBusy(false);
    }
  }

  async function saveTelemetryChoice() {
    setTelemetryBusy(true);
    setTelemetryStatus("");
    try {
      const saved = await saveTelemetrySettings({ enabled: telemetrySettings.enabled });
      setTelemetrySettings(withTelemetryDefaults(saved));
      setTelemetryStatus(t("ui.settings.saved_stats", "Pilihan statistik tersimpan."));
    } catch (err) {
      setTelemetryStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setTelemetryBusy(false);
    }
  }

  async function enableNotifications() {
    setPushBusy(true);
    setPushStatus("");
    try {
      if (!("Notification" in window) || !("serviceWorker" in navigator)) {
setPushStatus(t("ui.settings.notif_blocked", "Notifikasi belum bisa dipakai di perangkat ini."));
        return;
      }
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
setPushStatus(t("ui.settings.notif_denied", "Izin notifikasi tidak diberikan."));
        return;
      }
      const registration = await navigator.serviceWorker.ready;
      const vapidKey = import.meta.env.VITE_VAPID_PUBLIC_KEY as string | undefined;
      if (!vapidKey) {
setPushStatus(t("ui.settings.notif_unconfigured", "Notifikasi belum tersedia di sini."));
        return;
      }
      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(vapidKey),
      });
      const payload = subscription.toJSON();
      await subscribePush({
        endpoint: payload.endpoint ?? "",
        keys: {
          p256dh: payload.keys?.p256dh ?? "",
          auth: payload.keys?.auth ?? "",
        },
      });
      setPushStatus(t("ui.settings.notif_saved", "Notifikasi menyala."));
    } catch (err) {
      setPushStatus(
        t("ui.settings.save_failed2", "Gagal menyimpan. Coba lagi."),
      );
    } finally {
      setPushBusy(false);
    }
  }

  return (
    <div>
      <h1>{t("ui.settings.title", "Pengaturan")}</h1>
      <ByokPanel gate={gate} />
      <div className="card">
        <strong>{t("ui.settings.language.title", "Bahasa")}</strong>
        <p>
          {t(
            "ui.settings.language.description",
            "Bahasa tampilan Puspa.",
          )}
        </p>
        <select
          id="language-select"
          aria-label={t("ui.settings.language.title", "Bahasa")}
          value={locale}
          disabled={languageBusy}
          onChange={(event) => void saveLanguageChoice(event.target.value)}
        >
          {LANGUAGE_OPTIONS.map((option) => (
            <option key={option.code} value={option.code}>
              {option.label}
            </option>
          ))}
        </select>
        {languageStatus ? (
          <p role="status" className="muted">
            {languageStatus}
          </p>
        ) : null}
      </div>
      <div className="card">
        <button
          type="button"
          className="button-secondary"
          onClick={() => {
            void fetch("/api/logout", { method: "POST" }).then(() => {
              window.location.href = "/masuk";
            });
          }}
        >
          {t("ui.settings.sign_out", "Keluar")}
        </button>
      </div>
      <AuditPanel gate={gate} />
      {privateGate ? (
        <div className="card">
          <strong>{t("ui.settings.photo_title", "Foto Puspa")}</strong>
          <p>{t("ui.settings.photo_note2", "Ganti foto Puspa. Tanpa foto, logo dipakai.")}</p>
          <AgentPhotoPicker />
        </div>
      ) : null}
      <details className="card">
        <summary><strong>{t("ui.settings.advanced2", "Lihat detail")}</strong></summary>
      {privateGate ? (
        <>
      <div className="card">
        <strong>{t("ui.settings.model_title", "AI")}</strong>
        <p>{t("ui.settings.model_note2", "Pilih AI yang dipakai Puspa.")}</p>
        {MODEL_SOURCES.map((source) => (
          <label key={source} style={{ display: "block", marginBottom: "0.5rem" }}>
            <input
              type="radio"
              name="model-source"
              value={source}
              checked={modelSettings.source === source}
              onChange={() => setModelSettings({ ...modelSettings, source })}
            />{" "}
            {source === "hosted" ? t("ui.settings.source_default", "Bawaan Puspa") : source === "byok" ? t("ui.settings.source_own", "Kunci AI sendiri") : t("ui.settings.source_local", "AI di komputer ini")}
            
          </label>
        ))}
        {modelSettings.source === "byok" ? (
          <div>
            <label>
              {t("ui.settings.service", "Layanan AI")}{" "}
              <input
                type="text"
                value={modelSettings.provider ?? ""}
                placeholder="openrouter"
                onChange={(event) =>
                  setModelSettings({ ...modelSettings, provider: event.target.value })
                }
              />
            </label>
            <label>
              {t("ui.settings.model_optional", "Model (opsional)")}{" "}
              <input
                type="text"
                value={modelSettings.model ?? ""}
                placeholder={t("ui.settings.model_placeholder", "Kosongkan untuk bawaan")}
                onChange={(event) =>
                  setModelSettings({ ...modelSettings, model: event.target.value })
                }
              />
            </label>
            <label>
              {t("ui.settings.address_optional", "Alamat layanan (opsional)")}{" "}
              <input
                type="text"
                value={modelSettings.base_url ?? ""}
                placeholder="https://api.provider.example/v1"
                onChange={(event) =>
                  setModelSettings({ ...modelSettings, base_url: event.target.value })
                }
              />
            </label>
            <label>
              {t("ui.settings.model.api_format", "Format API")}{" "}
              <select
                value={modelSettings.api_format ?? "openai_chat"}
                onChange={(event) =>
                  setModelSettings({
                    ...modelSettings,
                    api_format: event.target.value as ModelSettings["api_format"],
                  })
                }
              >
                <option value="openai_chat">OpenAI Chat</option>
                <option value="anthropic_messages">Anthropic Messages</option>
                <option value="gemini_native">Gemini</option>
                <option value="openai_responses">OpenAI Responses</option>
              </select>
            </label>
            <p className="muted">
              {t("ui.settings.model.api_format_note", "Pilih format yang dipakai layanan modelmu.")}
            </p>
            <label>
              {t("ui.settings.model.auth_header", "Nama header kunci (opsional)")}{" "}
              <input
                type="text"
                value={modelSettings.auth_header ?? ""}
                placeholder="Authorization / x-api-key / x-goog-api-key"
                onChange={(event) =>
                  setModelSettings({ ...modelSettings, auth_header: event.target.value })
                }
              />
            </label>
            <label>
              {t("ui.settings.model.auth_scheme", "Cara kirim kunci")}{" "}
              <select
                value={modelSettings.auth_scheme ?? ""}
                onChange={(event) =>
                  setModelSettings({
                    ...modelSettings,
                    auth_scheme: (event.target.value || null) as ModelSettings["auth_scheme"],
                  })
                }
              >
                <option value="">Auto</option>
                <option value="bearer">{t("ui.settings.model.auth_bearer", "Bearer")}</option>
                <option value="raw">{t("ui.settings.model.auth_raw", "Kunci langsung")}</option>
                <option value="none">{t("ui.settings.model.auth_none", "Tanpa kunci")}</option>
              </select>
            </label>
            <p className="muted">
              {modelSettings.has_byok_key
                ? t("ui.settings.key_saved2", "Kunci tersimpan aman.")
                : t("ui.settings.key_none2", "Belum ada kunci.")}
            </p>
            <label>
              {t("ui.ai.key_label", "Kunci AI")}{" "}
              <input
                type="password"
                value={byokKey}
                autoComplete="off"
                placeholder={t("ui.settings.key_paste", "Tempel kunci, lalu simpan")}
                onChange={(event) => setByokKey(event.target.value)}
              />
            </label>
            <button type="button" onClick={saveKey} disabled={byokBusy}>
              {byokBusy ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.save_key", "Simpan kunci")}
            </button>{" "}
            {modelSettings.has_byok_key ? (
              <button type="button" onClick={removeKey} disabled={byokBusy}>
                {t("ui.ai.key_remove", "Hapus kunci")}
              </button>
            ) : null}
            {/* V2-40: quota bars next to the model choice (gsb /ui pattern). */}
            {poolQuota !== null && poolQuota.accounts.length > 0 ? (
              <div style={{ marginTop: "0.5rem" }}>
                <strong>{t("ui.settings.quota", "Kuota akun")}</strong>
                {poolQuota.accounts.map((account) => (
                  <div key={account.account_id} style={{ marginTop: "0.5rem" }}>
                    <span>{account.label}</span>{" "}
                    <span className="muted">
                      {account.available
                        ? t("ui.settings.ready", "siap dipakai")
                        : t("ui.settings.not_ready", "belum bisa dipakai")}
                    </span>
                    {account.windows.map((window) => (
                      <div key={window.window}>
                        <span className="muted">{window.window === "5h" ? t("ui.settings.hours5", "5 jam") : t("ui.settings.days7", "7 hari")}: </span>
                        {window.used_fraction === null || window.used_fraction === undefined ? (
                          <span className="muted">{t("ui.settings.not_tracked", "belum terlacak")}</span>
                        ) : (
                          <>
                            <span className="quota-bar">
                              <span style={{ width: `${Math.round(window.used_fraction * 100)}%` }} />
                            </span>{" "}
                            <span className="muted">
                              {t("ui.settings.used", "{pct}% terpakai", { pct: Math.round(window.used_fraction * 100) })}
                              {window.tokens_remaining !== null &&
                              window.tokens_remaining !== undefined
                                ? `, ${t("ui.settings.left_tokens", "sisa {count}", { count: window.tokens_remaining })}`
                                : ""}
                              {window.reset_in_seconds !== null &&
                              window.reset_in_seconds !== undefined
                                ? `, ${t("ui.settings.reset_in", "pulih dalam {time}", { time: formatQuotaReset(window.reset_in_seconds) })}`
                                : ""}
                            </span>
                          </>
                        )}
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            ) : null}
            {poolQuotaLoaded && poolQuota !== null && poolQuota.accounts.length === 0 ? (
              <p className="muted">{t("ui.settings.no_quota", "Belum ada kuota untuk layanan ini.")}</p>
            ) : null}
            {poolQuotaError ? (
              <p className="muted">{t("ui.settings.quota_failed", "Kuota belum bisa dimuat.")}</p>
            ) : null}
          </div>
        ) : null}
        {modelSettings.source === "local" ? (
          <div>
            <label>
              {t("ui.ai.address", "Alamat layanan")}{" "}
              <input
                type="text"
                value={modelSettings.base_url ?? ""}
                placeholder={DEFAULT_LOCAL_BASE_URL}
                onChange={(event) =>
                  setModelSettings({ ...modelSettings, base_url: event.target.value })
                }
              />
            </label>
            <label>
              {t("ui.ai.model", "Model AI")}{" "}
              <input
                type="text"
                value={modelSettings.model ?? ""}
                placeholder={DEFAULT_LOCAL_MODEL}
                onChange={(event) =>
                  setModelSettings({ ...modelSettings, model: event.target.value })
                }
              />
            </label>
<p className="muted">{t("ui.settings.local_note", "AI di komputer ini butuh komputer kuat.")}</p>
          </div>
        ) : null}
        <button type="button" onClick={saveModelChoice} disabled={modelBusy || !modelLoaded}>
          {modelBusy ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.save_model", "Simpan pilihan AI")}
        </button>
        {modelStatus ? <p className="muted">{modelStatus}</p> : null}
      </div>
      <div className="card">
        <strong>{t("ui.settings.per_task_title", "AI per tugas")}</strong>
<p>{t("ui.settings.per_task_note", "Pilih AI berbeda untuk tiap tugas.")}</p>
        {CAPABILITIES.map((capability) => {
          const route =
            routing.capabilities[capability] ??
            defaultCapabilityRouting().capabilities[capability];
          const options =
            routing.providers?.[capability] ?? CAPABILITY_PROVIDERS[capability];
          return (
            <div key={capability} style={{ marginBottom: "1rem" }}>
              <strong>{capability}</strong>
              <span className="muted"> — {describeCapability(capability, locale)}</span>
              <label>
                {t("ui.settings.service", "Layanan AI")}{" "}
                <select
                  value={route.provider ?? ""}
                  disabled={!routingLoaded}
                  onChange={(event) =>
                    setRoutingDraft(capability, {
                      provider: event.target.value || null,
                    })
                  }
                >
                  <option value="">{t("ui.settings.not_chosen", "Belum dipilih")}</option>
                  {options.map((provider) => (
                    <option key={provider} value={provider}>
                      {provider}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t("ui.settings.model_name", "Nama model")}{" "}
                <input
                  type="text"
                  value={route.model ?? ""}
placeholder={t("ui.settings.model_placeholder_routing", "Nama model, kosongkan untuk bawaan")}
                  disabled={!routingLoaded}
                  onChange={(event) =>
                    setRoutingDraft(capability, { model: event.target.value })
                  }
                />
              </label>
              <label>
                {t("ui.settings.address_optional", "Alamat layanan (opsional)")}{" "}
                <input
                  type="text"
                  value={route.base_url ?? ""}
                  placeholder="https://api.provider.example/v1"
                  disabled={!routingLoaded}
                  onChange={(event) =>
                    setRoutingDraft(capability, { base_url: event.target.value })
                  }
                />
              </label>
              <p className="muted">
                {route.is_default
                  ? t("ui.settings.using_default", "Memakai bawaan.")
                  : t("ui.settings.saved_choice", "Tersimpan: {value}.", { value: `${route.provider ?? "—"}${route.model ? ` / ${route.model}` : ""}` })}
                {route.has_key ? ` ${t("ui.settings.key_saved2", "Kunci tersimpan aman.")}` : ""}
              </p>
              <button
                type="button"
                onClick={() => void saveRoutingChoice(capability)}
                disabled={!routingLoaded || routingBusy === capability}
              >
                {routingBusy === capability ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.save_named", "Simpan {name}", { name: capability })}
              </button>{" "}
              {!route.is_default ? (
                <button
                  type="button"
                  onClick={() => void resetRoutingChoice(capability)}
                  disabled={routingBusy === capability}
                >
                  {t("ui.settings.reset_default", "Kembali ke bawaan")}
                </button>
              ) : null}
            </div>
          );
        })}
        <label>
          {t("ui.settings.key_for_service", "Kunci untuk layanan")}{" "}
          <input
            type="text"
            value={routingKeyProvider}
            placeholder="openrouter"
            onChange={(event) => setRoutingKeyProvider(event.target.value)}
          />
        </label>
        <label>
          {t("ui.ai.key_label", "Kunci AI")}{" "}
          <input
            type="password"
            value={routingKey}
            autoComplete="off"
            placeholder={t("ui.settings.key_paste", "Tempel kunci, lalu simpan")}
            onChange={(event) => setRoutingKey(event.target.value)}
          />
        </label>
        <button type="button" onClick={() => void saveRoutingKeyChoice()} disabled={routingKeyBusy}>
          {routingKeyBusy ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.save_key", "Simpan kunci")}
        </button>{" "}
        <button
          type="button"
          onClick={() => void removeRoutingKeyChoice()}
          disabled={routingKeyBusy}
        >
          {t("ui.ai.key_remove", "Hapus kunci")}
        </button>
<p className="muted">{t("ui.settings.key_one_note", "Satu kunci dipakai untuk tugas yang memilih layanan itu.")}</p>
        {routingStatus ? <p className="muted">{routingStatus}</p> : null}
      </div>
      <div className="card">
        <strong>{t("ui.settings.voice_title", "Suara")}</strong>
<p>{t("ui.settings.voice_note", "Pilih suara masuk dan suara Puspa.")}</p>
        <label htmlFor="voice-asr-provider">{t("ui.settings.voice_in2", "Suara ke teks")}</label>
        <select
          id="voice-asr-provider"
          value={voiceSettings.asr_provider}
          aria-describedby="voice-asr-hint"
          onChange={(event) =>
            setVoiceSettings({
              ...voiceSettings,
              asr_provider: event.target.value as VoiceSettings["asr_provider"],
            })
          }
        >
          {ASR_PROVIDERS.map((provider) => (
            <option key={provider} value={provider}>
              {provider === "none" ? t("ui.settings.voice_none", "Tidak ada") : t("ui.settings.voice_own", "Layanan suara sendiri")}
            </option>
          ))}
        </select>
        <p id="voice-asr-hint" className="muted">
          {describeAsrProvider(voiceSettings.asr_provider, locale)}
        </p>
        {voiceSettings.asr_provider === "openai-compatible" ? (
          <div>
            <label htmlFor="voice-asr-base-url">{t("ui.settings.voice_address_in", "Alamat layanan suara masuk")}</label>
            <input
              id="voice-asr-base-url"
              type="text"
              value={voiceSettings.asr_base_url ?? ""}
              placeholder="https://api.openai.com/v1"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, asr_base_url: event.target.value })
              }
            />
            <label htmlFor="voice-asr-model">{t("ui.settings.model_optional", "Model (opsional)")}</label>
            <input
              id="voice-asr-model"
              type="text"
              value={voiceSettings.asr_model ?? ""}
              placeholder="whisper-1"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, asr_model: event.target.value })
              }
            />
            <p className="muted">
              {voiceSettings.has_asr_key
                ? t("ui.settings.key_saved2", "Kunci tersimpan aman.")
                : t("ui.settings.key_none2", "Belum ada kunci.")}
            </p>
          </div>
        ) : null}
        <label htmlFor="voice-tts-provider">{t("ui.settings.voice_out2", "Teks ke suara")}</label>
        <select
          id="voice-tts-provider"
          value={voiceSettings.tts_provider}
          aria-describedby="voice-tts-hint"
          onChange={(event) =>
            setVoiceSettings({
              ...voiceSettings,
              tts_provider: event.target.value as VoiceSettings["tts_provider"],
            })
          }
        >
          {TTS_PROVIDERS.map((provider) => (
            <option key={provider} value={provider}>
              {provider === "edge"
                ? t("ui.settings.voice_default", "Bawaan, gratis")
                : provider === "browser"
                  ? t("ui.settings.voice_browser", "Suara browser")
                  : provider === "elevenlabs"
                    ? "ElevenLabs"
                    : provider === "openai-compatible"
                      ? t("ui.settings.voice_own", "Layanan suara sendiri")
                      : "Azure Speech"}
            </option>
          ))}
        </select>
        <p id="voice-tts-hint" className="muted">
          {describeTtsProvider(voiceSettings.tts_provider, locale)}
        </p>
        {voiceSettings.tts_provider === "edge" ? (
          <div>
            <label htmlFor="voice-edge-voice">{t("ui.settings.voice_choice", "Pilihan suara")}</label>
            <select
              id="voice-edge-voice"
              value={voiceSettings.tts_voice ?? ""}
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, tts_voice: event.target.value })
              }
            >
              {EDGE_TTS_VOICES.map((voice) => (
                <option key={voice.id} value={voice.id}>
                  {locale === "en" ? voice.labelEn : voice.label}
                </option>
              ))}
            </select>
          </div>
        ) : null}
        {voiceSettings.tts_provider === "elevenlabs" ? (
          <div>
            <label htmlFor="voice-elevenlabs-id">{t("ui.settings.voice_id", "ID suara")}</label>
            <input
              id="voice-elevenlabs-id"
              type="text"
              value={voiceSettings.tts_voice ?? ""}
              placeholder={t("ui.settings.voice_id", "ID suara")}
              aria-describedby="voice-elevenlabs-hint"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, tts_voice: event.target.value })
              }
            />
            <p id="voice-elevenlabs-hint" className="muted">
              {voiceSettings.has_tts_key
                ? t("ui.settings.key_saved2", "Kunci tersimpan aman.")
                : t("ui.settings.key_none2", "Belum ada kunci.")}
            </p>
          </div>
        ) : null}
        {voiceSettings.tts_provider === "openai-compatible" ? (
          <div>
            <label htmlFor="voice-tts-base-url">{t("ui.settings.voice_address_out", "Alamat layanan suara keluar")}</label>
            <input
              id="voice-tts-base-url"
              type="text"
              value={voiceSettings.tts_base_url ?? ""}
              placeholder="https://api.openai.com/v1"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, tts_base_url: event.target.value })
              }
            />
            <label htmlFor="voice-tts-model">{t("ui.settings.model_optional", "Model (opsional)")}</label>
            <input
              id="voice-tts-model"
              type="text"
              value={voiceSettings.tts_model ?? ""}
              placeholder="tts-1"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, tts_model: event.target.value })
              }
            />
            <label htmlFor="voice-tts-voice">{t("ui.settings.voice_choice", "Pilihan suara")}</label>
            <input
              id="voice-tts-voice"
              type="text"
              value={voiceSettings.tts_voice ?? ""}
              placeholder="alloy"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, tts_voice: event.target.value })
              }
            />
            <p className="muted">
              {voiceSettings.has_tts_key
                ? t("ui.settings.key_saved2", "Kunci tersimpan aman.")
                : t("ui.settings.key_none2", "Belum ada kunci.")}
            </p>
          </div>
        ) : null}
        {voiceSettings.tts_provider === "azure" ? (
          <div>
            <label htmlFor="voice-azure-region">{t("ui.settings.voice_region", "Wilayah")}</label>
            <input
              id="voice-azure-region"
              type="text"
              value={voiceSettings.tts_region ?? ""}
              placeholder="southeastasia"
              aria-describedby="voice-azure-hint"
              onChange={(event) =>
                setVoiceSettings({ ...voiceSettings, tts_region: event.target.value })
              }
            />
            <p id="voice-azure-hint" className="muted">
              {t("ui.settings.voice_region_note", "Butuh akun Azure.")}{" "}
              {voiceSettings.has_tts_key
                ? t("ui.settings.key_saved2", "Kunci tersimpan aman.")
                : t("ui.settings.key_none2", "Belum ada kunci.")}
            </p>
          </div>
        ) : null}
        <button type="button" onClick={saveVoiceChoice} disabled={voiceBusy || !voiceLoaded}>
          {voiceBusy ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.save_voice", "Simpan pilihan suara")}
        </button>
        {(voiceSettings.asr_provider === "openai-compatible" ||
          ttsProviderNeedsKey(voiceSettings.tts_provider)) && (
          <div>
            <label htmlFor="voice-key-kind">{t("ui.settings.key_for", "Kunci untuk")}</label>
            <select
              id="voice-key-kind"
              value={voiceKeyKind}
              onChange={(event) =>
                setVoiceKeyKind(event.target.value as "asr" | "tts")
              }
            >
              {voiceSettings.asr_provider === "openai-compatible" ? (
                <option value="asr">{t("ui.settings.voice_in2", "Suara ke teks")}</option>
              ) : null}
              {ttsProviderNeedsKey(voiceSettings.tts_provider) ? (
                <option value="tts">{t("ui.settings.voice_out2", "Teks ke suara")}</option>
              ) : null}
            </select>
            <label htmlFor="voice-key">{t("ui.ai.key_label", "Kunci AI")}</label>
            <input
              id="voice-key"
              type="password"
              value={voiceKey}
              autoComplete="off"
              placeholder={t("ui.settings.key_paste", "Tempel kunci, lalu simpan")}
              onChange={(event) => setVoiceKey(event.target.value)}
            />
            <button type="button" onClick={saveVoiceKeyForKind} disabled={voiceKeyBusy}>
              {voiceKeyBusy ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.save_voice_key", "Simpan kunci suara")}
            </button>{" "}
            {(voiceKeyKind === "asr" ? voiceSettings.has_asr_key : voiceSettings.has_tts_key) ? (
              <button type="button" onClick={removeVoiceKeyForKind} disabled={voiceKeyBusy}>
                {t("ui.settings.remove_voice_key", "Hapus kunci suara")}
              </button>
            ) : null}
          </div>
        )}
        {voiceStatus ? (
          <p role="status" className="muted">
            {voiceStatus}
          </p>
        ) : null}
      </div>
        </>
      ) : (
        <div className="card">
          <p className="muted">
            {gate === "blocked"
              ? t("ui.settings.private_only_note", "Pilihan ini hanya ada di Puspa punyamu.")
              : t("ui.settings.checking_mode", "Memeriksa…")}
          </p>
        </div>
      )}
      {privateGate ? (
      <div className="card">
        <strong>{t("ui.settings.stats_title", "Statistik pemakaian")}</strong>
<p>{t("ui.settings.stats_note2", "Bantu perbaiki Puspa. Tanpa isi pesan. Opsional.")}</p>
        <label>
          <input
            type="checkbox"
            checked={telemetrySettings.env_override ?? telemetrySettings.enabled}
            disabled={telemetrySettings.env_override !== null}
            onChange={(event) =>
              setTelemetrySettings({ ...telemetrySettings, enabled: event.target.checked })
            }
          />{" "}
          {t("ui.settings.stats_send", "Kirim statistik tanpa nama")}
        </label>
        {locale === "id" ? <p className="muted">{describeTelemetry(telemetrySettings)}</p> : null}
        <button
          type="button"
          onClick={saveTelemetryChoice}
          disabled={
            telemetryBusy || !telemetryLoaded || telemetrySettings.env_override !== null
          }
        >
          {telemetryBusy ? t("ui.common.saving", "Menyimpan…") : t("ui.settings.stats_save", "Simpan pilihan")}
        </button>
        {telemetryStatus ? (
          <p role="status" className="muted">
            {telemetryStatus}
          </p>
        ) : null}
      </div>
      ) : null}
      {privateGate ? (
      <div className="card">
        <ProviderLoginPanel
          providers={providers}
          loading={!providersLoaded}
          error={providersError}
          onStartLogin={(provider) => startProviderLogin(provider)}
          onPollDevice={(provider, pollKey) => pollProviderDeviceLogin(provider, pollKey)}
          onFinishToken={async (provider, token) => {
            await finishProviderTokenLogin(provider, token);
          }}
          onLogout={async (provider) => {
            await logoutProvider(provider);
          }}
          onRefresh={() => void loadProviders()}
        />
      </div>
      ) : null}
      {privateGate ? (
      <div className="card">
        <strong>{t("ui.settings.notifications", "Notifikasi")}</strong>
        <p>{t("ui.settings.notif_note", "Puspa memberi tahu saat ada yang perlu izinmu.")}</p>
        <button type="button" onClick={enableNotifications} disabled={pushBusy}>
          {pushBusy ? t("ui.settings.notif_busy", "Mengaktifkan…") : t("ui.settings.notif_on2", "Izinkan notifikasi")}
        </button>
        {pushStatus ? <p className="muted">{pushStatus}</p> : null}
      </div>
      ) : null}
      {privateGate ? (
        <>
          <AutonomyDialPanel />
          <ComputerPanel />
        </>
      ) : null}
      </details>
    </div>
  );
}
