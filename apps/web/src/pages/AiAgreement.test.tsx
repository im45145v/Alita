import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  agreementQuery,
  agreementReading,
  blindGapPoints,
  blindReading,
  gapVsRestText,
  kappaLabel,
  meanGapText,
  type AgreementMetrics,
  type AgreementReport,
  type GapByGroup,
} from "../agreement";
import AiAgreement from "./AiAgreement";

function metrics(over: Partial<AgreementMetrics> = {}): AgreementMetrics {
  return {
    decisions: 40,
    exact_rate: 0.35,
    within_10_rate: 0.78,
    mean_abs_diff: 1.4,
    mean_abs_diff_percent: 7.2,
    mean_signed_diff: 0.6,
    mean_signed_diff_percent: 3.1,
    override_rate: 0.65,
    kappa: 0.71,
    kappa_buckets: "rubric_bands",
    ...over,
  };
}

function report(over: Partial<AgreementReport> = {}): AgreementReport {
  return {
    scope: "my_courses",
    filters: { assignment_id: null, provider: null, model: null },
    assignments: [{ id: "a1", title: "Term Project", course_code: "SM-401" }],
    engines: [
      {
        provider: "heuristic",
        model: "alita-heuristic-v1",
        label: "Offline heuristic (alita-heuristic-v1)",
        decisions: 40,
      },
    ],
    overall: metrics(),
    per_criterion: [
      {
        key: "analysis_evidence",
        name: "Analysis",
        ...metrics({ mean_signed_diff: 2.1, mean_signed_diff_percent: 8.4 }),
      },
      {
        key: "communication",
        name: "Communication",
        ...metrics({ mean_signed_diff: -0.2, mean_signed_diff_percent: -2 }),
      },
    ],
    per_engine: [
      {
        provider: "heuristic",
        model: "alita-heuristic-v1",
        label: "Offline heuristic (alita-heuristic-v1)",
        ...metrics(),
      },
    ],
    ...over,
  };
}

const EMPTY: AgreementMetrics = {
  decisions: 0,
  exact_rate: null,
  within_10_rate: null,
  mean_abs_diff: null,
  mean_abs_diff_percent: null,
  mean_signed_diff: null,
  mean_signed_diff_percent: null,
  override_rate: null,
  kappa: null,
  kappa_buckets: null,
};

function respond(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );
}

describe("agreementReading", () => {
  it("names the criterion the AI leans on most", () => {
    expect(agreementReading(report())).toBe(
      "The AI was within 10% of faculty on 78% of marks; it tends to be generous on Analysis.",
    );
  });

  it("says harsh, no lean, and early read where they apply", () => {
    const harsh = report({
      per_criterion: [
        {
          key: "c",
          name: "Communication",
          ...metrics({ mean_signed_diff_percent: -12 }),
        },
      ],
    });
    expect(agreementReading(harsh)).toContain("harsh on Communication");
    const flat = report({
      overall: metrics({ decisions: 6 }),
      per_criterion: [
        { key: "c", name: "C", ...metrics({ mean_signed_diff_percent: 4.9 }) },
      ],
    });
    expect(agreementReading(flat)).toBe(
      "The AI was within 10% of faculty on 78% of marks, with no clear lean towards generous or harsh marks. This is based on 6 decisions, so treat it as an early read.",
    );
    expect(
      agreementReading(report({ overall: EMPTY, per_criterion: [] })),
    ).toBeNull();
  });

  it("labels kappa and builds the filter query", () => {
    expect(kappaLabel(null)).toBe("Not enough spread to measure");
    expect(kappaLabel(0.71)).toBe("Substantial");
    expect(kappaLabel(-0.1)).toBe("Worse than chance");
    expect(agreementQuery({ assignment: "", engine: "" })).toBe("");
    expect(
      agreementQuery({
        assignment: "a1",
        engine: "openai_compatible\nqwen/7b",
      }),
    ).toBe("?assignment_id=a1&provider=openai_compatible&model=qwen%2F7b");
  });
});

