/** Blind calibration: types and small helpers for the marking page. */

export interface CalibrationListItem {
  id: string;
  label: string;
  assignment: { id: string; title: string };
  marked: boolean;
  marked_at: string | null;
  can_mark: boolean;
}

export interface BlindCriterion {
  id: string;
  key: string;
  name: string;
  description: string;
  max_marks: number;
  descriptors: Record<string, string>;
}

/** What the blind marking page receives. It never holds the AI's marks,
 * its evidence, faculty decisions or other people's blind marks. */
export interface BlindItem {
  id: string;
  label: string;
  assignment: { id: string; title: string; brief: string };
  criteria: BlindCriterion[];
  note: string;
  report: { locator: string; text: string }[];
  viva: { sequence: number; speaker: string; content: string }[];
  my_marks: Record<string, number>;
  marked_at: string | null;
  can_mark: boolean;
  blocked_reason: string | null;
}

export interface CalibrationSet {
  assignment: { id: string; title: string };
  items: {
    id: string;
    label: string;
    how: "random" | "picked";
    added_at: string;
    blind_markers: number;
  }[];
  candidates: number;
  max_sample: number;
}

export type MarkDraft = Record<string, string>;

/** Turn the form's text inputs into the marks to send, or an error. Blank
 * criteria are left out; at least one mark is needed. */
export function marksToSend(
  criteria: BlindCriterion[],
  draft: MarkDraft,
): { marks: { criterion_id: string; marks: number }[] } | { error: string } {
  const marks: { criterion_id: string; marks: number }[] = [];
  for (const c of criteria) {
    const raw = (draft[c.id] ?? "").trim();
    if (!raw) continue;
    const value = Number(raw);
    if (!Number.isFinite(value) || value < 0 || value > c.max_marks)
      return { error: `${c.name}: enter a mark from 0 to ${c.max_marks}.` };
    marks.push({ criterion_id: c.id, marks: value });
  }
  if (!marks.length)
    return { error: "Enter a mark for at least one criterion." };
  return { marks };
}

export function draftFrom(item: BlindItem): MarkDraft {
  return Object.fromEntries(
    Object.entries(item.my_marks).map(([k, v]) => [k, String(v)]),
  );
}
