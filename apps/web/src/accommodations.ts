/** Per-student viva accommodations, set by course staff and applied by the
 * server. Plain-language helpers for the student notice and staff views. */

export interface Accommodation {
  time_multiplier: number;
  typed_allowed: boolean;
  /** The longest answer this student may record, in seconds. */
  max_answer_seconds: number;
  /** False when nothing changes for the student. */
  active: boolean;
  /** Staff only. */
  note?: string;
  updated_at?: string | null;
}

/** What an answer recorded about the accommodation that applied to it. */
export interface AppliedAccommodation {
  time_multiplier: number;
  typed_allowed: boolean;
  max_answer_seconds: number;
}

export const TIME_MULTIPLIERS = [1, 1.25, 1.5, 2] as const;

export function multiplierLabel(m: number): string {
  return m === 1 ? "Standard time" : `${m}x time`;
}

function clock(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Sentences for the student, before the viva starts. Empty when nothing
 * applies. Never mentions the staff note. */
export function studentNotice(a: Accommodation | null | undefined): string[] {
  if (!a || !a.active) return [];
  const lines: string[] = [];
  if (a.time_multiplier !== 1)
    lines.push(
      `You have ${a.time_multiplier}x time on each answer (up to ${clock(a.max_answer_seconds)} per answer).`,
    );
  if (a.typed_allowed)
    lines.push(
      "You may type your answers instead of recording them. You do not need to give a reason.",
    );
  return lines;
}

/** Short plain words for staff, for example "1.5x time; typed answers
 * allowed". Empty when nothing applies. */
export function staffSummary(
  a:
    Pick<Accommodation, "time_multiplier" | "typed_allowed"> | null | undefined,
): string {
  if (!a) return "";
  const parts: string[] = [];
  if (a.time_multiplier !== 1)
    parts.push(`${a.time_multiplier}x time on each answer`);
  if (a.typed_allowed) parts.push("typed answers allowed");
  return parts.join("; ");
}
