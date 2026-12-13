import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AolReport } from "../aol";
import AdminAol from "./AdminAol";
import AdminLearningGoals from "./AdminLearningGoals";

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

const stats = (n: number, mean: number, below: number, exceeds: number) => ({
  students_assessed: n,
  mean_percent: mean,
  below_count: below,
  meets_count: n - below - exceeds,
  exceeds_count: exceeds,
  below_share: (100 * below) / n,
  meets_share: (100 * (n - below - exceeds)) / n,
  exceeds_share: (100 * exceeds) / n,
  meets_or_exceeds_share: (100 * (n - below)) / n,
});

const report: AolReport = {
  thresholds: { meets_at: 60, exceeds_at: 80 },
  results_counted: 3,
  goals: [
    {
      id: "g1",
      code: "LG1",
      title: "Analytical thinking",
      description: "",
      mapped_criteria: 4,
      overall: stats(2, 70, 1, 1),
      courses: [
        {
          ...stats(2, 67.5, 1, 1),
          course_id: "c1",
          course_code: "SM-401",
          course_name: "Strategic Management",
          term_id: "t4",
          term: "Term IV",
        },
        {
          ...stats(1, 95, 0, 1),
          course_id: "c2",
          course_code: "FN-301",
          course_name: "Corporate Finance",
          term_id: "t3",
          term: "Term III",
        },
      ],
    },
  ],
};

function input(container: HTMLElement, label: string): HTMLInputElement {
  const found = [...container.querySelectorAll("label")].find((l) =>
    l.textContent?.startsWith(label),
  );
  const el = found?.querySelector("input, select");
  if (!el) throw new Error(`No field ${label}`);
  return el as HTMLInputElement;
}

function setValue(el: HTMLInputElement | HTMLSelectElement, value: string) {
  const proto =
    el instanceof HTMLSelectElement
      ? HTMLSelectElement.prototype
      : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")?.set?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

function button(container: HTMLElement, label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find((b) =>
    b.textContent?.startsWith(label),
  );
  if (!found) throw new Error(`No button ${label}`);
  return found;
}

describe("Assurance of learning pages", () => {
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

  it("shows attainment per course, filters by term and links the CSV", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => respond(report));
    await act(async () => root.render(<AdminAol canManage={false} />));
    const text = container.textContent ?? "";
    expect(text).toContain("LG1 Analytical thinking");
    expect(text).toContain("67.5%");
    expect(text).toContain("1 (50%)");
    expect(text).toContain("All courses");
    expect(container.querySelector("a[download]")?.getAttribute("href")).toBe(
      "/api/v1/admin/aol/report.csv",
    );
    // Read-only for people who can't change thresholds.
    expect(text).not.toContain("Save thresholds");

    await act(async () => setValue(input(container, "Term"), "t3"));
    const after = container.textContent ?? "";
    expect(after).toContain("FN-301");
    expect(after).not.toContain("SM-401");
    expect(after).not.toContain("All courses");
  });

  it("refuses thresholds where exceeds is not above meets", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(() => respond(report));
    await act(async () => root.render(<AdminAol canManage />));
    await act(async () => setValue(input(container, "Meets at"), "85"));
    await act(async () => button(container, "Save thresholds").click());
    expect(container.textContent).toContain(
      "The exceeds threshold must be higher than the meets threshold.",
    );
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes("/settings")),
    ).toBe(false);
  });

  it("maps a criterion to a goal with one tick", async () => {
    const bodies: unknown[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
      const u = String(url);
      if (u.includes("/admin/criteria/k1/learning-goals")) {
        bodies.push(JSON.parse(String(init?.body)));
        return respond({ criterion_id: "k1", goal_ids: ["g1"] });
      }
      if (u.endsWith("/v1/learning-goals"))
        return respond([
          {
            id: "g1",
            code: "LG1",
            title: "Analytical thinking",
            description: "",
            active: true,
            mapped_criteria: 0,
          },
        ]);
      if (u.endsWith("/admin/learning-goals/mapping"))
        return respond([
          {
            id: "a1",
            title: "Term Project",
            status: "published",
            course: { id: "c1", code: "SM-401", name: "Strategic Management" },
            released_results: 2,
            rubrics: [
              {
                id: "r1",
                version: 1,
                status: "published",
                content_hash: "abcdef0123456789",
                criteria: [
                  {
                    id: "k1",
                    key: "analysis_evidence",
                    name: "Analysis & use of data",
                    max_marks: 25,
                    goal_ids: [],
                  },
                ],
              },
            ],
          },
        ]);
      return respond([]);
    });
    await act(async () => root.render(<AdminLearningGoals />));
    const box = container.querySelector<HTMLInputElement>(
      'input[aria-label="LG1 for Analysis & use of data (v1)"]',
    );
    expect(box?.checked).toBe(false);
    await act(async () => box!.click());
    expect(bodies).toEqual([{ goal_ids: ["g1"] }]);
    expect(
      container.querySelector<HTMLInputElement>(
        'input[aria-label="LG1 for Analysis & use of data (v1)"]',
      )?.checked,
    ).toBe(true);
  });
});
