import { LANGUAGE_OPTIONS, loadCatalog, rememberLocale, useLanguage } from "../state/language";

export function LoginScreen() {
  const { t, locale } = useLanguage();
  return (
    <div className="login-screen">
      <img
        className="login-mascot"
        src="/static/puspa-logo.png"
        alt={t("ui.login.logo", "Logo Puspa")}
        width={112}
        height={112}
      />
      <h1>{t("ui.login.hello", "Halo, saya Puspa.")}</h1>
      <p>
        Bandingkan harga. Siapkan tagihan. Semua perlu izinmu.
      </p>
      <a className="button-primary login-demo" href="/demo/start">{t("ui.login.try_showcase", "Coba demo")}</a>
      <p className="muted">
        Contoh saja. Jangan masukkan data pribadi.
      </p>
      <label>
        Bahasa / Language{" "}
        <select
          value={locale}
          onChange={(e) => {
            rememberLocale(e.target.value);
            void loadCatalog(e.target.value);
          }}
        >
          {LANGUAGE_OPTIONS.map((option) => (
            <option key={option.code} value={option.code}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <a className="button-secondary login-google" href="/auth/google">{t("ui.login.google", "Masuk")}</a>
    </div>
  );
}
