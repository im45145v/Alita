import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BlindItem } from "../calibration";
import BlindMarking, { BlindMarkingList } from "./BlindMarking";

function item(over: Partial<BlindItem> = {}): BlindItem {
  return {
    id: "i1",
    label: "Item 1",
    assignment: { id: "a1", title: "Term Project", brief: "" },
    criteria: [
      {
        id: "c1",
        key: "analysis",
        name: "Analysis and evidence",
        description: "Uses data",
        max_marks: 25,
        descriptors: { Exemplary: "Quantified throughout" },
      },
    ],
    note: "",
    report: [{ locator: "Page 1", text: "Our market-entry plan" }],
    viva: [{ sequence: 1, speaker: "examiner", content: "Why this market?" }],
    my_marks: {},
    marked_at: null,
    can_mark: true,
    blocked_reason: null,
    ...over,
  };
}

function respond(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );
}

describe("Blind marking", () => {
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

  it("shows the rubric and the work, and saves the marks entered", async () => {
    const fetch = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(() => respond(item()));
    await act(async () => root.render(<BlindMarking id="i1" />));
    const text = container.textContent ?? "";
    expect(text).toContain("Item 1");
    expect(text).toContain("Analysis and evidence");
    expect(text).toContain("Quantified throughout");
    expect(text).toContain("Our market-entry plan");
    expect(text).toContain("AI's marks, its evidence and other faculty marks");
    const input = container.querySelector("input") as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(input, "18");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    fetch.mockImplementation(() =>
      respond(
        item({ my_marks: { c1: 18 }, marked_at: "2026-12-13T10:00:00Z" }),
      ),
    );
    const save = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent === "Save blind marks",
    ) as HTMLButtonElement;
    await act(async () => save.click());
    const [url, init] = fetch.mock.calls.at(-1) as [string, RequestInit];
    expect(url).toBe("/api/v1/calibration/i1/marks");
    expect(JSON.parse(String(init.body))).toEqual({
      marks: [{ criterion_id: "c1", marks: 18 }],
    });
    expect(container.textContent).toContain("You last saved blind marks");
  });

  it("explains why someone who already decided cannot mark", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond(
        item({
          can_mark: false,
          blocked_reason: "A mark from you would not be blind.",
        }),
      ),
    );
    await act(async () => root.render(<BlindMarking id="i1" />));
    expect(container.textContent).toContain("would not be blind");
    expect(container.textContent).not.toContain("Save blind marks");
    expect(
      (container.querySelector("input") as HTMLInputElement).disabled,
    ).toBe(true);
  });

  it("lists items with the faculty member's status", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      respond({
        items: [
          {
            id: "i1",
            label: "Item 1",
            assignment: { id: "a1", title: "Term Project" },
            marked: false,
            marked_at: null,
            can_mark: false,
          },
        ],
      }),
    );
    await act(async () => root.render(<BlindMarkingList />));
    expect(container.textContent).toContain("Not blind for you");
    expect(container.querySelector('a[href="#/calibration/i1"]')).toBeTruthy();
  });
});
