import type { TranscriptSegment, Turn, VivaFlag } from "./types";

/** Playback speeds offered to faculty, remembered across submissions. */
export const SPEEDS = [1, 1.5, 2] as const;
export const SPEED_KEY = "alita.playbackRate";

type SpeedStore = Pick<Storage, "getItem" | "setItem">;

function store(): SpeedStore | undefined {
  try {
    return globalThis.localStorage;
  } catch {
    return undefined; // storage blocked by the browser
  }
}

export function savedSpeed(storage: SpeedStore | undefined = store()): number {
  const v = Number(storage?.getItem(SPEED_KEY));
  return (SPEEDS as readonly number[]).includes(v) ? v : 1;
}

export function saveSpeed(
  rate: number,
  storage: SpeedStore | undefined = store(),
): number {
  const next = (SPEEDS as readonly number[]).includes(rate) ? rate : 1;
  try {
    storage?.setItem(SPEED_KEY, String(next));
  } catch {
    // Private mode or a full quota: the speed still applies to this page.
  }
  return next;
}

export function nextSpeed(rate: number): number {
  const i = (SPEEDS as readonly number[]).indexOf(rate);
  return SPEEDS[(i + 1) % SPEEDS.length];
}

/** One answer with the question it answers. */
export interface AnswerItem {
  question: Turn | null;
  answer: Turn;
}

export function answerItems(turns: Turn[]): AnswerItem[] {
  const out: AnswerItem[] = [];
  let question: Turn | null = null;
  for (const t of [...turns].sort((a, b) => a.sequence - b.sequence)) {
    if (t.speaker === "examiner") question = t;
    else {
      out.push({ question, answer: t });
      question = null;
    }
  }
  return out;
}

/** The question still waiting for an answer, if the viva is unfinished. */
export function openQuestion(turns: Turn[]): Turn | null {
  const sorted = [...turns].sort((a, b) => a.sequence - b.sequence);
  const last = sorted[sorted.length - 1];
  if (!last || last.speaker !== "examiner" || last.meta?.closing) return null;
  return last;
}

export type ClipState =
  "video" | "deleted" | "missing" | "typed" | "seeded" | "none";

/** What faculty can watch for an answer. "deleted" is a recorded answer
 * whose file was deleted under the institution's retention policy;
 * "missing" is one whose clip the server no longer offers for another
 * reason. */
export function clipState(turn: Turn): ClipState {
  const mode = turn.media?.mode ?? turn.meta?.media?.mode;
  if (mode === "video") {
    if (turn.media?.recording_url) return "video";
    return turn.media?.recording_deleted_at ? "deleted" : "missing";
  }
  if (mode === "typed") return "typed";
  if (mode === "seeded") return "seeded";
  return "none";
}

export interface JumpTarget {
  sequence: number;
  /** Seconds into the clip; 0 when the signal has no time of its own. */
  time: number;
  /** True when the signal itself points at a moment in the clip. */
  exact: boolean;
}

/** Where clicking a flag should take the reviewer, or null when the flag
 * belongs to no answer on this page. */
export function flagTarget(
  flag: VivaFlag,
  answers: readonly number[],
): JumpTarget | null {
  if (flag.sequence == null || !answers.includes(flag.sequence)) return null;
  const exact = typeof flag.offset_s === "number" && flag.offset_s >= 0;
  return {
    sequence: flag.sequence,
    time: exact ? (flag.offset_s as number) : 0,
    exact,
  };
}

/** "at 0:42" or "0:42 to 1:10": where in the clip a flag points, or ""
 * when it points at no moment of its own. */
export function flagMoment(flag: VivaFlag): string {
  const start = flag.offset_s;
  if (typeof start !== "number" || !(start >= 0)) return "";
  const end = flag.offset_end_s;
  if (typeof end === "number" && end > start && clock(end) !== clock(start))
    return `${clock(start)} to ${clock(end)}`;
  return `at ${clock(start)}`;
}

