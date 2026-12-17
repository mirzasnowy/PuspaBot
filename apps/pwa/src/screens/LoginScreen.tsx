export function LoginScreen() {
  return (
    <div className="login-screen">
      <img
        className="login-mascot"
        src="/static/puspa-logo.png"
        alt="Logo Puspa"
        width={112}
        height={112}
      />
      <h1>Halo, saya Puspa.</h1>
      <p>
        Agen pribadi yang membandingkan harga dan menyiapkan pembayaran tagihan — semua
        tindakan keluar menunggu persetujuanmu dulu.
      </p>
      <a className="button-primary login-demo" href="/demo/start">
        Coba Public Showcase
      </a>
      <p className="muted">
        Tanpa akun, tanpa API key. Ini showcase simulasi bersama; data diberi label jelas dan server menolak menyimpan key. PuspaBot sebenarnya adalah Private Instance milikmu sendiri.
      </p>
      <a className="button-secondary login-google" href="/auth/google">
        Masuk dengan Google (instance privat)
      </a>
    </div>
  );
}
