import { useEffect, useState } from "react";
import { TABS, type ScreenName } from "../api/bootstrap";
import { StopAllButton } from "./StopAllButton";
import { useLanguage } from "../state/language";

/** Ikon garis sederhana per tab (dekoratif, label teks yang dibaca). */
const ICONS: Record<string, string> = {
  chat: "M4 5h16v11H9l-5 4z",
  tasks: "M5 6h14M5 12h14M5 18h9",
  memory: "M12 4a5 5 0 0 1 5 5c0 3-2 4-2 7H9c0-3-2-4-2-7a5 5 0 0 1 5-5zM9 20h6",
  modules: "M5 5h6v6H5zM13 5h6v6h-6zM5 13h6v6H5zM13 13h6v6h-6z",
  settings:
    "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1",
};

export function OfflinePill() {
  const { t } = useLanguage();
  const [online, setOnline] = useState(
    typeof navigator === "undefined" ? true : navigator.onLine,
  );
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);
  if (online) return null;
  return (
    <p className="offline-pill" role="status">
      {t("ui.nav.offline", "Offline. Halaman tersimpan tetap bisa dibuka.")}
    </p>
  );
}

/**
 * Navigasi utama: tepat 5 tab (Beranda/Aktivitas/Memori/Modul/
 * Pengaturan). Mobile = bottom nav, desktop = sidebar 248px
 * (diatur di styles.css, satu pohon <nav> yang sama).
 */
export function Nav({
  current,
  botName,
  pendingApprovals = 0,
  deploymentMode,
}: {
  current: ScreenName;
  botName?: string;
  pendingApprovals?: number;
  deploymentMode?: string;
}) {
  const { t } = useLanguage();
  if (current === "login") return null;
  return (
    <header className="app-nav">
      <div className="nav-brand">
        <img src="/static/icon-192.png" alt="" width={36} height={36} />
        <strong>{botName?.trim() || "Puspa"}</strong>
      </div>
      <nav aria-label={t("ui.nav.main", "Utama")}>
        <ul className="nav-list">
          {TABS.map((s) => (
            <li key={s.name}>
              <a
                href={s.path}
                className={current === s.name ? "nav-link active" : "nav-link"}
                aria-current={current === s.name ? "page" : undefined}
              >
                <svg
                  className="nav-icon"
                  viewBox="0 0 24 24"
                  width={22}
                  height={22}
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={1.8}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d={ICONS[s.name]} />
                </svg>
                <span>{t(`ui.nav.${s.name === "chat" ? "home" : s.name === "tasks" ? "activity" : s.name + "2"}`, s.label)}</span>
                {s.name === "tasks" && pendingApprovals > 0 ? (
                  <span
                    className="nav-dot"
                    aria-label={t("ui.nav.pending_label", "{count} perlu izinmu", { count: pendingApprovals })}
                  />
                ) : null}
              </a>
            </li>
          ))}
        </ul>
      </nav>
      {deploymentMode === "private" ? (
        <div className="nav-foot">
          <StopAllButton />
        </div>
      ) : null}
    </header>
  );
}
