/**
 * Voice choice state for the Settings screen (V2-30).
 *
 * Pure helpers around the `VoiceSettings` wire type from
 * `../api/client`: the ASR and TTS providers the picker offers,
 * the Edge TTS voices (Indonesian first), and the same base-URL
 * validation the server enforces (`puspa/pwa/voice_settings.py`),
 * so the screen can refuse a bad URL before anything is sent.
 */
import type { VoiceSettings } from "../api/client";
import { validateBaseUrl } from "./modelSettings";

export type { VoiceSettings };

/** ASR providers the Settings picker offers. */
export type AsrProvider = VoiceSettings["asr_provider"];

/** TTS providers the Settings picker offers. */
export type TtsProvider = VoiceSettings["tts_provider"];

/** The ASR providers, in display order. */
export const ASR_PROVIDERS: AsrProvider[] = ["none", "openai-compatible"];

/** The TTS providers, in display order (free default first). */
export const TTS_PROVIDERS: TtsProvider[] = [
  "edge",
  "browser",
  "elevenlabs",
  "openai-compatible",
  "azure",
];

/** One Edge TTS voice: id, display label, language tag. */
export interface EdgeVoice {
  id: string;
  label: string;
  labelEn: string;
  lang: string;
}

/**
 * Edge TTS voices offered in Settings. Indonesian first (the
 * default), then a small English set. Mirrors
 * `puspa/voice/edge_tts.py` (EDGE_TTS_VOICES); keep both lists
 * in step when a voice is added.
 */
export const EDGE_TTS_VOICES: EdgeVoice[] = [
  { id: "id-ID-GadisNeural", label: "Gadis (Indonesia, perempuan)", labelEn: "Gadis (Indonesian, female)", lang: "id-ID" },
  { id: "id-ID-ArdiNeural", label: "Ardi (Indonesia, laki-laki)", labelEn: "Ardi (Indonesian, male)", lang: "id-ID" },
  { id: "en-US-AriaNeural", label: "Aria (Amerika, perempuan)", labelEn: "Aria (US English, female)", lang: "en-US" },
  { id: "en-US-GuyNeural", label: "Guy (Amerika, laki-laki)", labelEn: "Guy (US English, male)", lang: "en-US" },
  { id: "en-US-JennyNeural", label: "Jenny (Amerika, perempuan)", labelEn: "Jenny (US English, female)", lang: "en-US" },
  { id: "en-GB-SoniaNeural", label: "Sonia (Inggris, perempuan)", labelEn: "Sonia (UK English, female)", lang: "en-GB" },
  { id: "en-GB-RyanNeural", label: "Ryan (Inggris, laki-laki)", labelEn: "Ryan (UK English, male)", lang: "en-GB" },
  { id: "en-AU-NatashaNeural", label: "Natasha (Australia, perempuan)", labelEn: "Natasha (Australian English, female)", lang: "en-AU" },
];

/** The voice a user who never opened Settings hears. */
export const DEFAULT_EDGE_VOICE = "id-ID-GadisNeural";

/** The selection for a user who never opened the picker. */
export function defaultVoiceSettings(): VoiceSettings {
  return {
    asr_provider: "none",
    asr_base_url: null,
    asr_model: null,
    tts_provider: "edge",
    tts_voice: DEFAULT_EDGE_VOICE,
    tts_model: null,
    tts_base_url: null,
    tts_region: null,
    has_asr_key: false,
    has_tts_key: false,
  };
}

/** One-line explanation of what each ASR provider means, for the picker. */
export function describeAsrProvider(provider: AsrProvider, locale = "id"): string {
  if (locale === "en") {
    return provider === "none"
      ? "Voice to text is off. Recordings are not turned into text."
      : "Voice to text uses your chosen service. It needs a safely saved key.";
  }
  return provider === "none"
    ? "Suara ke teks mati. Rekaman belum diubah jadi teks."
    : "Suara ke teks lewat layanan pilihanmu. Butuh kunci tersimpan aman.";
}

/** One-line explanation of what each TTS provider means, for the picker. */
export function describeTtsProvider(provider: TtsProvider, locale = "id"): string {
  if (locale === "en") {
    switch (provider) {
      case "edge": return "Free, with no key. Includes Indonesian voices.";
      case "browser": return "This browser's voice. Free, quality depends on the device.";
      case "elevenlabs": return "ElevenLabs voice. It needs a safely saved key.";
      case "openai-compatible": return "Voice through your chosen service. It needs a safely saved key.";
      case "azure": return "Azure Speech with a free limit. It needs an Azure account and region.";
    }
  }
  switch (provider) {
    case "edge": return "Gratis, tanpa kunci. Ada suara Indonesia.";
    case "browser": return "Suara dari browser ini. Gratis, mutu tergantung perangkat.";
    case "elevenlabs": return "Suara ElevenLabs. Butuh kunci tersimpan aman.";
    case "openai-compatible": return "Suara lewat layanan pilihanmu. Butuh kunci tersimpan aman.";
    case "azure": return "Azure Speech gratis terbatas. Butuh akun Azure dan wilayah.";
  }
}

/**
 * Whether the picked TTS provider needs a key in the vault.
 * Edge and browser need none.
 */
export function ttsProviderNeedsKey(provider: TtsProvider): boolean {
  return provider === "elevenlabs" || provider === "openai-compatible" || provider === "azure";
}

/**
 * Fill in the per-provider defaults for a selection the user is
 * about to save: Edge gets the default Indonesian voice when the
 * user left it blank; the rest keep what the user typed.
 */
export function withVoiceDefaults(settings: VoiceSettings): VoiceSettings {
  if (settings.tts_provider === "edge") {
    return {
      ...settings,
      tts_voice: settings.tts_voice?.trim() ? settings.tts_voice.trim() : DEFAULT_EDGE_VOICE,
    };
  }
  return { ...settings };
}

export { validateBaseUrl };
