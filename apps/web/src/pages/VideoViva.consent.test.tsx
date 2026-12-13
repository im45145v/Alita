import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import VideoViva from "./VideoViva";

// A browser that can record: a live camera and microphone, and a level
// meter the test drives, so the consent step can be completed.
const level = vi.hoisted(() => ({
  onLevel: null as ((l: number) => void) | null,
}));
vi.mock("../media/devices", () => ({
  mediaSupported: () => true,
  describeMediaError: () => "error",
  pickMimeType: () => "video/webm",
  onDeviceSpeechAvailable: () => Promise.resolve(false),
  startOnDeviceSpeech: () => null,
  speakLocally: () => null,
  watchLevel: (_s: unknown, onLevel: (l: number) => void) => {
    level.onLevel = onLevel;
    return () => undefined;
  },
}));

function track(label: string) {
  return {
    label,
    readyState: "live",
    getSettings: () => ({}),
    stop: () => undefined,
  };
}
const camera = track("Camera");
const mic = track("Mic");
const stream = {
  getTracks: () => [camera, mic],
  getVideoTracks: () => [camera],
  getAudioTracks: () => [mic],
};

function notice(days: number | null) {
  return {
    id: days === null ? "keep" : `days:${days}`,
    recording_days: days,
    what: "Your answers are recorded on video and transcribed to text.",
    who: "Only you and the faculty who teach this course can watch your recordings.",
    how_long:
      days === null
        ? "Your institution keeps recordings until it deletes them."
        : `Your recordings are deleted ${days} days after your result is released.`,
  };
}

function interview(n: ReturnType<typeof notice>, consented = false) {
  return {
    id: "i1",
    state: "in_progress",
    max_questions: 6,
    questions_asked: 1,
    started_at: "2026-12-01T10:00:00Z",
    completed_at: null,
    summary: null,
    media: {
      consented_at: consented ? "2026-12-01T10:00:00Z" : null,
      device_checked: consented,
    },
    turns: [
      {
        sequence: 1,
        speaker: "examiner",
        content: "Where does the 41% figure come from?",
        created_at: "2026-12-01T10:00:00Z",
        media: null,
      },
    ],
    recording_notice: n,
  };
}

const caps = {
  stt: { available: true, engine: "x", model: "y", label: "local STT" },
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

type Handler = (url: string, init?: RequestInit) => Promise<Response>;

describe("VideoViva consent and the recording notice", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let deviceChecks: Array<Record<string, unknown>>;

  function serve(handler: Handler) {
    vi.mocked(globalThis.fetch).mockImplementation((input, init) => {
      const url = String(input);
      if (url.endsWith("/media/capabilities")) return respond(caps);
      if (url.endsWith("/submissions/s1"))
        return respond({ assignment: { id: "a1", title: "Capstone" } });
      if (url.endsWith("/device-check"))
        deviceChecks.push(JSON.parse(String(init?.body)));
      return handler(url, init);
    });
  }

  const button = (text: string) =>
    [...container.querySelectorAll("button")].find((b) =>
      b.textContent?.includes(text),
    );
  const box = () => container.querySelector<HTMLInputElement>(".consent input");
  const noticeText = () =>
    container.querySelector('[data-testid="recording-notice"]')?.textContent ??
    "";

  async function passDeviceChecks() {
    await act(async () => button("Turn on camera")?.click());
    await act(async () => button("Test microphone")?.click());
    act(() => level.onLevel?.(0.5));
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
  }

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    deviceChecks = [];
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    vi.spyOn(globalThis, "fetch");
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() =>
      Promise.resolve(),
    );
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: () => Promise.resolve(stream) },
    });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("sends the notice that was shown and clears a 409 error once consent succeeds", async () => {
    let checks = 0;
    serve((url) => {
      if (url.endsWith("/submissions/s1/interview"))
        return respond(interview(notice(null)));
      if (url.endsWith("/interviews/i1")) return respond(interview(notice(90)));
      if (url.endsWith("/device-check")) {
        checks += 1;
        return checks === 1
          ? respond(
              {
                detail:
                  "Your institution's recording notice has changed. Read it again before you consent.",
              },
              409,
            )
          : respond(interview(notice(90), true));
      }
      return respond({});
    });
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    await passDeviceChecks();
    await act(async () => box()?.click());
    await act(async () => button("Start my viva")?.click());
    expect(deviceChecks[0].notice_id).toBe("keep");
    expect(container.textContent).toContain("notice has changed");
    expect(noticeText()).toContain("deleted 90 days");
    expect(box()?.checked).toBe(false);

    await act(async () => box()?.click());
    await act(async () => button("Start my viva")?.click());
    expect(deviceChecks[1].notice_id).toBe("days:90");
    expect(container.textContent).toContain("Where does the 41% figure");
    expect(container.textContent).not.toContain("notice has changed");
  });

  it("takes the old notice away while the new one loads, and says if it fails", async () => {
    let reload: (r: Response) => void = () => undefined;
    serve((url) => {
      if (url.endsWith("/submissions/s1/interview"))
        return respond(interview(notice(null)));
      if (url.endsWith("/interviews/i1"))
        return new Promise<Response>((resolve) => {
          reload = resolve;
        });
      if (url.endsWith("/device-check"))
        return respond({ detail: "Your recording notice has changed." }, 409);
      return respond({});
    });
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    await passDeviceChecks();
    await act(async () => box()?.click());
    await act(async () => button("Start my viva")?.click());
    // The reload is still in flight: no old notice, no box to tick.
    expect(noticeText()).not.toContain("keeps recordings until");
    expect(container.textContent).toContain("Loading the recording notice");
    expect(box()?.disabled).toBe(true);
    expect(box()?.checked).toBe(false);

    await act(async () =>
      reload(
        new Response(JSON.stringify({ detail: "Server unavailable" }), {
          status: 503,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    expect(container.textContent).toContain(
      "The new notice could not be loaded (Server unavailable)",
    );
    expect(box()?.disabled).toBe(true);
  });

  it("clears the consent tick when a poll brings a different notice", async () => {
    const queued = {
      ...interview(notice(null)),
      media: {
        consented_at: null,
        device_checked: false,
        processing: {
          job_id: "j1",
          question_sequence: 1,
          queued_at: "2026-12-01T10:01:00Z",
        },
      },
    };
    let polled = false;
    serve((url) => {
      if (url.endsWith("/submissions/s1/interview")) return respond(queued);
      if (url.endsWith("/interviews/i1")) {
        polled = true;
        return respond({ ...queued, recording_notice: notice(30) });
      }
      return respond({});
    });
    await act(async () => root.render(<VideoViva submissionId="s1" />));
    await act(async () => box()?.click());
    expect(box()?.checked).toBe(true);
    await act(async () => {
      vi.advanceTimersByTime(2100);
    });
    expect(polled).toBe(true);
    expect(noticeText()).toContain("deleted 30 days");
    expect(box()?.checked).toBe(false);
  });
});
