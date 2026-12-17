/**
 * Server bootstrap: the FastAPI app embeds the screen's real data as
 * `window.__PUSPA_BOOTSTRAP__` JSON in the served HTML (see
 * `docs/openapi-pwa.yaml`, schema `Bootstrap`). The SPA hydrates its
 * per-screen stores from it, so the first paint already has real
 * data and no extra fetch is needed. When the page is served without
 * a bootstrap (dev server, or the Jinja fallback), every field
 * defaults to empty.
 */
import type { Bootstrap } from "./client";

declare global {
  interface Window {
    __PUSPA_BOOTSTRAP__?: PuspaBootstrap;
  }
}

export type ScreenName =
  | "chat"
  | "tasks"
  | "modules"
  | "connectors"
  | "memory"
  | "settings"
  | "personas"
  | "office"
  | "live"
  | "replay"
  | "artifacts"
  | "insights"
  | "onboarding"
  | "mockup"
  | "rooms"
  | "morning"
  | "diagnostics"
  | "hub"
  | "wiki"
  | "login";

/**
 * Navigasi yang terlihat user: tepat 5 tab. Harga dan tagihan
 * adalah kemampuan agen lewat Beranda, bukan tab. Layar lain
 * (ruang, galeri, mockup, hub, diagnostik, persona, kantor,
 * live, replay, artefak, insights, pagi, wiki, onboarding)
 * disembunyikan dari navigasi untuk demo ini.
 */
export const TABS: { name: ScreenName; path: string; label: string }[] = [
  { name: "chat", path: "/chat", label: "Beranda" },
  { name: "tasks", path: "/tasks", label: "Aktivitas" },
  { name: "memory", path: "/memory", label: "Memori" },
  { name: "modules", path: "/modules", label: "Modul" },
  { name: "settings", path: "/settings", label: "Pengaturan" },
];

export const SCREENS: { name: ScreenName; path: string; label: string }[] = [
  { name: "chat", path: "/chat", label: "Chat" },
  { name: "tasks", path: "/tasks", label: "Tugas" },
  { name: "modules", path: "/modules", label: "Modul" },
  { name: "connectors", path: "/connectors", label: "Konektor" },
  { name: "memory", path: "/memory", label: "Memori" },
  { name: "settings", path: "/settings", label: "Pengaturan" },
  { name: "personas", path: "/personas", label: "Persona" },
  { name: "office", path: "/office", label: "Kantor" },
  { name: "live", path: "/live", label: "Live" },
  { name: "replay", path: "/replay", label: "Replay" },
  { name: "artifacts", path: "/artifacts", label: "Artefak" },
  { name: "insights", path: "/insights", label: "Insights" },
  { name: "onboarding", path: "/onboarding", label: "Onboarding" },
  { name: "mockup", path: "/mockup", label: "Mockup" },
  { name: "rooms", path: "/rooms", label: "Ruang" },
  { name: "morning", path: "/morning", label: "Pagi" },
  { name: "diagnostics", path: "/diagnostics", label: "Diagnostik" },
  { name: "hub", path: "/hub", label: "Hub Skill" },
  { name: "wiki", path: "/wiki", label: "Wiki" },
];

/** Fakta mode deploy dari server (bootstrap render pertama). */
export interface BootstrapDemo {
  enabled?: boolean;
  is_demo_user?: boolean;
  label?: string;
  deployment_mode?: "private" | "showcase" | "hosted";
  byok_storage_enabled?: boolean;
  google_login_enabled?: boolean;
  password_auth_enabled?: boolean;
  registration_open?: boolean;
}

export type PuspaBootstrap = Bootstrap & { demo?: BootstrapDemo };

/**
 * Gate form key: "private" hanya bila bootstrap eksplisit private +
 * BYOK boleh disimpan + bukan demo. Showcase/hosted/demo = "blocked".
 * Field tidak ada (shell lama dari cache SW, dev server) = "unknown"
 * dan UI wajib menahan form sampai /health eksplisit private.
 */
export type DeploymentGate = "private" | "blocked" | "unknown";

export function gateFromBootstrap(
  bootstrap?: PuspaBootstrap | null,
): DeploymentGate {
  const demo = bootstrap?.demo;
  if (!demo) return "unknown";
  if (
    demo.enabled === true ||
    demo.is_demo_user === true ||
    demo.deployment_mode === "showcase" ||
    demo.deployment_mode === "hosted"
  ) {
    return "blocked";
  }
  if (
    demo.deployment_mode === "private" &&
    demo.byok_storage_enabled === true &&
    demo.enabled === false &&
    demo.is_demo_user === false
  ) {
    return "private";
  }
  return "unknown";
}

export function readBootstrap(): PuspaBootstrap {
  if (typeof window === "undefined") return {};
  return window.__PUSPA_BOOTSTRAP__ ?? {};
}

/** Current screen from the bootstrap, falling back to the URL path. */
export function currentScreen(bootstrap: Bootstrap): ScreenName {
  if (bootstrap.screen) return bootstrap.screen;
  const path = window.location.pathname.replace(/\/$/, "") || "/chat";
  const found = SCREENS.find((s) => s.path === path);
  if (found) return found.name;
  if (path === "/masuk") return "login";
  return "chat";
}
