import type { QueueReason, Turn } from "./types";

/** Per-answer signals worth a faculty look, with plain labels. These are
 * measurements to check against the recording, never findings. */
export const TURN_SIGNAL_LABEL: Record<string, string> = {
  check_code_not_heard: "check code not heard",
  video_static: "picture barely changes",
  face_not_visible: "face not visible",
  no_speech_detected: "no speech detected",
  long_delay_before_answer: "long gap before answering",
  transcript_from_browser: "transcript from browser",
  typed_fallback: "typed, not recorded",
  read_from_report: "read from report",
  thin: "thin answer",
  ungrounded: "not grounded in report",
};

export function turnSignals(turn: Turn): string[] {
  if (turn.speaker !== "student") return [];
  const codes = new Set<string>([
    ...(turn.meta?.analysis?.flags ?? []),
    ...(turn.meta?.media?.flags ?? []),
  ]);
  if (turn.meta?.analysis?.label === "thin") codes.add("thin");
  if (turn.meta?.media?.mode === "typed") codes.add("typed_fallback");
  return Object.keys(TURN_SIGNAL_LABEL).filter((c) => codes.has(c));
}

/** Where a queue reason should open the review page. */
export function reasonLink(submissionId: string, r: QueueReason): string {
  const base = `/submissions/${submissionId}`;
  if (r.target === "report") return `${base}?panel=source`;
  if (r.turns.length) return `${base}?turn=${r.turns[0]}`;
  return base;
}

export const SPEEDS = [1, 1.25, 1.5, 2] as const;

export function savedSpeed(): number {
  const v = Number(globalThis.localStorage?.getItem("alita.playbackRate"));
  return (SPEEDS as readonly number[]).includes(v) ? v : 1;
}
