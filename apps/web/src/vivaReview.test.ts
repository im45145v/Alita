import { describe, expect, it } from "vitest";
import type { Turn, VivaFlag } from "./types";
import {
  SPEED_KEY,
  activeSegment,
  answerItems,
  clipState,
  flagMoment,
  flagTarget,
  hasTimestamps,
  isTypingTarget,
  nextSpeed,
  openQuestion,
  saveSpeed,
  savedSpeed,
  shortcutFor,
  stepAnswer,
  stepFlag,
} from "./vivaReview";

function memory(initial: Record<string, string> = {}) {
  const data = { ...initial };
  return {
    data,
    getItem: (k: string) => (k in data ? data[k] : null),
    setItem: (k: string, v: string) => {
      data[k] = v;
    },
  };
}

const flag = (
  sequence: number | null,
  code: string,
  offset_s: number | null = null,
): VivaFlag => ({ sequence, code, label: code, offset_s });

describe("playback speed", () => {
  it("remembers 1x, 1.5x and 2x and ignores anything else", () => {
    const s = memory();
    expect(savedSpeed(s)).toBe(1);
    expect(saveSpeed(2, s)).toBe(2);
    expect(s.data[SPEED_KEY]).toBe("2");
    expect(savedSpeed(s)).toBe(2);
    expect(saveSpeed(3, s)).toBe(1);
    // An older saved speed that is no longer offered falls back to 1x.
    expect(savedSpeed(memory({ [SPEED_KEY]: "1.25" }))).toBe(1);
    expect(savedSpeed(memory({ [SPEED_KEY]: "nonsense" }))).toBe(1);
    expect(savedSpeed(undefined)).toBe(1);
  });

  it("keeps working when storage refuses writes", () => {
    const broken = {
      getItem: () => null,
      setItem: () => {
        throw new Error("quota");
      },
    };
    expect(saveSpeed(1.5, broken)).toBe(1.5);
  });

  it("cycles through the speeds", () => {
    expect([1, 1.5, 2].map(nextSpeed)).toEqual([1.5, 2, 1]);
  });
});

describe("jump to flag", () => {
  const answers = [2, 4, 6];

  it("opens the answer at the signal's moment when it has one", () => {
    expect(flagTarget(flag(4, "face_not_visible", 12.5), answers)).toEqual({
      sequence: 4,
      time: 12.5,
      exact: true,
    });
    expect(flagTarget(flag(6, "typed_fallback"), answers)).toEqual({
      sequence: 6,
      time: 0,
      exact: false,
    });
  });

  it("says where a flag points: a moment, a stretch or nothing", () => {
    expect(flagMoment(flag(4, "face_not_visible", 4.5))).toBe("at 0:04");
    expect(
      flagMoment({ ...flag(4, "no_speech_detected", 42), offset_end_s: 70 }),
    ).toBe("0:42 to 1:10");
    // Old answers carry no end time; a stretch inside one second reads as
    // a moment; a bad end is ignored.
    expect(
      flagMoment({ ...flag(4, "video_static", 12), offset_end_s: null }),
    ).toBe("at 0:12");
    expect(
      flagMoment({ ...flag(4, "video_static", 12.1), offset_end_s: 12.8 }),
    ).toBe("at 0:12");
    expect(
      flagMoment({ ...flag(4, "video_static", 12), offset_end_s: 3 }),
    ).toBe("at 0:12");
    expect(flagMoment(flag(6, "typed_fallback"))).toBe("");
  });

  it("does not jump for a flag that belongs to no answer on the page", () => {
    expect(flagTarget(flag(null, "refused_replay"), answers)).toBeNull();
    expect(flagTarget(flag(9, "face_not_visible", 1), answers)).toBeNull();
  });

  it("steps between jumpable flags, wrapping and skipping the rest", () => {
    const flags = [flag(2, "a"), flag(null, "refused_replay"), flag(6, "b", 3)];
    expect(stepFlag(flags, answers, null, 1)).toBe(0);
    expect(stepFlag(flags, answers, 0, 1)).toBe(2);
    expect(stepFlag(flags, answers, 2, 1)).toBe(0);
    expect(stepFlag(flags, answers, null, -1)).toBe(2);
    expect(stepFlag(flags, answers, 0, -1)).toBe(2);
    expect(stepFlag([flag(null, "x")], answers, null, 1)).toBeNull();
    expect(stepFlag([], answers, null, 1)).toBeNull();
  });

  it("moves between answers and stops at the ends", () => {
    expect(stepAnswer(answers, null, 1)).toBe(2);
    expect(stepAnswer(answers, null, -1)).toBe(6);
    expect(stepAnswer(answers, 2, 1)).toBe(4);
    expect(stepAnswer(answers, 6, 1)).toBe(6);
    expect(stepAnswer(answers, 2, -1)).toBe(2);
    expect(stepAnswer([], null, 1)).toBeNull();
  });
});

