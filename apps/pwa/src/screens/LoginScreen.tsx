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
        Coba Mode Demo
      </a>
      <p className="muted">
        Tanpa akun, tanpa API key. Data demo diberi label simulasi yang jelas.
      </p>
      <a className="button-secondary login-google" href="/auth/google">
        Masuk dengan Google
      </a>
    </div>
  );
}
