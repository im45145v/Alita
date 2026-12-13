import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AccommodationsPanel from "./AccommodationsPanel";

const listing = {
  course: { id: "c1", code: "SM-401", name: "Strategic Management" },
  time_multipliers: [1, 1.25, 1.5, 2],
  students: [
    {
      student: { id: "u1", name: "Aarav Shah", email: "aarav@dim.edu" },
      accommodation: null,
    },
    {
      student: { id: "u2", name: "Diya Menon", email: "diya@dim.edu" },
      accommodation: {
        time_multiplier: 2,
        typed_allowed: false,
        max_answer_seconds: 360,
        active: true,
        note: "Letter on file",
      },
    },
    {
      student: { id: "u3", name: "Ananya Rao", email: "ananya.rao@dim.edu" },
      accommodation: null,
      is_self: true,
    },
  ],
};

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

describe("AccommodationsPanel", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  const calls: { url: string; method: string; body: unknown }[] = [];

  beforeEach(() => {
    calls.length = 0;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({
        url,
        method,
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });
      if (method === "PUT")
        return respond({
          student_id: "u1",
          accommodation: {
            time_multiplier: 1.5,
            typed_allowed: true,
            max_answer_seconds: 270,
            active: true,
            note: "",
          },
        });
      return respond(listing);
    });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("lists students with what applies and saves a change", async () => {
    await act(async () => root.render(<AccommodationsPanel courseId="c1" />));
    const text = container.textContent ?? "";
    expect(text).toContain("2x time on each answer");
    expect(text).toContain("Note: Letter on file");
    expect(text).not.toMatch(/[—!]/);

    const row = container.querySelector("[data-testid='accommodation-u1']");
    const set = [...(row?.querySelectorAll("button") ?? [])].find(
      (b) => b.textContent === "Set",
    );
    await act(async () => set?.click());
    const select = row?.querySelector("select") as HTMLSelectElement;
    await act(async () => {
      select.value = "1.5";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    const box = row?.querySelector(
      "input[type='checkbox']",
    ) as HTMLInputElement;
    await act(async () => box.click());
    const save = [...(row?.querySelectorAll("button") ?? [])].find(
      (b) => b.textContent === "Save",
    );
    await act(async () => save?.click());

    const put = calls.find((c) => c.method === "PUT");
    expect(put?.url).toContain("/courses/c1/accommodations/u1");
    expect(put?.body).toEqual({
      time_multiplier: 1.5,
      typed_allowed: true,
      note: "",
    });
    expect(container.textContent).toContain(
      "1.5x time on each answer; typed answers allowed",
    );
    expect(container.textContent).toContain(
      "Saved accommodations for Aarav Shah.",
    );
  });

  it("offers no way to change the viewer's own accommodations", async () => {
    await act(async () => root.render(<AccommodationsPanel courseId="c1" />));
    const own = container.querySelector("[data-testid='accommodation-u3']");
    expect(own?.querySelectorAll("button").length).toBe(0);
    expect(own?.textContent).toContain("This is you.");
    const other = container.querySelector("[data-testid='accommodation-u1']");
    expect(other?.querySelectorAll("button").length).toBe(1);
  });
});