describe("keyboard shortcuts", () => {
  const key = (k: string, target: EventTarget | null, extra = {}) =>
    shortcutFor({
      key: k,
      target,
      ctrlKey: false,
      metaKey: false,
      altKey: false,
      shiftKey: false,
      ...extra,
    });

  it("maps the documented keys", () => {
    const body = document.body;
    expect(key(" ", body)).toEqual({ kind: "toggle" });
    expect(key("k", body)).toEqual({ kind: "toggle" });
    expect(key("j", body)).toEqual({ kind: "answer", dir: -1 });
    expect(key("L", body)).toEqual({ kind: "answer", dir: 1 });
    expect(key("f", body)).toEqual({ kind: "flag", dir: 1 });
    expect(key("F", body, { shiftKey: true })).toEqual({
      kind: "flag",
      dir: -1,
    });
    expect(key("s", body)).toEqual({ kind: "speed" });
    expect(key("x", body)).toBeNull();
  });

  it("stays out of the way while typing or with modifier keys", () => {
    const text = document.createElement("input");
    const textarea = document.createElement("textarea");
    const select = document.createElement("select");
    const editable = document.createElement("div");
    editable.setAttribute("contenteditable", "true");
    const inside = document.createElement("span");
    editable.appendChild(inside);
    for (const el of [text, textarea, select, editable, inside]) {
      expect(isTypingTarget(el)).toBe(true);
      expect(key("j", el)).toBeNull();
      expect(key(" ", el)).toBeNull();
    }
    expect(key("l", document.body, { ctrlKey: true })).toBeNull();
    expect(key("l", document.body, { metaKey: true })).toBeNull();
  });

  it("still works from a checkbox, and leaves Space to buttons", () => {
    const box = document.createElement("input");
    box.type = "checkbox";
    expect(isTypingTarget(box)).toBe(false);
    expect(key("l", box)).toEqual({ kind: "answer", dir: 1 });
    // Space ticks the box; it must not start or pause a clip instead.
    expect(key(" ", box)).toBeNull();
    const radio = document.createElement("input");
    radio.type = "radio";
    expect(key(" ", radio)).toBeNull();
    const fake = document.createElement("div");
    fake.setAttribute("role", "checkbox");
    expect(key(" ", fake)).toBeNull();
    const button = document.createElement("button");
    expect(key(" ", button)).toBeNull();
    expect(key("j", button)).toEqual({ kind: "answer", dir: -1 });
    expect(isTypingTarget(null)).toBe(false);
  });
});

describe("transcript and clips", () => {
  const segs = [
    { start: 0, end: 2.5, text: "Check code four seven two." },
    { start: 3, end: 9, text: "We surveyed 120 stores." },
  ];

  it("highlights only when every sentence has timestamps", () => {
    expect(hasTimestamps(segs)).toBe(true);
    expect(hasTimestamps([])).toBe(false);
    expect(hasTimestamps(undefined)).toBe(false);
    expect(hasTimestamps([{ start: Number.NaN, end: 1, text: "x" }])).toBe(
      false,
    );
    expect(activeSegment(segs, 1)).toBe(0);
    expect(activeSegment(segs, 4)).toBe(1);
    expect(activeSegment(segs, 2.7)).toBe(-1);
    expect(activeSegment(segs, -1)).toBe(-1);
  });

  const turn = (
    sequence: number,
    speaker: Turn["speaker"],
    media?: Turn["media"],
    extra: Partial<Turn["meta"]> = {},
  ): Turn => ({
    sequence,
    speaker,
    content: `turn ${sequence}`,
    created_at: "",
    media,
    meta: { ...extra },
  });

  it("names what faculty can watch for each answer", () => {
    const base = { stt_engine: null, stt_model: null, fallback_reason: null };
    expect(
      clipState(
        turn(2, "student", { ...base, mode: "video", recording_url: "/r" }),
      ),
    ).toBe("video");
    expect(clipState(turn(2, "student", { ...base, mode: "video" }))).toBe(
      "missing",
    );
    expect(
      clipState(
        turn(2, "student", {
          ...base,
          mode: "video",
          recording_deleted_at: "2027-06-01T12:00:00+00:00",
        }),
      ),
    ).toBe("deleted");
    expect(clipState(turn(2, "student", { ...base, mode: "typed" }))).toBe(
      "typed",
    );
    expect(clipState(turn(2, "student", { ...base, mode: "seeded" }))).toBe(
      "seeded",
    );
    expect(clipState(turn(2, "student", null))).toBe("none");
  });

  it("pairs each answer with its question and finds the open one", () => {
    const turns = [
      turn(1, "examiner"),
      turn(2, "student"),
      turn(3, "examiner"),
    ];
    const items = answerItems(turns);
    expect(items.map((i) => [i.question?.sequence, i.answer.sequence])).toEqual(
      [[1, 2]],
    );
    expect(openQuestion(turns)?.sequence).toBe(3);
    expect(
      openQuestion([
        ...turns,
        turn(4, "student"),
        turn(5, "examiner", null, { closing: true }),
      ]),
    ).toBeNull();
  });
});
