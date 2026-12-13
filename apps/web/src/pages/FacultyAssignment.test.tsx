import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import type { Analytics } from "../types";
import { AnalyticsView } from "./FacultyAssignment";

(
  globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

function analytics(over: Partial<Analytics> = {}): Analytics {
  return {
    evaluated: 12,
    ai_withheld: false,
    ai_withheld_reason: null,
    to_mark: 0,
    avg_ai_percent: 71.4,
    avg_final_percent: 68.2,
    criteria: [{ name: "Strategic analysis", avg_percent: 73.9, n: 12 }],
    risk: { low: 10, medium: 2 },
    flags: {},
    override_rate: 0.4,
    grades: {},
    distribution: [{ label: "65–75%", count: 5 }],
    ...over,
  };
}

let root: Root | null = null;
let host: HTMLDivElement | null = null;

function render(data: Analytics): string {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  act(() => root!.render(<AnalyticsView data={data} />));
  return host.textContent ?? "";
}

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe("AnalyticsView", () => {
  it("shows the AI's cohort figures", () => {
    const text = render(analytics());
    expect(text).toContain("71.4%");
    expect(text).toContain("Strategic analysis");
    expect(text).not.toContain("Hidden");
  });

  it("explains why the AI's figures are hidden and keeps faculty figures", () => {
    const text = render(
      analytics({
        ai_withheld: true,
        ai_withheld_reason:
          "The AI's average marks and score distribution are hidden while you still have calibration items to mark blind in this view.",
        to_mark: 2,
        avg_ai_percent: null,
        criteria: [],
        distribution: [],
      }),
    );
    expect(text).toContain("calibration items to mark blind");
    expect(text).toContain("Calibration items left to mark: 2.");
    expect(text).toContain("Hidden");
    expect(text).not.toContain("No evaluations yet");
    expect(text).toContain("68.2%");
    expect(text).toContain("40%");
  });
});
