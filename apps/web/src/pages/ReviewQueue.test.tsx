import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ReviewQueue from "./ReviewQueue";

const row = {
  submission_id: "s1",
  student: "Aarav Sharma",
  assignment: { id: "a1", title: "Capstone" },
  status: "under_review",
  updated_at: "2026-12-01T10:00:00Z",
  ai_total: 72,
  max_total: 100,
  with_viva: true,
  risk: "medium",
  priority: 3,
  reasons: [
    {
      code: "check_code_not_heard",
      label: "Check code not heard",
      severity: "medium",
      message: "…",
      target: "viva",
      turns: [4],
    },
    {
      code: "similar_to_classmate",
      label: "Similar to a classmate",
      severity: "low",
      message: "…",
      target: "report",
      turns: [],
    },
  ],
};

function respond(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );
}

describe("ReviewQueue", () => {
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

  it("links each signal straight to the answer clip or report", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond({
        needs_look: [row],
        ready: [],
        waiting_on_student: [],
        order: ["s1"],
      }),
    );
    await act(async () => root.render(<ReviewQueue />));
    const links = [...container.querySelectorAll("a.reason-link")].map((a) =>
      a.getAttribute("href"),
    );
    expect(links).toEqual([
      "#/submissions/s1?turn=4",
      "#/submissions/s1?panel=source",
    ]);
    expect(container.textContent).toContain("answer #4");
    expect(container.textContent).toContain("not a finding");
    expect(container.textContent).toContain("Start reviewing");
  });

  it("says plainly when nothing needs a look", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond({ needs_look: [], ready: [], waiting_on_student: [], order: [] }),
    );
    await act(async () => root.render(<ReviewQueue />));
    expect(container.textContent).toContain("Nothing flagged");
    expect(container.textContent).not.toContain("Start reviewing");
  });

  it("shows viva flag counts and can put the most flagged first", async () => {
    localStorage.clear();
    const flagged = {
      ...row,
      submission_id: "s2",
      student: "Diya Menon",
      reasons: [],
      priority: 0,
      viva_flags: 3,
      viva_flag_summary: [
        { code: "face_not_visible", label: "Face not visible", count: 2 },
        { code: "typed_fallback", label: "Typed, not recorded", count: 1 },
      ],
    };
    const calm = { ...row, viva_flags: 0, viva_flag_summary: [] };
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation((input) =>
      respond(
        String(input).includes("sort=viva_flags")
          ? {
              needs_look: [calm],
              ready: [flagged],
              waiting_on_student: [],
              sort: "viva_flags",
              order: ["s2", "s1"],
            }
          : {
              needs_look: [calm],
              ready: [flagged],
              waiting_on_student: [],
              order: ["s1", "s2"],
            },
      ),
    );
    await act(async () => root.render(<ReviewQueue />));
    const badges = () =>
      [...container.querySelectorAll('[data-testid="viva-flags"]')].map(
        (b) => b.textContent,
      );
    expect(badges()).toEqual(["No viva flags", "3 viva flags"]);
    expect(
      container
        .querySelectorAll('[data-testid="viva-flags"]')[1]
        .getAttribute("title"),
    ).toBe("Face not visible (2), Typed, not recorded");

    const select = container.querySelector("select#queue-sort")!;
    await act(async () => {
      (select as HTMLSelectElement).value = "viva_flags";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(String(fetch.mock.calls.at(-1)?.[0])).toContain("sort=viva_flags");
    expect(localStorage.getItem("alita.queueSort")).toBe("viva_flags");
    expect(container.textContent).toContain("Most viva flags first · 2");
    const students = [
      ...container.querySelectorAll('[data-testid="queue-row"] strong'),
    ].map((s) => s.textContent);
    expect(students).toEqual(["Diya Menon", "Aarav Sharma"]);
    localStorage.clear();
  });
});
