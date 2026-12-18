import { describe, expect, it } from "vitest";
import { recordedPick, type HistoryMessage } from "./ChatScreen";

function optionsMessage(question: string): HistoryMessage {
  return {
    sender: "puspa",
    text: question,
    created_at: 1,
    card: {
      kind: "options",
      question,
      options: [
        { id: "a", label: "Pilihan A" },
        { id: "b", label: "Pilihan B" },
      ],
    },
  };
}

function answer(text: string, question: string): HistoryMessage {
  return {
    sender: "users",
    text,
    created_at: 2,
    option: { id: "other", question },
  };
}

describe("recordedPick", () => {
  it("finds the free-text Lainnya answer recorded for a card", () => {
    const messages = [
      optionsMessage("Mau lanjut yang mana?"),
      answer("cek tagihan PLN saja", "Mau lanjut yang mana?"),
    ];
    expect(recordedPick(messages, 0)).toBe("cek tagihan PLN saja");
  });

  it("an unanswered card stays active", () => {
    const messages = [
      optionsMessage("Mau lanjut yang mana?"),
      { sender: "users", text: "halo", created_at: 2 },
    ];
    expect(recordedPick(messages, 0)).toBeUndefined();
  });

  it("identical questions consume answers in order", () => {
    const messages = [
      optionsMessage("Lanjut?"),
      answer("jawaban pertama", "Lanjut?"),
      optionsMessage("Lanjut?"),
      answer("jawaban kedua", "Lanjut?"),
    ];
    expect(recordedPick(messages, 0)).toBe("jawaban pertama");
    expect(recordedPick(messages, 2)).toBe("jawaban kedua");
  });
});
