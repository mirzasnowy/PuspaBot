import { useEffect, useState } from "react";
import type { PuspaBootstrap } from "../api/bootstrap";
import { LANGUAGE_OPTIONS, loadCatalog, rememberLocale, useLanguage } from "../state/language";

interface LoginFacts { mode?: string; google: boolean; password: boolean; registration: boolean; }

function factsFromBootstrap(bootstrap?: PuspaBootstrap): LoginFacts | null {
  const demo = bootstrap?.demo;
  if (!demo?.deployment_mode) return null;
  return {
    mode: demo.deployment_mode,
    google: demo.google_login_enabled === true,
    password: demo.password_auth_enabled === true,
    registration: demo.registration_open === true,
  };
}

export function LoginScreen({ bootstrap }: { bootstrap?: PuspaBootstrap } = {}) {
  const { t, locale } = useLanguage();
  const [facts, setFacts] = useState<LoginFacts | null>(() => factsFromBootstrap(bootstrap));
  const [creating, setCreating] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (facts) return;
    let cancelled = false;
    fetch("/api/demo/status", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (cancelled || !data) return;
        setFacts({
          mode: data.deployment_mode,
          google: false,
          password: data.password_auth_enabled === true,
          registration: data.registration_open === true,
        });
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [facts]);

  const showcase = facts?.mode === "showcase";
  const showPassword = Boolean(facts?.password && !showcase);
  const showGoogle = Boolean(facts?.google && !showcase);

  async function submitPassword(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const response = await fetch(creating ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ email: email.trim(), password }),
      });
      if (!response.ok) {
        setError(creating
          ? t("ui.login.create_failed", "Akun belum bisa dibuat. Coba lagi.")
          : t("ui.login.failed2", "Email atau kata sandi salah."));
        return;
      }
      window.location.href = "/chat";
    } catch {
      setError(t("ui.common.unknown_error", "Ada yang salah. Coba lagi."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-screen">
      <img className="login-mascot" src="/static/puspa-logo.png" alt={t("ui.login.logo", "Logo Puspa")} width={112} height={112} />
      <h1>{t("ui.login.hello", "Halo, saya Puspa.")}</h1>
      <p>{t("ui.login.tagline2", "Bandingkan harga. Siapkan tagihan. Semua perlu izinmu.")}</p>
      {!facts ? <p className="muted">{t("ui.login.checking", "Memeriksa…")}</p> : null}
      {showcase ? (
        <>
          <a className="button-primary login-demo" href={`/demo/start?locale=${locale}`}>{t("ui.login.try_showcase", "Coba halaman publik")}</a>
          <p className="muted">{t("ui.login.demo_note2", "Belum tersedia. Jangan masukkan data pribadi.")}</p>
        </>
      ) : null}
      {showPassword ? (
        <form className="stacked-form" onSubmit={submitPassword}>
          <p className="muted">{t("ui.login.own_note2", "Masuk sebagai pemilik.")}</p>
          <label>
            {t("ui.login.email", "Email")}
            <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label>
            {t("ui.login.password", "Kata sandi")}
            <input type="password" autoComplete={creating ? "new-password" : "current-password"} required minLength={creating ? 10 : undefined} value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          {creating ? <p className="muted">{t("ui.login.password_hint", "Minimal 10 karakter.")}</p> : null}
          {error ? <p role="alert" className="error">{error}</p> : null}
          <button type="submit" className="button-primary" disabled={busy}>
            {creating ? t("ui.login.create_owner", "Buat akun pemilik") : t("ui.login.sign_in", "Masuk")}
          </button>
          {facts?.registration ? (
            <button type="button" className="button-secondary" onClick={() => { setCreating(!creating); setError(""); }}>
              {creating ? t("ui.login.have_account", "Sudah punya akun? Masuk") : t("ui.login.no_account", "Belum punya akun? Buat akun pemilik")}
            </button>
          ) : null}
        </form>
      ) : null}
      {showGoogle ? (
        <a className="button-secondary login-google" href="/auth/google">{t("ui.login.google", "Masuk dengan Google")}</a>
      ) : null}
      <label>
        {t("ui.login.language", "Bahasa")}{" "}
        <select value={locale} onChange={(e) => { rememberLocale(e.target.value); void loadCatalog(e.target.value); }}>
          {LANGUAGE_OPTIONS.map((option) => (
            <option key={option.code} value={option.code}>{option.label}</option>
          ))}
        </select>
      </label>
    </div>
  );
}
