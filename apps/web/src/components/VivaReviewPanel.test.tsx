import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Interview, Turn } from "../types";
import { SPEED_KEY } from "../vivaReview";
import VivaReviewPanel from "./VivaReviewPanel";

const pub = { stt_engine: null, stt_model: null, fallback_reason: null };
const turn = (t: Partial<Turn> & Pick<Turn, "sequence" | "speaker">): Turn => ({
  content: `turn ${t.sequence}`,
  created_at: "2026-12-01T10:00:00Z",
  ...t,
});

const interview: Interview = {
  id: "i1",
  state: "completed",
  max_questions: 3,
  questions_asked: 3,
  started_at: "2026-12-01T10:00:00Z",
  completed_at: "2026-12-01T10:10:00Z",
  summary: null,
  turns: [
    turn({ sequence: 1, speaker: "examiner", content: "Walk me through Q1." }),
    turn({
      sequence: 2,
      speaker: "student",
      content: "We surveyed 120 stores.",
      media: {
        ...pub,
        mode: "video",
        recording_url: "/api/v1/interviews/i1/turns/2/recording",
      },
      meta: {
        media: {
          mode: "video",
          stt: {
            engine: "faster-whisper",
            model: "base.en",
            where: "server-local",
            segments: [
              { start: 0, end: 2, text: "Check code four seven two." },
              { start: 2, end: 8, text: "We surveyed 120 stores." },
            ],
          },
          flags: ["face_not_visible"],
        },
      },
    }),
    turn({ sequence: 3, speaker: "examiner", content: "Why that price?" }),
    turn({
      sequence: 4,
      speaker: "student",
      content: "Scripted demo answer.",
      media: { ...pub, mode: "seeded" },
      meta: { media: { mode: "seeded" } },
    }),
    turn({ sequence: 5, speaker: "examiner", content: "What would you cut?" }),
    turn({
      sequence: 6,
      speaker: "student",
      content: "Typed answer text.",
      media: { ...pub, mode: "typed", fallback_reason: "camera broke" },
      meta: { media: { mode: "typed" } },
    }),
  ],
  review_flags: [
    {
      sequence: 2,
      code: "face_not_visible",
      label: "Face not visible",
      offset_s: 4.5,
    },
    {
      sequence: 6,
      code: "typed_fallback",
      label: "Typed, not recorded",
      offset_s: null,
    },
    {
      sequence: null,
      code: "refused_replay",
      label: "Replayed recording refused",
      offset_s: null,
    },
  ],
};

