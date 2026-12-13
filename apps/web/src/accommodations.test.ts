import { describe, expect, it } from "vitest";
import { staffSummary, studentNotice } from "./accommodations";

describe("studentNotice", () => {
  it("says nothing when no accommodation applies", () => {
    expect(studentNotice(null)).toEqual([]);
    expect(
      studentNotice({
        time_multiplier: 1,
        typed_allowed: false,
        max_answer_seconds: 180,
        active: false,
      }),
    ).toEqual([]);
  });

  it("states extra time and typed answers in plain words", () => {
    const lines = studentNotice({
      time_multiplier: 1.5,
      typed_allowed: true,
      max_answer_seconds: 270,
      active: true,
    });
    expect(lines[0]).toBe(
      "You have 1.5x time on each answer (up to 4:30 per answer).",
    );
    expect(lines[1]).toContain("type your answers");
    for (const line of lines) {
      expect(line).not.toMatch(/[—!]/);
    }
  });
});

describe("staffSummary", () => {
  it("joins what applies", () => {
    expect(staffSummary({ time_multiplier: 2, typed_allowed: true })).toBe(
      "2x time on each answer; typed answers allowed",
    );
    expect(staffSummary({ time_multiplier: 1, typed_allowed: false })).toBe("");
  });
});
