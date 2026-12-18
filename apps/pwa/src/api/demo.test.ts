import { describe, expect, it } from "vitest";
import { parseDemoPayload } from "./demo";

describe("parseDemoPayload", () => {
  it("reads simulated price, bill, approval, cost and latency", () => {
    const payload = parseDemoPayload({
      ok: true,
      simulated: true,
      reply: { text: "Ini perbandingannya." },
      prices: [
        {
          source: "Shopee",
          price_rp: 3549000,
          total_rp: 3517000,
          verdict: "verified",
        },
        { source: "Blibli", price_rp: 3899000, verdict: "over_budget" },
      ],
      bills: [{ name: "PLN", masked_id: "••••1234", amount_rp: 487500, due: "20 Des" }],
      approval: {
        request_id: "req-9",
        target: "PLN",
        amount_rp: 487500,
        content_hash: "abc123",
        status: "pending",
      },
      cost_rp: 0,
      latency_ms: 1500,
    });
    expect(payload.simulated).toBe(true);
    expect(payload.replyText).toBe("Ini perbandingannya.");
    expect(payload.prices).toHaveLength(2);
    expect(payload.prices[0].total_rp).toBe(3517000);
    expect(payload.bills[0].amount_rp).toBe(487500);
    expect(payload.approval?.request_id).toBe("req-9");
    expect(payload.costRp).toBe(0);
    expect(payload.latencyMs).toBe(1500);
  });

  it("keeps final execution status instead of collapsing to pending", () => {
    for (const status of ["completed", "executed", "failed", "expired", "rejected"] as const) {
      const payload = parseDemoPayload({
        approval: {
          request_id: "req-done",
          status,
          content_hash: "abc123",
          execution: { executed: status === "completed" || status === "executed", note: "catatan hasil" },
        },
      });
      expect(payload.approval?.status).toBe(status);
      expect(payload.approval?.execution?.note).toBe("catatan hasil");
    }
  });

  it("drops unsafe urls, bad prices, dupes; sorts cheapest first", () => {
    const payload = parseDemoPayload({
      prices: [
        { source: "Blibli", title: "X", price_rp: 3000, url: "https://blibli.com/x" },
        { source: "Shopee", title: "X", price_rp: -5, url: "javascript:alert(1)" },
        { source: "Tokopedia", title: "X", price_rp: 2000, url: "https://tokopedia.com/x", seller: "Toko A" },
        { source: "Tokopedia", title: "X", price_rp: 2000, url: "https://tokopedia.com/x", seller: "Toko A" },
      ],
      generated_files: [
        { id: "1", filename: "a.txt", download_url: "//evil.example/a.txt" },
        { id: "2", filename: "b.txt", download_url: "/api/chat/generated-files/2" },
      ],
    });
    expect(payload.prices.map((p) => p.source)).toEqual(["Tokopedia", "Blibli", "Shopee"]);
    expect(payload.prices[0].seller).toBe("Toko A");
    expect(payload.prices[2].price_rp).toBeNull();
    expect(payload.prices[2].url).toBeUndefined();
    expect(payload.generatedFiles.map((f) => f.id)).toEqual(["2"]);
  });

  it("never invents a price or simulation label", () => {
    const payload = parseDemoPayload({ ok: true, message: { sender: "users", text: "halo" } });
    expect(payload.simulated).toBe(false);
    expect(payload.prices).toEqual([]);
    expect(payload.replyText).toBeNull();
  });
});

import { afterEach, vi } from "vitest";
import { runTamperTest, verifyAuditChain } from "./demo";
import { loadCatalog, resetCatalogForTests } from "../state/language";
import { promptForIntent } from "../screens/ChatScreen";
import { BUILTIN_MODULES, modulePrompt } from "../state/modules";

const EN_STRINGS = {
  "ui.approval.action_purchase": "Action: prepare the purchase",
  "ui.approval.action_bill_payment": "Action: prepare the bill payment",
  "ui.audit.result_ok": "Your history is safe. Nothing has changed.",
  "ui.audit.test_ok":
    "Test passed. The change to the copy was caught. Your real history is safe.",
  "ui.chat.chip_price_full": "Compare prices for Sony WF-1000XM5 earbuds",
  "ui.chat.chip_bills_full": "Check and prepare my PLN/PDAM bills",
};

async function loadEnglish() {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ locale: "en", strings: EN_STRINGS }),
    } as Response),
  );
  await loadCatalog("en");
}

afterEach(() => {
  resetCatalogForTests();
  vi.unstubAllGlobals();
});

describe("English server strings (visual QA 18 Dec 2026)", () => {
  it("renders approval summaries in English, not the stored Indonesian", async () => {
    await loadEnglish();
    const payload = parseDemoPayload({
      approval: {
        request_id: "req-1",
        summary: "Aksi: siapkan pembayaran tagihan",
        content: { action: "siapkan_pembayaran_tagihan" },
        status: "pending",
      },
    });
    expect(payload.approval?.summary).toBe("Action: prepare the bill payment");
  });

  it("prefills module CTA prompts in English", async () => {
    await loadEnglish();
    expect(promptForIntent("price_compare")).toBe(
      "Compare prices for Sony WF-1000XM5 earbuds",
    );
    expect(promptForIntent("bill_check")).toBe("Check and prepare my PLN/PDAM bills");
    expect(modulePrompt(BUILTIN_MODULES[0])).toBe(
      "Compare prices for Sony WF-1000XM5 earbuds",
    );
    expect(modulePrompt(BUILTIN_MODULES[1])).toBe(
      "Check and prepare my PLN/PDAM bills",
    );
  });

  it("history check/test results are plain English and send the locale", async () => {
    await loadEnglish();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ valid: true, entries: 2, message: "Rantai audit utuh" }),
      } as Response)
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ detected: true, message: "Uji tamper lolos" }),
      } as Response);
    vi.stubGlobal("fetch", fetchMock);
    const verify = await verifyAuditChain();
    expect(verify.message).toBe("Your history is safe. Nothing has changed.");
    expect(String(fetchMock.mock.calls[0][0])).toContain("locale=en");
    const tamper = await runTamperTest();
    expect(tamper.message).toBe(
      "Test passed. The change to the copy was caught. Your real history is safe.",
    );
    expect(String(fetchMock.mock.calls[1][0])).toContain("locale=en");
  });
});
