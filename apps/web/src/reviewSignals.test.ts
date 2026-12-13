import { describe, expect, it } from "vitest";
import { reasonLink } from "./reviewSignals";
describe("review signals", () => {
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