describe("AiAgreement page", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });
  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("shows headline tiles, the reading line, the table and the CSV link", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => respond(report()));
    await act(async () => root.render(<AiAgreement />));
    const text = container.textContent ?? "";
    expect(text).toContain("AI agreement");
    expect(
      container.querySelector('[data-testid="agreement-reading"]')?.textContent,
    ).toContain("generous on Analysis");
    expect(text).toContain("Within 10% of faculty78%");
    expect(text).toContain("Substantial on the rubric's four bands");
    const rows = [...container.querySelectorAll("tbody tr")].map(
      (r) => r.querySelector("td")?.textContent,
    );
    expect(rows).toContain("Analysis");
    expect(rows).toContain("Communication");
    expect(text).toContain("Generous by 2.1 marks (8.4% of max)");
    const csv = [...container.querySelectorAll("a")].find(
      (a) => a.textContent === "Download CSV",
    );
    expect(csv?.getAttribute("href")).toBe("/api/v1/analytics/agreement.csv");
  });

  it("explains the empty state when no decisions exist", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond(
        report({
          overall: EMPTY,
          per_criterion: [],
          per_engine: [],
          engines: [],
        }),
      ),
    );
    await act(async () => root.render(<AiAgreement />));
    const text = container.textContent ?? "";
    expect(text).toContain("No faculty decisions to compare yet");
    expect(container.querySelector(".stat-row")).toBeNull();
    expect(text).toContain("Download CSV");
  });

  it("shows blind figures beside the unblind ones, with the blind CSV", async () => {
    const blind = {
      calibration_items: 4,
      marked_items: 3,
      overall: metrics({ decisions: 6, within_10_rate: 0.5 }),
      per_criterion: [
        {
          key: "analysis_evidence",
          name: "Analysis",
          ...metrics({ decisions: 3, within_10_rate: 0.33 }),
        },
      ],
      per_engine: [
        {
          provider: "heuristic",
          model: "alita-heuristic-v1",
          label: "Offline heuristic (alita-heuristic-v1)",
          ...metrics({ decisions: 6 }),
        },
      ],
      unblind_same_submissions: metrics({ decisions: 5, within_10_rate: 0.8 }),
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond(report({ blind })),
    );
    await act(async () => root.render(<AiAgreement />));
    const text = container.textContent ?? "";
    expect(text).toContain("Blind calibration");
    expect(text).toContain("3 of 4 calibration items marked blind.");
    expect(text).toContain(
      "On blind marks the AI was within 10% of faculty on 50% of marks, 28 points lower than when faculty could see the AI's marks.",
    );
    expect(text).toContain("Faculty saw the AI's marks (same submissions)");
    expect(text).toContain("45 points lower");
    const csv = Array.from(container.querySelectorAll("a")).find((a) =>
      a.getAttribute("href")?.includes("agreement/blind.csv"),
    );
    expect(csv).toBeTruthy();
  });

  it("explains the blind path when there are no blind marks", async () => {
    const blind = {
      calibration_items: 0,
      marked_items: 0,
      overall: EMPTY,
      per_criterion: [],
      per_engine: [],
      unblind_same_submissions: EMPTY,
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond(report({ blind })),
    );
    await act(async () => root.render(<AiAgreement />));
    expect(container.textContent).toContain("No blind marks yet");
    expect(container.innerHTML).not.toContain("blind.csv");
  });

  it("holds blind figures back until your own blind marks are in", async () => {
    const blind = {
      withheld: true as const,
      reason: "Blind figures are shown once you have blind-marked every item.",
      calibration_items: 3,
      to_mark: 2,
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond(report({ blind })),
    );
    await act(async () => root.render(<AiAgreement />));
    expect(container.textContent).toContain(
      "Blind figures wait for your blind marks",
    );
    expect(container.textContent).toContain(
      "2 of 3 calibration items still to mark",
    );
    expect(container.innerHTML).not.toContain("blind.csv");
    expect(container.querySelector("[data-testid=blind-reading]")).toBeNull();
  });
});

describe("blind helpers", () => {
  it("measures the gap and reads it out", () => {
    expect(
      blindGapPoints(
        metrics({ within_10_rate: 0.9 }),
        metrics({ within_10_rate: 0.6 }),
      ),
    ).toBe(30);
    expect(blindGapPoints(null, metrics())).toBeNull();
    expect(blindGapPoints(metrics(), EMPTY)).toBeNull();
    expect(blindReading(report())).toBeNull();
    const higher = report({
      blind: {
        calibration_items: 2,
        marked_items: 1,
        overall: metrics({ decisions: 1, within_10_rate: 0.9 }),
        per_criterion: [],
        per_engine: [],
        unblind_same_submissions: EMPTY,
      },
    });
    expect(blindReading(higher)).toBe(
      "On blind marks the AI was within 10% of faculty on 90% of marks, 12 points higher than when faculty could see the AI's marks. This is based on 1 blind mark, so treat it as an early read.",
    );
  });
});

const GAP: GapByGroup = {
  min_students: 5,
  overall: {
    students: 12,
    decisions: 12,
    mean_gap_percent: -6.7,
    within_one_band_rate: 0.583,
  },
  dimensions: [
    {
      key: "section",
      label: "Course section",
      groups: [
        {
          key: "u1",
          label: "Section A (PGP-2025-A)",
          hidden: null,
          note: null,
          students: 6,
          decisions: 6,
          mean_gap_percent: 20,
          within_one_band_rate: 1,
          rest_mean_gap_percent: -33.3,
          gap_vs_rest_points: 53.3,
        },
        {
          key: "none",
          label: "No section on record",
          hidden: "fewer_than_min_students",
          note: "fewer than 5 students",
          students: null,
          decisions: null,
          mean_gap_percent: null,
          within_one_band_rate: null,
          rest_mean_gap_percent: null,
          gap_vs_rest_points: null,
        },
      ],
    },
  ],
};

describe("gap by group", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });
  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("reads gaps out in plain words", () => {
    expect(meanGapText(20)).toBe("Higher by 20% of max");
    expect(meanGapText(-6.7)).toBe("Lower by 6.7% of max");
    expect(meanGapText(0)).toBe("No gap");
    expect(meanGapText(null)).toBe("n/a");
    expect(gapVsRestText(53.3)).toBe(
      "53.3 points more generous than for the rest",
    );
    expect(gapVsRestText(-8)).toBe("8 points harsher than for the rest");
    expect(gapVsRestText(2)).toBe("Close to the rest");
  });

  it("shows groups, hides small ones and says a gap is not proof", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond(report({ gap_by_group: GAP })),
    );
    await act(async () => root.render(<AiAgreement />));
    const text = container.textContent ?? "";
    expect(text).toContain("Gap by group");
    expect(
      container.querySelector('[data-testid="gap-caution"]')?.textContent,
    ).toContain("not proof of bias");
    expect(text).toContain("Higher by 20% of max");
    expect(text).toContain("53.3 points more generous than for the rest");
    expect(text).toContain("No section on recordFewer than 5 students");
    const csv = [...container.querySelectorAll("a")].find(
      (a) => a.textContent === "Download gap CSV",
    );
    expect(csv?.getAttribute("href")).toBe(
      "/api/v1/analytics/agreement/gap.csv",
    );
  });
});
