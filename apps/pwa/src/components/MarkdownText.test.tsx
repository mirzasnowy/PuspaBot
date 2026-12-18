import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MarkdownText } from "./MarkdownText";

describe("MarkdownText", () => {
  it("renders bold, italic, inline code, and links instead of raw markers", () => {
    const { container } = render(
      <MarkdownText text="Halo **Nero**, ini *penting*, pakai `npm test`, buka [Puspa](https://puspabot-demo.onrender.com)." />,
    );
    expect(screen.getByText("Nero").tagName).toBe("STRONG");
    expect(screen.getByText("penting").tagName).toBe("EM");
    expect(screen.getByText("npm test").tagName).toBe("CODE");
    const link = screen.getByRole("link", { name: "Puspa" });
    expect(link.getAttribute("href")).toBe("https://puspabot-demo.onrender.com");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(container.textContent).not.toContain("**");
    expect(container.textContent).not.toContain("`");
  });

  it("renders unordered and ordered lists", () => {
    render(<MarkdownText text={"Pilihan:\n- **Satu**\n- Dua\n\n1. Pertama\n2. Kedua"} />);
    expect(screen.getByText("Satu").closest("li")).toBeTruthy();
    expect(screen.getByText("Dua").closest("ul")).toBeTruthy();
    expect(screen.getByText("Pertama").closest("ol")).toBeTruthy();
    expect(screen.getByText("Kedua").closest("li")).toBeTruthy();
  });

  it("renders fenced code verbatim without parsing markdown inside", () => {
    const { container } = render(
      <MarkdownText text={"```ts\nconst x = \"**bukan bold**\";\n```"} />,
    );
    const pre = container.querySelector("pre");
    expect(pre?.textContent).toContain('const x = "**bukan bold**";');
    expect(container.querySelector("strong")).toBeNull();
  });

  it("keeps raw HTML inert and rejects javascript: links", () => {
    const { container } = render(
      <MarkdownText text={'<img src=x onerror=alert(1)> [klik](javascript:alert(1))'} />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(screen.queryByRole("link", { name: "klik" })).toBeNull();
    expect(container.textContent).toContain("<img");
    expect(container.textContent).toContain("klik");
  });

  it("renders headings, quotes, and line breaks", () => {
    const { container } = render(
      <MarkdownText text={"# Ringkasan\nBaris satu\nBaris dua\n\n> Catatan **penting**"} />,
    );
    expect(screen.getByRole("heading", { name: "Ringkasan" })).toBeTruthy();
    expect(container.querySelector("blockquote")?.textContent).toContain("Catatan penting");
    expect(container.querySelectorAll("br").length).toBeGreaterThan(0);
  });
});

describe("MarkdownText table and diagram", () => {
  it("renders a markdown table as a real table, not raw pipes", () => {
    const { container } = render(
      <MarkdownText text={"| Barang | Harga |\n|---|---:|\n| **A** | Rp10.000 |\n| B | Rp20.000 |"} />,
    );
    expect(container.querySelector("table")).toBeTruthy();
    expect(screen.getByText("Barang").tagName).toBe("TH");
    expect(screen.getByText("A").tagName).toBe("STRONG");
    expect(container.textContent).not.toContain("|");
    expect(container.textContent).not.toContain("---");
  });

  it("renders mermaid as flow boxes, not raw code", () => {
    const { container } = render(
      <MarkdownText text={"```mermaid\nflowchart TD\nA[Masuk] --> B[Dibaca] --> C[Balas]\n```"} />,
    );
    expect(screen.getByTestId("md-diagram")).toBeTruthy();
    expect(screen.getByText("Masuk")).toBeTruthy();
    expect(screen.getByText("Balas")).toBeTruthy();
    expect(container.querySelector("pre")).toBeNull();
    expect(container.textContent).not.toContain("-->");
  });
});

describe("MarkdownText safety and neatness", () => {
  it("rejects protocol-relative and backslash links", () => {
    const { container } = render(
      <MarkdownText text="[a](//evil.example) [b](/\\evil.example) [c](/chat)" />,
    );
    const links = container.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute("href")).toBe("/chat");
  });

  it("does not mangle snake_case into italics", () => {
    const { container } = render(
      <MarkdownText text="pakai file_generation.py dan _penting_ serta __tegas__" />,
    );
    expect(container.textContent).toContain("file_generation.py");
    expect(screen.getByText("penting").tagName).toBe("EM");
    expect(screen.getByText("tegas").tagName).toBe("STRONG");
  });

  it("shows image alt text without loading the image", () => {
    const { container } = render(
      <MarkdownText text="![diagram alur](https://evil.example/track.png)" />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("diagram alur");
  });

  it("keeps ragged table rows and strips heading hashes", () => {
    const { container } = render(
      <MarkdownText text={"## Judul ##\n| A | B |\n|---|---|\n| 1 |\n| 2 | 3 | 4 |"} />,
    );
    expect(screen.getByRole("heading", { name: "Judul" })).toBeTruthy();
    expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
  });

  it("keeps indented continuation inside the list item", () => {
    const { container } = render(
      <MarkdownText text={"- Satu\n  lanjutan satu\n- Dua"} />,
    );
    const items = container.querySelectorAll("li");
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain("lanjutan satu");
  });
});
