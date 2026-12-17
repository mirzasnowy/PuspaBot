import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ModulesScreen } from "./ModulesScreen";

describe("ModulesScreen honesty", () => {
  it("showcase: Example badge and CTA carries intent, no connectors tab", () => {
    render(<ModulesScreen bootstrap={{ demo: { deployment_mode: "showcase" } }} />);
    expect(screen.getAllByText("Contoh").length).toBeGreaterThan(0);
    expect(screen.queryByText("Konektor")).toBeNull();
    fireEvent.click(screen.getByText("Bandingkan Harga"));
    const cta = screen.getByText("Lihat contoh di Beranda");
    expect(cta.getAttribute("href")).toBe("/chat?intent=price_compare");
    expect(screen.getByText("Contoh saja. Uang tidak bergerak.")).toBeTruthy();
  });
  it("private: unavailable, no CTA", () => {
    render(<ModulesScreen bootstrap={{ demo: { deployment_mode: "private" } }} />);
    fireEvent.click(screen.getByText("Bandingkan Harga"));
    expect(screen.getByText("Belum tersedia di Puspa punyamu.")).toBeTruthy();
    expect(screen.queryByText("Lihat contoh di Beranda")).toBeNull();
  });
});