/** The next or previous jumpable flag after `current` (an index into
 * `flags`), wrapping round. Null when no flag can be jumped to. */
export function stepFlag(
  flags: readonly VivaFlag[],
  answers: readonly number[],
  current: number | null,
  dir: 1 | -1,
): number | null {
  const n = flags.length;
  if (!n) return null;
  let i = current ?? (dir === 1 ? -1 : n);
  for (let k = 0; k < n; k++) {
    i = (((i + dir) % n) + n) % n;
    if (flagTarget(flags[i], answers)) return i;
  }
  return null;
}

/** The answer before or after `current`, stopping at the ends. */
export function stepAnswer(
  answers: readonly number[],
  current: number | null,
  dir: 1 | -1,
): number | null {
  if (!answers.length) return null;
  const i = current == null ? -1 : answers.indexOf(current);
  if (i < 0) return dir === 1 ? answers[0] : answers[answers.length - 1];
  return answers[Math.min(answers.length - 1, Math.max(0, i + dir))];
}

export function hasTimestamps(
  segments: readonly TranscriptSegment[] | undefined,
): segments is TranscriptSegment[] {
  return (
    !!segments &&
    segments.length > 0 &&
    segments.every(
      (s) =>
        Number.isFinite(s.start) && Number.isFinite(s.end) && s.end >= s.start,
    )
  );
}

/** Index of the sentence being spoken at `time`, or -1 between sentences. */
export function activeSegment(
  segments: readonly TranscriptSegment[],
  time: number,
): number {
  return segments.findIndex((s) => time >= s.start && time < s.end);
}

const TEXT_INPUTS = new Set([
  "",
  "text",
  "search",
  "email",
  "number",
  "password",
  "tel",
  "url",
  "date",
  "datetime-local",
  "month",
  "time",
  "week",
]);

/** True while the reviewer is typing, so shortcuts must not fire. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!target || typeof (target as Element).closest !== "function") {
    return false;
  }
  const el = target as HTMLElement;
  const tag = el.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = (el.getAttribute("type") ?? "").toLowerCase();
    return TEXT_INPUTS.has(type);
  }
  if (el.isContentEditable) return true;
  return !!el.closest(
    "[contenteditable]:not([contenteditable='false']), [role='textbox']",
  );
}

const SPACE_ROLES =
  "[role='button'], [role='checkbox'], [role='radio'], [role='switch'], " +
  "[role='link'], [role='tab'], [role='menuitem'], [role='option']";

export type Shortcut =
  | { kind: "toggle" }
  | { kind: "answer"; dir: 1 | -1 }
  | { kind: "flag"; dir: 1 | -1 }
  | { kind: "speed" };

/** Space and K play or pause, J and L move between answers, F and Shift+F
 * move between flags, S changes speed. Null means "leave the key alone". */
export function shortcutFor(
  e: Pick<
    KeyboardEvent,
    "key" | "target" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey"
  >,
): Shortcut | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  if (isTypingTarget(e.target)) return null;
  const key = e.key;
  if (key === " " || key === "Spacebar") {
    // A focused control (button, link, checkbox, radio, native player)
    // already handles Space: ticking a box must not start a clip instead.
    const el = e.target as HTMLElement | null;
    const tag = el?.tagName;
    if (
      tag === "BUTTON" ||
      tag === "A" ||
      tag === "INPUT" ||
      tag === "VIDEO" ||
      tag === "SUMMARY"
    )
      return null;
    if (typeof el?.closest === "function" && el.closest(SPACE_ROLES))
      return null;
    return { kind: "toggle" };
  }
  switch (key.toLowerCase()) {
    case "k":
      return { kind: "toggle" };
    case "j":
      return { kind: "answer", dir: -1 };
    case "l":
      return { kind: "answer", dir: 1 };
    case "f":
      return { kind: "flag", dir: e.shiftKey ? -1 : 1 };
    case "s":
      return { kind: "speed" };
    default:
      return null;
  }
}

export function clock(n: number): string {
  const s = Math.max(0, Math.floor(n));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
