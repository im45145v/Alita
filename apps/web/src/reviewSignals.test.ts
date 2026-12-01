import { describe, expect, it } from "vitest";
import { reasonLink, turnSignals } from "./reviewSignals";
import type { Turn } from "./types";

const turn = (
  meta: Turn["meta"],
  speaker: Turn["speaker"] = "student",
): Turn => ({
  sequence: 4,
  speaker,
  content: "",
  created_at: "",
  meta,
});

describe("review signals", () => {
  it("collects measured per-answer signals and ignores examiner turns", () => {
    const t = turn({
      analysis: {
        specificity: 0.2,
        grounding: 0.1,
        word_count: 9,
        label: "thin",
        flags: ["ungrounded", "hedging"],
        notes: [],
      },
      media: { mode: "video", flags: ["check_code_not_heard"] } as never,
    });
    expect(turnSignals(t)).toEqual([
      "check_code_not_heard",
      "thin",
      "ungrounded",
    ]);
    expect(turnSignals(turn({ media: { mode: "typed" } as never }))).toEqual([
      "typed_fallback",
    ]);
    expect(turnSignals(turn({}, "examiner"))).toEqual([]);
  });

  it("links a reason to the answer clip or the report", () => {
    const base = {
      code: "x",
      label: "x",
      severity: "high",
      message: "",
    } as const;
    expect(reasonLink("s1", { ...base, target: "viva", turns: [6, 8] })).toBe(
      "/submissions/s1?turn=6",
    );
    expect(reasonLink("s1", { ...base, target: "report", turns: [] })).toBe(
      "/submissions/s1?panel=source",
    );
    expect(reasonLink("s1", { ...base, target: "viva", turns: [] })).toBe(
      "/submissions/s1",
    );
  });
});
