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

  it("never invents a price or simulation label", () => {
    const payload = parseDemoPayload({ ok: true, message: { sender: "users", text: "halo" } });
    expect(payload.simulated).toBe(false);
    expect(payload.prices).toEqual([]);
    expect(payload.replyText).toBeNull();
  });
});
