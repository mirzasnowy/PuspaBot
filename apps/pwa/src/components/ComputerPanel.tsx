import { translate as t } from "../state/language";
import { useEffect, useState } from "react";
import {
  addComputerAllowlistApp,
  clearComputerStop,
  fetchComputerAllowlist,
  fetchComputerAudit,
  fetchComputerStop,
  removeComputerAllowlistApp,
  requestComputerStop,
  type ComputerAllowlist,
  type ComputerAllowlistChange,
  type ComputerAuditEntry,
  type ComputerAuditList,
  type ComputerStopState,
} from "../api/client";

/**
 * The desktop-hands panel (V2-35), shown on the Settings screen.
 *
 * Three controls in one card:
 *
 * - Allowlist: apps whose normal clicks run without asking. Add
 *   an app once and the agent clicks freely inside it; take it
 *   off and its clicks ask again. Destructive actions (clipboard
 *   write, drag, closing a window) always ask, even in an
 *   allowlisted app.
 * - Emergency stop: two taps to halt the hands immediately (a
 *   running task stops at the next step). The stopped state
 *   stays visible until the user taps "Jalankan lagi".
 * - Audit: the newest computer actions from the ledger (what
 *   action, which target, tier, decision, outcome). Never shows
 *   clipboard content or typed text, only their lengths.
 *
 * All data comes from the server (`/api/computer/*`); the panel
 * never keeps its own copy of the allowlist or the stop flag.
 */
