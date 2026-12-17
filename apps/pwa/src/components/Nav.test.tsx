import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Nav } from "./Nav";

describe("Nav brand name (V2-27)", () => {
  it("shows the bot's own name instead of a hardcoded one", () => {
    render(<Nav current="chat" botName="Bimo" />);
    expect(screen.getByText("Bimo")).toBeTruthy();
    expect(screen.queryByText("Puspa")).toBeNull();
  });

  it("falls back to Puspa when no bot name is given", () => {
    render(<Nav current="chat" />);
    expect(screen.getByText("Puspa")).toBeTruthy();
  });
});

describe("Nav 5 tab demo", () => {
  it("shows exactly Beranda/Aktivitas/Memori/Modul/Pengaturan", () => {
    render(<Nav current="chat" pendingApprovals={2} />);
    const links = screen.getAllByRole("link");
    expect(links.map((a) => a.textContent)).toEqual([
      "Beranda",
      "Aktivitas",
      "Memori",
      "Modul",
      "Pengaturan",
    ]);
    expect(screen.getByLabelText("2 persetujuan menunggu")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Beranda/ }).getAttribute("aria-current")).toBe(
      "page",
    );
  });

  it("hides navigation on the login screen", () => {
    const { container } = render(<Nav current="login" />);
    expect(container.firstChild).toBeNull();
  });
});
