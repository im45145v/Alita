import { describe, expect, it } from "vitest";
import { draftFrom, marksToSend, type BlindItem } from "./calibration";

const criteria = [
  {
    id: "c1",
    key: "analysis",
    name: "Analysis",
    description: "",
    max_marks: 25,
    descriptors: {},
  },
  {
    id: "c2",
    key: "communication",
    name: "Communication",
    description: "",
    max_marks: 10,
    descriptors: {},
  },
];

describe("marksToSend", () => {
  it("sends filled criteria and leaves blank ones out", () => {
    expect(marksToSend(criteria, { c1: "12.5", c2: " " })).toEqual({
      marks: [{ criterion_id: "c1", marks: 12.5 }],
    });
  });

  it("refuses marks out of range and an empty form", () => {
    expect(marksToSend(criteria, { c2: "11" })).toEqual({
      error: "Communication: enter a mark from 0 to 10.",
    });
    expect(marksToSend(criteria, { c1: "-1" })).toHaveProperty("error");
    expect(marksToSend(criteria, { c1: "abc" })).toHaveProperty("error");
    expect(marksToSend(criteria, {})).toEqual({
      error: "Enter a mark for at least one criterion.",
    });
  });

  it("starts the form from the faculty member's own saved marks", () => {
    const item = { my_marks: { c1: 20 } } as unknown as BlindItem;
    expect(draftFrom(item)).toEqual({ c1: "20" });
  });
});
