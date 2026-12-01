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
});