export function ComputerPanel({
  loadAllowlist = fetchComputerAllowlist,
  addApp = addComputerAllowlistApp,
  removeApp = removeComputerAllowlistApp,
  loadStop = fetchComputerStop,
  requestStop = requestComputerStop,
  clearStop = clearComputerStop,
  loadAudit = fetchComputerAudit,
}: {
  loadAllowlist?: () => Promise<ComputerAllowlist>;
  addApp?: (app: string) => Promise<ComputerAllowlistChange>;
  removeApp?: (app: string) => Promise<ComputerAllowlistChange>;
  loadStop?: () => Promise<ComputerStopState>;
  requestStop?: (reason: string) => Promise<ComputerStopState>;
  clearStop?: (reason: string) => Promise<ComputerStopState>;
  loadAudit?: (limit: number) => Promise<ComputerAuditList>;
}) {
  const [apps, setApps] = useState<string[]>([]);
  const [stop, setStop] = useState<ComputerStopState | null>(null);
  const [entries, setEntries] = useState<ComputerAuditEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [newApp, setNewApp] = useState("");
  const [confirmingStop, setConfirmingStop] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([loadAllowlist(), loadStop(), loadAudit(20)])
      .then(([allowlist, stopState, audit]) => {
        if (cancelled) return;
        if (!allowlist || !Array.isArray(allowlist.apps)) {
          throw new Error(t("ui.computer.apps_failed", "Daftar aplikasi tidak bisa dibaca."));
        }
        if (!stopState || typeof stopState.active !== "boolean") {
          throw new Error(t("ui.computer.stop_status_failed", "Status berhenti tidak bisa dibaca."));
        }
        if (!audit || !Array.isArray(audit.entries)) {
          throw new Error(t("ui.computer.audit_failed", "Riwayat tidak bisa dibaca."));
        }
        setApps(allowlist.apps);
        setStop(stopState);
        setEntries(audit.entries);
      })
      .catch((err: unknown) => {
        if (!cancelled)
          setError(
            t("ui.computer.load_failed", "Panel komputer gagal dimuat: {error}", { error: err instanceof Error ? err.message : t("ui.common.unknown_error_plain", "Ada yang salah. Coba lagi.") }),
          );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [loadAllowlist, loadStop, loadAudit]);

  async function add() {
    const name = newApp.trim();
    if (!name) return;
    setBusy(true);
    setStatus("");
    setError("");
    try {
      const changed = await addApp(name);
      if (changed.changed) setApps((current) => [...current, changed.app]);
      setStatus(t("ui.computer.app_allowed", "{app} sekarang diizinkan. Klik biasa di dalamnya tidak tanya lagi.", { app: changed.app }));
      setNewApp("");
    } catch (err) {
      setError(
        t("ui.computer.add_failed", "Gagal menambah {name}: {error}", { name, error: err instanceof Error ? err.message : t("ui.common.unknown_error_plain", "Ada yang salah. Coba lagi.") }),
      );
    } finally {
      setBusy(false);
    }
  }

  async function revoke(app: string) {
    setBusy(true);
    setStatus("");
    setError("");
    try {
      const changed = await removeApp(app);
      if (changed.changed) setApps((current) => current.filter((item) => item !== app));
      setStatus(t("ui.computer.app_revoked", "{app} dicabut. Klik di dalamnya tanya lagi.", { app }));
    } catch (err) {
      setError(
        t("ui.computer.revoke_failed", "Gagal mencabut {app}: {error}", { app, error: err instanceof Error ? err.message : t("ui.common.unknown_error_plain", "Ada yang salah. Coba lagi.") }),
      );
    } finally {
      setBusy(false);
    }
  }

  async function pressStop() {
    if (!confirmingStop) {
      setConfirmingStop(true);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const state = await requestStop(t("ui.computer.stopped_reason", "Dihentikan dari panel komputer"));
      setStop(state);
      setStatus(t("ui.panel.stopped", "Berhenti."));
    } catch (err) {
      setError(
        t("ui.computer.stop_failed", "Gagal menghentikan: {error}", { error: err instanceof Error ? err.message : t("ui.common.unknown_error_plain", "Ada yang salah. Coba lagi.") }),
      );
    } finally {
      setBusy(false);
      setConfirmingStop(false);
    }
  }

  async function resume() {
    setBusy(true);
    setError("");
    try {
      const state = await clearStop(t("ui.computer.restarted_reason", "Dijalankan lagi dari panel komputer"));
      setStop(state);
      setStatus(t("ui.panel.running_again", "Jalan lagi."));
    } catch (err) {
      setError(
        t("ui.computer.restart_failed", "Gagal menjalankan lagi: {error}", { error: err instanceof Error ? err.message : t("ui.common.unknown_error_plain", "Ada yang salah. Coba lagi.") }),
      );
    } finally {
      setBusy(false);
    }
  }

  async function reloadAudit() {
    setBusy(true);
    try {
      const audit = await loadAudit(20);
      setEntries(audit.entries);
    } catch (err) {
      setError(
        t("ui.computer.audit_load_failed", "Riwayat gagal dimuat: {error}", { error: err instanceof Error ? err.message : t("ui.common.unknown_error_plain", "Ada yang salah. Coba lagi.") }),
      );
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return (
      <div className="card">
        <strong>{t("ui.panel.computer", "Tangan komputer")}</strong>
        <p className="muted">{t("ui.panel.loading", "Memuat…")}</p>
      </div>
    );
  }

  return (
    <div className="card">
      <strong>{t("ui.panel.computer", "Tangan komputer")}</strong>
      <p>{t("ui.panel.computer_note", "Klik biasa gratis di aplikasi yang kamu izinkan. Tindakan berisiko selalu tanya dulu. Semua tindakan tercatat.")}</p>
      {error ? (
        <p aria-live="polite" className="error">
          {error}
        </p>
      ) : null}
      {status ? <p aria-live="polite">{status}</p> : null}

      <strong>{t("ui.modules.connectors", "Aplikasi terhubung")}</strong>
      {apps.length === 0 ? (
        <p className="muted">{t("ui.panel.ask_first", "Tanya dulu")}</p>
      ) : (
        <ul>
          {apps.map((app) => (
            <li key={app}>
              {app}{" "}
              <button type="button" onClick={() => void revoke(app)} disabled={busy}>
                {t("ui.panel.remove", "Cabut")}
              </button>
            </li>
          ))}
        </ul>
      )}
      <label>
        {t("ui.panel.add_app", "Tambah aplikasi")}
        <input
          type="text"
          value={newApp}
          onChange={(event) => setNewApp(event.target.value)}
          placeholder={t("ui.panel.app_example", "Contoh: Notes")}
        />
      </label>
      <button type="button" onClick={() => void add()} disabled={busy || !newApp.trim()}>
        {t("ui.panel.add", "Tambah")}
      </button>

      <strong>{t("ui.panel.stop_computer", "Hentikan tangan komputer")}</strong>
      {stop?.active ? (
        <p aria-live="polite">
          {t("ui.panel.stopped_reason", "Dihentikan")}{stop.reason ? `: ${stop.reason}` : ""}.{" "}
          <button type="button" onClick={() => void resume()} disabled={busy}>
            {t("ui.panel.resume", "Jalankan lagi")}
          </button>
        </p>
      ) : (
        <p>
          <button
            type="button"
            className="button-danger"
            onClick={() => void pressStop()}
            disabled={busy}
          >
            {busy ? t("ui.panel.stopping", "Menghentikan…") : confirmingStop ? t("ui.panel.confirm_stop", "Yakin hentikan?") : t("ui.panel.stop_computer", "Hentikan tangan komputer")}
          </button>{" "}
          {confirmingStop && !busy ? (
            <button type="button" className="button-secondary" onClick={() => setConfirmingStop(false)}>
              {t("ui.panel.cancel", "Batal")}
            </button>
          ) : null}
        </p>
      )}

      <strong>{t("ui.audit.title", "Riwayat aman")}</strong>
      <button type="button" onClick={() => void reloadAudit()} disabled={busy}>
        {t("ui.panel.reload", "Muat ulang")}
      </button>
      {entries.length === 0 ? (
        <p className="muted">{t("ui.audit.empty", "Belum ada riwayat.")}</p>
      ) : (
        <ul>
          {entries.slice(0, 20).map((entry, index) => (
            <li key={entry.id ?? index}>
              {entry.computer_action ?? entry.computer_stop ?? entry.type}{" "}
              {entry.target ? `(${entry.target})` : ""} {entry.tier ? `[${entry.tier}]` : ""}{" "}
              {entry.decision ?? ""} {entry.outcome ?? ""}{" "}
              {entry.created_at ? new Date(entry.created_at).toLocaleString() : ""}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