describe("VivaReviewPanel", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  beforeEach(() => {
    localStorage.clear();
    vi.useFakeTimers();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() =>
      Promise.resolve(),
    );
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(
      () => undefined,
    );
    Element.prototype.scrollIntoView = vi.fn();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });
  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  const render = (data: Interview = interview) =>
    act(() => root.render(<VivaReviewPanel interview={data} />));
  const item = (seq: number) =>
    container.querySelector(`[data-testid="viva-item-${seq}"]`)!;
  const press = (key: string, target: EventTarget = document.body) =>
    act(() => {
      target.dispatchEvent(
        new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
      );
    });

  it("shows each answer with its clip or the reason there is none", () => {
    render();
    expect(container.querySelectorAll("video")).toHaveLength(1);
    expect(item(2).textContent).toContain("Walk me through Q1.");
    expect(item(4).textContent).toContain("Seeded demo answer");
    expect(item(4).textContent).toContain("Scripted demo answer.");
    expect(item(6).textContent).toContain("Typed answer, no recording.");
    expect(item(6).textContent).toContain("camera broke");
    // The recording is streamed from the audited endpoint, nothing else.
    expect(container.querySelector("video")?.getAttribute("src")).toBe(
      "/api/v1/interviews/i1/turns/2/recording",
    );
    expect(
      container.querySelector('[data-testid="shortcut-hint"]')?.textContent,
    ).toContain("J and L");
  });

  it("jumps to the flagged answer at the signal's moment", () => {
    render();
    const video = container.querySelector("video")!;
    const chip = [...container.querySelectorAll(".flag-list button")].find(
      (b) => b.textContent?.includes("Face not visible at 0:04"),
    )!;
    act(() => (chip as HTMLButtonElement).click());
    expect(item(2).className).toContain("current");
    act(() => {
      video.dispatchEvent(new Event("loadedmetadata"));
    });
    expect(video.currentTime).toBe(4.5);
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();
    // A refused clip on an unanswered question is listed but not a link.
    expect(container.textContent).toContain(
      "Replayed recording refused · on a question not yet answered",
    );
    expect(container.querySelectorAll(".flag-list button")).toHaveLength(2);
  });

  it("shows a flagged stretch as a range and jumps to its start", () => {
    render({
      ...interview,
      review_flags: [
        {
          sequence: 2,
          code: "no_speech_detected",
          label: "No speech detected",
          offset_s: 42,
          offset_end_s: 70,
        },
        {
          sequence: 2,
          code: "video_static",
          label: "Picture barely changes",
          offset_s: 12,
          offset_end_s: 30.5,
        },
      ],
    });
    const listed = [...container.querySelectorAll(".flag-list button")].map(
      (b) => b.textContent,
    );
    expect(listed).toEqual([
      "#2 · No speech detected 0:42 to 1:10",
      "#2 · Picture barely changes 0:12 to 0:30",
    ]);
    // The answer's own chips show the same range.
    expect(item(2).querySelector(".flag-chips")?.textContent).toContain(
      "No speech detected 0:42 to 1:10",
    );
    const video = container.querySelector("video")!;
    act(() =>
      (
        container.querySelector(".flag-list button") as HTMLButtonElement
      ).click(),
    );
    act(() => {
      video.dispatchEvent(new Event("loadedmetadata"));
    });
    expect(video.currentTime).toBe(42);
  });

  it("highlights the sentence being spoken", () => {
    render();
    const video = container.querySelector("video")!;
    act(() => {
      video.currentTime = 3;
      video.dispatchEvent(new Event("timeupdate"));
    });
    const active = container.querySelector(".segment.active");
    expect(active?.textContent).toContain("We surveyed 120 stores.");
  });

  it("moves between answers with J and L but not while typing", () => {
    render();
    press("l");
    expect(item(2).className).toContain("current");
    press("l");
    expect(item(4).className).toContain("current");
    const field = document.createElement("textarea");
    document.body.appendChild(field);
    press("l", field);
    expect(item(4).className).toContain("current");
    field.remove();
    press("j");
    expect(item(2).className).toContain("current");
    press("f");
    press("f");
    expect(item(6).className).toContain("current");
  });

  it("remembers the chosen speed and applies it to the clip", () => {
    render();
    const two = [...container.querySelectorAll(".speed button")].find(
      (b) => b.textContent === "2x",
    ) as HTMLButtonElement;
    act(() => two.click());
    expect(localStorage.getItem(SPEED_KEY)).toBe("2");
    expect(container.querySelector("video")?.playbackRate).toBe(2);
    press("s");
    expect(localStorage.getItem(SPEED_KEY)).toBe("1");
    act(() => root.unmount());
    root = createRoot(container);
    localStorage.setItem(SPEED_KEY, "1.5");
    render();
    expect(
      container.querySelector('.speed button[aria-pressed="true"]')
        ?.textContent,
    ).toBe("1.5x");
  });

  it("falls back to the transcript when a recording fails to load", () => {
    render();
    act(() => {
      container.querySelector("video")!.dispatchEvent(new Event("error"));
    });
    expect(container.querySelector("video")).toBeNull();
    expect(item(2).textContent).toContain("could not be loaded");
    expect(item(2).textContent).toContain("We surveyed 120 stores.");
    expect(container.querySelector(".segment")).toBeNull();
  });

  it("says plainly when there are no flags and no answers yet", () => {
    render({
      ...interview,
      state: "in_progress",
      turns: [interview.turns[0]],
      review_flags: [],
      media: {
        consented_at: null,
        device_checked: true,
        answer_outcome: {
          job_id: "j",
          question_sequence: 1,
          status: "failed",
          message: null,
        },
      },
    });
    expect(container.textContent).toContain("No viva flags");
    expect(container.textContent).toContain("could not be processed");
  });

  it("shows the retention note instead of a player for a deleted recording", () => {
    const deleted: Interview = {
      ...interview,
      turns: interview.turns.map((t) =>
        t.sequence === 2
          ? {
              ...t,
              media: {
                ...pub,
                mode: "video",
                recording_deleted_at: "2027-06-01T12:00:00+00:00",
              },
            }
          : t,
      ),
      recordings: {
        deleted_count: 1,
        deleted_at: "2027-06-01T12:00:00+00:00",
        retention_days: 365,
      },
    };
    render(deleted);
    // No broken player: the clip is gone, the transcript stays.
    expect(container.querySelector("video")).toBeNull();
    const note = container.querySelector('[data-testid="clip-note-2"]');
    expect(note?.textContent).toBe(
      "Recording deleted on 1 Jun 2027 under the institution's retention policy. The transcript is kept.",
    );
    expect(item(2).textContent).toContain("We surveyed 120 stores.");
    expect(container.querySelector(".segment")).toBeNull();
    expect(
      container.querySelector('[data-testid="recordings-deleted"]')
        ?.textContent,
    ).toContain("The recording of 1 answer was deleted on 1 Jun 2027");
    // Flags still open the answer, without a moment in a clip that is gone.
    const chip = [...container.querySelectorAll(".flag-list button")].find(
      (b) => b.textContent?.includes("Face not visible"),
    ) as HTMLButtonElement;
    expect(chip.textContent).not.toContain("0:04");
    expect(chip.title).toContain("no clip to play");
    act(() => chip.click());
    expect(item(2).className).toContain("current");
    // With no clip on the page there is no speed control, and the play
    // and speed keys do nothing.
    expect(container.querySelector(".speed")).toBeNull();
    expect(
      container.querySelector('[data-testid="shortcut-hint"]')?.textContent,
    ).toContain("no clip to play");
    press("k");
    press(" ");
    press("s");
    expect(localStorage.getItem(SPEED_KEY)).toBeNull();
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled();
    press("f");
    expect(item(6).className).toContain("current");
    expect(container.textContent).not.toMatch(/[\u2014!]/);
  });
});
