import { describe, expect, it } from "vitest";
import {
  ALL_TERMS,
  countWithShare,
  goalsForCriterion,
  rowsForTerm,
  share,
  termOptions,
  thresholdError,
  toggleGoal,
  type AolCourseRow,
  type AolReport,
} from "./aol";

const stats = {
  students_assessed: 2,
  mean_percent: 67.5,
  below_count: 1,
  meets_count: 0,
  exceeds_count: 1,
  below_share: 50,
  meets_share: 0,
  exceeds_share: 50,
  meets_or_exceeds_share: 50,
};

function row(code: string, termId: string | null, term: string | null) {
  return {
    ...stats,
    course_id: code,
    course_code: code,
    course_name: code,
    term_id: termId,
    term,
  } satisfies AolCourseRow;
}

const report: AolReport = {
  thresholds: { meets_at: 60, exceeds_at: 80 },
  results_counted: 3,
  goals: [
    {
      id: "g1",
      code: "LG1",
      title: "Analytical thinking",
      description: "",
      mapped_criteria: 2,
      overall: stats,
      courses: [
        row("SM-401", "t4", "Term IV"),
        row("FN-301", "t3", "Term III"),
        row("XX-1", null, null),
      ],
    },
  ],
};

describe("assurance of learning logic", () => {
  it("lists each term once, sorted by name", () => {
    expect(termOptions(report)).toEqual([
      { id: "t3", name: "Term III" },
      { id: "t4", name: "Term IV" },
    ]);
  });

  it("filters course rows by term", () => {
    const goal = report.goals[0];
    expect(rowsForTerm(goal, ALL_TERMS)).toHaveLength(3);
    expect(rowsForTerm(goal, "t4").map((r) => r.course_code)).toEqual([
      "SM-401",
    ]);
  });

  it("formats shares and counts without inventing numbers", () => {
    expect(share(null)).toBe("n/a");
    expect(share(62.5)).toBe("62.5%");
    expect(countWithShare(3, 50)).toBe("3 (50%)");
    expect(countWithShare(0, null)).toBe("0");
  });

  it("validates thresholds", () => {
    expect(thresholdError(60, 80)).toBeNull();
    expect(thresholdError(80, 80)).toMatch(/higher/);
    expect(thresholdError(0, 80)).toMatch(/between/);
    expect(thresholdError(60, 101)).toMatch(/between/);
    expect(thresholdError(Number.NaN, 80)).toMatch(/numbers/);
  });

  it("toggles a goal on a criterion and keeps retired mapped goals visible", () => {
    expect(toggleGoal(["a"], "b")).toEqual(["a", "b"]);
    expect(toggleGoal(["a", "b"], "a")).toEqual(["b"]);
    const goals = [
      { id: "a", code: "LG1", title: "", description: "", active: true },
      { id: "b", code: "LG2", title: "", description: "", active: false },
      { id: "c", code: "LG3", title: "", description: "", active: false },
    ];
    const criterion = {
      id: "c1",
      key: "k",
      name: "n",
      max_marks: 10,
      goal_ids: ["b"],
    };
    expect(goalsForCriterion(goals, criterion).map((g) => g.code)).toEqual([
      "LG1",
      "LG2",
    ]);
  });
});
