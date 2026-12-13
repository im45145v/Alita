import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import VideoViva, {
  CheckCode,
  PROCESSING_POLL_MS,
  RecordingNoticeText,
} from "./VideoViva";

const interview = {
  id: "i1",
  state: "in_progress",
  max_questions: 6,
  questions_asked: 1,
  started_at: "2026-12-01T10:00:00Z",
  completed_at: null,
  summary: null,
  media: { consented_at: null, device_checked: false },
  turns: [
    {
      sequence: 1,
      speaker: "examiner",
      content: "Where does the 41% figure come from?",
      created_at: "2026-12-01T10:00:00Z",
      media: null,
    },
  ],
};

const caps = {
  stt: {
    available: true,
    engine: "faster-whisper",
    model: "base.en",
    label: "faster-whisper base.en · runs locally on the Alita server",
  },
  tts: { available: false, engine: null, voice: null, label: "none" },
  max_answer_seconds: 180,
  max_video_mb: 150,
  remote_ai: false,
};

function respond(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    }),
  );
}

describe("VideoViva", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/media/capabilities")) return respond(caps);
      if (url.endsWith("/interview")) return respond(interview);
      return respond({ assignment: { id: "a1", title: "Capstone" } });
    });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  it("gates the viva behind a device check and labels the local STT engine", async () => {
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    const text = container.textContent ?? "";
    expect(text).toContain("Before you start");
    expect(text).toContain("cannot be skipped");
    expect(text).toContain("faster-whisper base.en");
    expect(text).toContain("No paid or third-party AI service");
    const start = [...container.querySelectorAll("button")].find(
      (b) => b.textContent === "Start my viva",
    );
    expect(start?.disabled).toBe(true);
  });

  it("explains when the browser cannot record and keeps a typed fallback", async () => {
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    const enable = [...container.querySelectorAll("button")].find((b) =>
      b.textContent?.includes("Turn on camera"),
    );
    await act(async () => enable?.click());
    expect(container.textContent).toContain("cannot record video here");
    expect(container.textContent).toContain("Type this answer instead");
  });

  it("shows the server's recording notice at the consent step", async () => {
    const notice = {
      id: "days:365",
      recording_days: 365,
      what: "Your answers are recorded on video and transcribed to text.",
      who: "Only you and the faculty who teach this course can watch your recordings.",
      how_long:
        "Your recordings are deleted 365 days after your result is released.",
    };
    vi.mocked(globalThis.fetch).mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/media/capabilities")) return respond(caps);
      if (url.endsWith("/interview"))
        return respond({ ...interview, recording_notice: notice });
      return respond({ assignment: { id: "a1", title: "Capstone" } });
    });
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    const shown = container.querySelector('[data-testid="recording-notice"]');
    expect(shown?.textContent).toContain("deleted 365 days after your result");
    expect(shown?.textContent).toContain("faculty who teach this course");
    const box = container.querySelector<HTMLInputElement>(".consent input");
    expect(box?.disabled).toBe(false);
  });

  it("does not offer consent before the notice has loaded", async () => {
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    const box = container.querySelector<HTMLInputElement>(".consent input");
    expect(box?.disabled).toBe(true);
    await act(async () =>
      root.render(<RecordingNoticeText notice={undefined} />),
    );
    expect(container.textContent).toContain("Loading the recording notice");
  });

  it("shows the spoken check code for the open question", async () => {
    await act(async () => root.render(<CheckCode code="472" />));
    expect(container.textContent).toContain("saying your check code");
    expect(container.querySelector("strong")?.textContent).toBe("4 7 2");
  });

  it("hides the typed fallback when faculty require video only", async () => {
    vi.mocked(globalThis.fetch).mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/media/capabilities")) return respond(caps);
      if (url.endsWith("/interview")) return respond(interview);
      return respond({
        assignment: { id: "a1", title: "Capstone", viva_mode: "video_only" },
      });
    });
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    const enable = [...container.querySelectorAll("button")].find((b) =>
      b.textContent?.includes("Turn on camera"),
    );
    await act(async () => enable?.click());
    expect(container.textContent).toContain("requires recorded video answers");
    expect(container.textContent).not.toContain("Type this answer instead");
  });

  it("shows the student's accommodations and lets them type without a reason", async () => {
    const accommodated = {
      ...interview,
      accommodation: {
        time_multiplier: 1.5,
        typed_allowed: true,
        max_answer_seconds: 270,
        active: true,
      },
    };
    const bodies: unknown[] = [];
    vi.mocked(globalThis.fetch).mockImplementation((input, init) => {
      const url = String(input);
      if (url.endsWith("/media/capabilities")) return respond(caps);
      if (url.endsWith("/interview")) return respond(accommodated);
      if (url.endsWith("/answers")) {
        bodies.push(JSON.parse(String(init?.body)));
        return respond(accommodated);
      }
      return respond({
        assignment: { id: "a1", title: "Capstone", viva_mode: "video_only" },
      });
    });
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    const notice = container.querySelector(
      "[data-testid='accommodation-notice']",
    );
    expect(notice?.textContent).toContain("1.5x time on each answer");
    expect(notice?.textContent).toContain("up to 4:30");
    expect(container.textContent).not.toContain(
      "requires recorded video answers",
    );
    expect(
      container.querySelector("[data-testid='typed-accommodation-note']"),
    ).not.toBeNull();
    expect(container.querySelector("select")).toBeNull();
  });

  it("waits for a queued answer and then shows what the worker decided", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const media = {
      consented_at: "2026-12-01T10:00:00Z",
      device_checked: true,
    };
    const queued = {
      ...interview,
      media: {
        ...media,
        processing: {
          job_id: "j1",
          question_sequence: 1,
          queued_at: "2026-12-01T10:01:00Z",
        },
        answer_outcome: null,
      },
    };
    const processed = {
      ...interview,
      media: {
        ...media,
        processing: null,
        answer_outcome: {
          job_id: "j1",
          question_sequence: 1,
          status: "no_speech",
          message: "We could not hear an answer in that recording.",
        },
      },
    };
    let polls = 0;
    vi.mocked(globalThis.fetch).mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/media/capabilities")) return respond(caps);
      if (url.endsWith("/submissions/s1/interview")) return respond(queued);
      if (url.endsWith("/interviews/i1")) {
        polls += 1;
        return respond(polls < 2 ? queued : processed);
      }
      return respond({ assignment: { id: "a1", title: "Capstone" } });
    });
    try {
      await act(async () => root.render(<VideoViva submissionId="s1" />));
      expect(container.textContent).toContain("Processing your last answer");
      await act(async () => {
        vi.advanceTimersByTime(PROCESSING_POLL_MS + 10);
      });
      expect(polls).toBe(1);
      expect(container.textContent).toContain("Processing your last answer");
      await act(async () => {
        vi.advanceTimersByTime(PROCESSING_POLL_MS + 10);
      });
      expect(polls).toBe(2);
      expect(container.textContent).not.toContain(
        "Processing your last answer",
      );
      expect(container.textContent).toContain("could not hear an answer");
      // Polling stops once the answer is processed.
      await act(async () => {
        vi.advanceTimersByTime(PROCESSING_POLL_MS * 3);
      });
      expect(polls).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });
});
