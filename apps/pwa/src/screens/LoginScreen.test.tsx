import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { LoginScreen } from "./LoginScreen";

describe("LoginScreen mode gate", () => {
  it("showcase: unavailable, no demo CTA, no Google, no password", () => {
    render(<LoginScreen bootstrap={{ demo: { deployment_mode: "showcase", google_login_enabled: false, password_auth_enabled: false, registration_open: false } }} />);
    expect(screen.getByText("Belum tersedia di sini. Masuk di Puspa punyamu.")).toBeTruthy();
    expect(screen.queryByText("Coba contoh")).toBeNull();
    expect(screen.queryByText(/Google/)).toBeNull();
    expect(screen.queryByLabelText(/Kata sandi/)).toBeNull();
  });
  it("private: owner password, register when open, no demo, Google only if configured", () => {
    render(<LoginScreen bootstrap={{ demo: { deployment_mode: "private", google_login_enabled: false, password_auth_enabled: true, registration_open: true } }} />);
    expect(screen.getByLabelText(/Email/)).toBeTruthy();
    expect(screen.getByLabelText(/Kata sandi/)).toBeTruthy();
    expect(screen.queryByText("Coba contoh")).toBeNull();
    expect(screen.queryByText(/Google/)).toBeNull();
  });
});
